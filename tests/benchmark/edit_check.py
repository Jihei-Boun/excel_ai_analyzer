"""Grade an edit case by comparing the original workbook with the edited copy, cell by cell.

The user writes the expected changes of a case (`expected.edits`, one line each):

    표_X!D7 = 12                 the cell holds this value (number, text or formula)
    표_X!D7 = [빈 셀]            the cell is empty
    [계산 결과] 표_X!D15 = 340    the cell still holds a formula, and recalculated it gives this value
    행 삭제: 표_X 9행             row 9 of the original is removed (rows below move up)
    행 삽입: 표_X 9행             a new row 9 appears in the copy (rows below move down)
    병합 해제: 표_X!A4:B5         this merged range is no longer merged
    없음                         nothing in the file changes

Cell addresses are those of the edited copy; row numbers of deletions are those of the original.
Sheet names may carry the '표_' prefix of the source workbook (the dataset files drop it).

A '[계산 결과]' cell must hold a formula (user decision 2026-12-22): a typed value goes stale when the
cells it came from change. If the copy holds the right value without a formula, the cell is listed
under `value_only` instead of `problems`, and the case counts as `format` (the value is right,
the formula is missing) when nothing else is wrong.

Every cell that is not listed must be unchanged after the row moves: the same value, or, for a
formula, a formula that recalculates to the same value. A new or missing sheet is a change too.
Formula values are read after LibreOffice recalculates the copy, because openpyxl keeps no cached
values when it saves formulas.
"""

from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.utils import range_boundaries
from openpyxl.utils.cell import coordinate_from_string, column_index_from_string, get_column_letter

SOURCE_PREFIX = "표_"
EMPTY = "[빈 셀]"
COMPUTED = "[계산 결과]"
NOTHING = "없음"
MAX_PROBLEMS = 20

_CELL = re.compile(r"^(?:\[계산 결과\]\s*)?(?P<sheet>[^!]+)!(?P<cell>\$?[A-Z]+\$?\d+)\s*=\s*(?P<value>.*)$")
_ROW = re.compile(r"^행 (?P<op>삭제|삽입):\s*(?P<sheet>\S+)\s+(?P<row>\d+)행$")
_UNMERGE = re.compile(r"^병합 해제:\s*(?P<sheet>[^!]+)!(?P<range>\$?[A-Z]+\$?\d+:\$?[A-Z]+\$?\d+)$")


@dataclass
class EditSpec:
    nothing: bool = False
    cells: dict[tuple[str, int, int], tuple[str, bool]] = field(default_factory=dict)  # (sheet,row,col) -> (value, computed)
    deleted: dict[str, list[int]] = field(default_factory=dict)
    inserted: dict[str, list[int]] = field(default_factory=dict)
    unmerged: dict[str, list[str]] = field(default_factory=dict)
    unreadable: list[str] = field(default_factory=list)


def parse_edits(lines: list[str]) -> EditSpec:
    spec = EditSpec()
    for raw in lines:
        line = raw.strip()
        if line == NOTHING:
            spec.nothing = True
        elif m := _ROW.match(line):
            target = spec.deleted if m["op"] == "삭제" else spec.inserted
            target.setdefault(m["sheet"], []).append(int(m["row"]))
        elif m := _UNMERGE.match(line):
            spec.unmerged.setdefault(m["sheet"], []).append(m["range"].replace("$", ""))
        elif m := _CELL.match(line):
            col, row = coordinate_from_string(m["cell"].replace("$", ""))
            key = (m["sheet"].strip(), row, column_index_from_string(col))
            spec.cells[key] = (m["value"].strip(), line.startswith(COMPUTED))
        else:
            spec.unreadable.append(line)
    if spec.nothing and (spec.cells or spec.deleted or spec.inserted or spec.unmerged):
        spec.unreadable.append(f"'{NOTHING}' together with other changes")
    return spec


def recalculate(path: Path, out_dir: Path) -> Path:
    """LibreOffice로 모든 수식을 다시 계산해 저장한 사본의 경로. 저장된 값은 믿지 않는다."""
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise RuntimeError("LibreOffice (soffice) is not installed")
    profile = out_dir / "lo_profile" / "user"
    profile.mkdir(parents=True, exist_ok=True)
    (profile / "registrymodifications.xcu").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
        '<item oor:path="/org.openoffice.Office.Calc/Formula/Load">'
        '<prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>\n'
        "</oor:items>\n",
        encoding="utf-8",
    )
    target = out_dir / "recalculated"
    target.mkdir(exist_ok=True)
    subprocess.run(
        [
            soffice,
            f"-env:UserInstallation={(out_dir / 'lo_profile').resolve().as_uri()}",
            "--headless",
            "--calc",
            "--convert-to",
            "xlsx",
            "--outdir",
            str(target),
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    result = target / (path.stem + ".xlsx")
    if not result.is_file():
        raise RuntimeError("LibreOffice wrote no file")
    return result


def _sheet(name: str, names: list[str]) -> str:
    if name in names:
        return name
    stem = name.removeprefix(SOURCE_PREFIX)
    return stem if stem in names else name


def _formula(value: Any) -> str | None:
    if isinstance(value, str) and value.startswith("="):
        return re.sub(r"\s+", "", value).replace("$", "").upper()
    return None


def _number(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


def _same_value(actual: Any, expected: str) -> bool:
    """칸의 값(수식이면 계산된 값)이 사용자가 적은 값과 같은지."""
    if expected == EMPTY:
        return actual is None or (isinstance(actual, str) and actual.strip() == "")
    if actual is None:
        return False
    number = _number(expected)
    if number is not None and isinstance(actual, (int, float)) and not isinstance(actual, bool):
        return abs(float(actual) - number) <= 1e-6 * max(1.0, abs(number))
    if isinstance(actual, dt.datetime):
        text = actual.date().isoformat() if actual.time() == dt.time() else actual.isoformat(sep=" ")
        return text == expected
    if isinstance(actual, dt.date):
        return actual.isoformat() == expected
    return str(actual).strip() == expected


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(float(a) - float(b)) <= 1e-6 * max(1.0, abs(float(b)))
    return a == b


def _show(value: Any) -> str:
    return EMPTY if value is None else repr(value)


def _grid(ws) -> dict[tuple[int, int], Any]:
    return {(c.row, c.column): c.value for row in ws.iter_rows() for c in row if c.value is not None}


def _moved(grid: dict[tuple[int, int], Any], deleted: list[int], inserted: list[int]) -> dict[tuple[int, int], Any]:
    """원본 칸을 행 삭제(원본 번호)·삽입(사본 번호) 뒤의 위치로 옮긴다."""
    out = {}
    gone = set(deleted)
    for (row, col), value in grid.items():
        if row in gone:
            continue
        out[(row - sum(1 for d in gone if d < row), col)] = value
    for new in sorted(inserted):
        out = {((r + 1) if r >= new else r, c): v for (r, c), v in out.items()}
    return out


def _moved_merges(ranges: list[str], deleted: list[int], inserted: list[int]) -> set[str]:
    out = set()
    for text in ranges:
        min_col, min_row, max_col, max_row = range_boundaries(text)
        if any(min_row <= d <= max_row for d in deleted):
            continue
        shift = -sum(1 for d in deleted if d < min_row)
        min_row, max_row = min_row + shift, max_row + shift
        for new in sorted(inserted):
            if new <= min_row:
                min_row, max_row = min_row + 1, max_row + 1
        out.add(f"{get_column_letter(min_col)}{min_row}:{get_column_letter(max_col)}{max_row}")
    return out


def check_edits(original: Path, edited: Path | None, lines: list[str]) -> dict[str, Any]:
    """{"ok": bool | None, "format": bool, "problems": [...], "value_only": [...], "cells_checked": n}.

    ok가 None이면 채점할 수 없었다. format은 어긋난 것이 '값은 맞고 수식이 없는 칸'뿐일 때 True."""
    spec = parse_edits(lines)
    if spec.unreadable:
        return {"ok": None, "problems": [f"cannot read expected change: {x}" for x in spec.unreadable]}
    if edited is None:
        # 사본이 없으면 파일은 바뀌지 않았다
        ok = spec.nothing
        problems = [] if ok else ["no edited copy was produced"]
        return {"ok": ok, "format": False, "problems": problems, "value_only": [], "cells_checked": 0}

    with tempfile.TemporaryDirectory() as tmp:
        try:
            values_path = recalculate(edited, Path(tmp))
        except Exception as exc:  # noqa: BLE001
            return {"ok": None, "problems": [f"cannot recalculate the copy: {exc}"]}
        before = openpyxl.load_workbook(original)
        before_values = openpyxl.load_workbook(original, data_only=True)
        after = openpyxl.load_workbook(edited)
        after_values = openpyxl.load_workbook(values_path, data_only=True)

    problems: list[str] = []
    value_only: list[str] = []
    names = before.sheetnames
    extra = [s for s in after.sheetnames if s not in names]
    missing = [s for s in names if s not in after.sheetnames]
    problems += [f"new sheet: {s}" for s in extra] + [f"sheet removed: {s}" for s in missing]

    def by_sheet(mapping: dict[str, list]) -> dict[str, list]:
        out: dict[str, list] = {}
        for sheet, items in mapping.items():
            out.setdefault(_sheet(sheet, names), []).extend(items)
        return out

    deleted, inserted, unmerged = by_sheet(spec.deleted), by_sheet(spec.inserted), by_sheet(spec.unmerged)
    listed: dict[str, dict[tuple[int, int], tuple[str, bool]]] = {}
    for (sheet, row, col), item in spec.cells.items():
        listed.setdefault(_sheet(sheet, names), {})[(row, col)] = item
    unknown = [s for s in [*deleted, *inserted, *unmerged, *listed] if s not in names]
    problems += [f"expected change names an unknown sheet: {s}" for s in sorted(set(unknown))]

    checked = 0
    for sheet in names:
        if sheet in missing:
            continue
        rows_out, rows_in = deleted.get(sheet, []), inserted.get(sheet, [])
        expected = _moved(_grid(before[sheet]), rows_out, rows_in)
        expected_values = _moved(_grid(before_values[sheet]), rows_out, rows_in)
        actual, actual_values = _grid(after[sheet]), _grid(after_values[sheet])
        wanted = listed.get(sheet, {})
        for key in sorted(set(expected) | set(actual) | set(wanted)):
            checked += 1
            where = f"{sheet}!{get_column_letter(key[1])}{key[0]}"
            now, now_value = actual.get(key), actual_values.get(key)
            if key in wanted:
                value, computed = wanted[key]
                if computed:
                    if _formula(now) is None and _same_value(now, value):
                        value_only.append(f"{where}: right value {_show(now)} but no formula")
                    elif _formula(now) is None:
                        problems.append(f"{where}: expected a formula, found {_show(now)}")
                    elif not _same_value(now_value, value):
                        problems.append(f"{where}: formula gives {_show(now_value)}, expected {value}")
                elif value.startswith("="):
                    if _formula(now) != _formula(value):
                        problems.append(f"{where}: found {_show(now)}, expected formula {value}")
                elif _formula(now) is not None:
                    problems.append(f"{where}: found formula {now}, expected the value {value}")
                elif not _same_value(now, value):
                    problems.append(f"{where}: found {_show(now)}, expected {value}")
                continue
            was = expected.get(key)
            if now == was:
                continue
            if _formula(now) and _formula(was) and _close(now_value, expected_values.get(key)):
                continue  # 행이 옮겨져 참조만 바뀐 수식
            problems.append(f"{where}: unexpected change {_show(was)} -> {_show(now)}")
        merges_expected = _moved_merges([str(r) for r in before[sheet].merged_cells.ranges], rows_out, rows_in)
        merges_expected -= set(unmerged.get(sheet, []))
        merges_now = {str(r) for r in after[sheet].merged_cells.ranges}
        problems += [f"{sheet}: merge {r} is gone" for r in sorted(merges_expected - merges_now)]
        problems += [f"{sheet}: unexpected merge {r}" for r in sorted(merges_now - merges_expected)]

    return {
        "ok": not problems and not value_only,
        "format": not problems and bool(value_only),
        "problems": problems[:MAX_PROBLEMS],
        "problem_count": len(problems),
        "value_only": value_only[:MAX_PROBLEMS],
        "cells_checked": checked,
    }
