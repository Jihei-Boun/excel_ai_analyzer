"""What an edit changed, computed by comparing the original workbook with the edited copy.

The list shown to the user and to the model comes from here, not from the model's words.

1. The original is moved the way the edit moved it (rows and columns inserted or deleted, with
   formula references shifted as Excel does). Every cell that still differs is a change.
   A formula whose text changed only because its references moved is not a change.
2. With recalculated values (LibreOffice), formula cells the edit did not touch but whose value
   changed are listed as "followed" (for example a total), and new formula errors are found.
3. Facts that block an edit (`problems`), because no edit within the tool's scope produces them:
   - a new formula error (#REF!, #DIV/0! ...) that was not there before;
   - a chart, image, conditional format or data validation that was added;
   - a pivot table, image, macro, comment or external link of the original that is gone.
   - a font, fill or border that changed on a cell of the original: formatting is outside the
     tool's scope (user decision 2026-12-22). Cells of inserted rows are not compared.

The checks only state what is inconsistent; they never propose the edit to make.
"""

from __future__ import annotations

import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from core.editing.references import REF_ERROR, shift_formula, shift_reference

ERRORS = frozenset({"#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!"})
# zip 안 부품 종류: 원본에 있던 것이 사본에서 줄면 잃은 것
_PARTS = {
    "pivot table": re.compile(r"^xl/pivotTables/.+\.xml$"),
    "pivot cache": re.compile(r"^xl/pivotCache/pivotCacheDefinition.+\.xml$"),
    "image": re.compile(r"^xl/media/"),
    "macro": re.compile(r"^xl/vbaProject\.bin$"),
    "comment": re.compile(r"^xl/comments.*\.xml$"),
    "external link": re.compile(r"^xl/externalLinks/.+\.xml$"),
    "chart": re.compile(r"^xl/charts/chart.+\.xml$"),
}

Grid = dict[tuple[int, int], Any]


@dataclass
class Changes:
    cells: list[dict[str, Any]] = field(default_factory=list)  # 바뀐 칸: sheet, cell, before, after (+ value)
    followed: list[dict[str, Any]] = field(default_factory=list)  # 손대지 않았는데 값이 바뀐 수식 칸
    moves: list[dict[str, Any]] = field(default_factory=list)
    sheets_added: list[str] = field(default_factory=list)
    sheets_removed: list[str] = field(default_factory=list)
    merges_added: list[str] = field(default_factory=list)
    merges_removed: list[str] = field(default_factory=list)
    new_errors: list[dict[str, Any]] = field(default_factory=list)
    added_features: list[str] = field(default_factory=list)
    lost_parts: list[str] = field(default_factory=list)
    style_changes: list[str] = field(default_factory=list)
    recalculated: bool = False

    @property
    def problems(self) -> list[str]:
        out = [f"new formula error {e['error']} in {e['sheet']}!{e['cell']}" for e in self.new_errors]
        out += [f"{x} was added (this tool cannot add it)" for x in self.added_features]
        out += [f"{x} of the original is gone from the copy" for x in self.lost_parts]
        if self.style_changes:
            out.append(f"font, fill or border changed in {len(self.style_changes)} cells (this tool cannot change formatting)")
        return out

    @property
    def empty(self) -> bool:
        return not (self.cells or self.moves or self.sheets_added or self.sheets_removed or self.merges_removed or self.merges_added)

    def to_dict(self, limit: int = 200) -> dict[str, Any]:
        return {
            "count": len(self.cells),
            "cells": self.cells[:limit],
            "truncated": len(self.cells) > limit,
            "followed": self.followed[:limit],
            "rows_and_columns": self.moves,
            "sheets_added": self.sheets_added,
            "sheets_removed": self.sheets_removed,
            "merges_added": self.merges_added,
            "merges_removed": self.merges_removed,
            "formula_errors": self.new_errors[:limit],
            "style_changes": len(self.style_changes),
            "recalculated": self.recalculated,
            "problems": self.problems,
        }


def _grid(ws) -> Grid:
    return {(c.row, c.column): c.value for row in ws.iter_rows() for c in row if c.value is not None}


def _move_grid(grid: Grid, axis: str, at: int, count: int) -> Grid:
    out: Grid = {}
    for (row, col), value in grid.items():
        line = row if axis == "row" else col
        if count > 0:
            new = line + count if line >= at else line
        elif at <= line < at - count:
            continue
        else:
            new = line + count if line >= at else line
        out[(new, col) if axis == "row" else (row, new)] = value
    return out


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(a, str) and isinstance(b, str) and a.startswith("=") and b.startswith("="):
        return a.replace(" ", "").upper() == b.replace(" ", "").upper()
    return a == b


def _plain(value: Any) -> Any:
    """JSON으로 내보낼 수 있는 값 (날짜는 ISO 문자열)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _load(data: bytes | None, *, values: bool = False):
    if data is None:
        return None
    return load_workbook(io.BytesIO(data), data_only=values)


def _parts(data: bytes) -> dict[str, int]:
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    return {kind: sum(1 for n in names if rx.match(n)) for kind, rx in _PARTS.items()}


def _features(ws) -> dict[str, int]:
    return {
        "chart": len(getattr(ws, "_charts", [])),
        "image": len(getattr(ws, "_images", [])),
        "conditional format": len(list(ws.conditional_formatting)),
        "data validation": len(ws.data_validations.dataValidation) if ws.data_validations else 0,
    }


def compare(
    original: bytes,
    edited: bytes,
    moves: list[dict[str, Any]] | None = None,
    *,
    original_values: bytes | None = None,
    edited_values: bytes | None = None,
) -> Changes:
    """original과 edited(바이트)를 비교한다. *_values는 다시 계산한 통합문서(없으면 값 비교를 건너뜀)."""
    moves = list(moves or [])
    before, after = _load(original), _load(edited)
    before_v, after_v = _load(original_values, values=True), _load(edited_values, values=True)
    changes = Changes(moves=moves, recalculated=after_v is not None)

    names = before.sheetnames
    changes.sheets_added = [s for s in after.sheetnames if s not in names]
    changes.sheets_removed = [s for s in names if s not in after.sheetnames]

    # 원본을 사본과 같은 자리로 옮긴다 (수식 참조도 엑셀처럼)
    grids = {s: _grid(before[s]) for s in names}
    values = {s: _grid(before_v[s]) for s in names} if before_v is not None else {}
    merges = {s: [str(r) for r in before[s].merged_cells.ranges] for s in names}
    # 원본에서 이미 #REF!가 있던 수식 칸 (옮김에 따라 같이 옮긴다). 옮긴 뒤 원본 쪽 수식에도 엑셀처럼
    # #REF!가 생기므로, 새 오류인지는 옮기기 전 원본으로 판단한다.
    had_ref = {s: {k: True for k, v in g.items() if isinstance(v, str) and REF_ERROR in v} for s, g in grids.items()}
    for move in moves:
        target, axis, at, count = move["sheet"], move["axis"], int(move["at"]), int(move["count"])
        if target in grids:
            grids[target] = _move_grid(grids[target], axis, at, count)
            if target in values:
                values[target] = _move_grid(values[target], axis, at, count)
            had_ref[target] = _move_grid(had_ref[target], axis, at, count)
            merges[target] = [m for m in (shift_reference(r, axis, at, count) for r in merges[target]) if m != REF_ERROR]
        for sheet, grid in grids.items():
            for key, value in grid.items():
                if isinstance(value, str) and value.startswith("="):
                    grid[key] = shift_formula(value, sheet, target, axis, at, count)

    for sheet in names:
        if sheet in changes.sheets_removed:
            continue
        expected, actual = grids[sheet], _grid(after[sheet])
        new_values = _grid(after_v[sheet]) if after_v is not None else {}
        old_values = values.get(sheet, {})
        touched = set()
        for key in sorted(set(expected) | set(actual)):
            was, now = expected.get(key), actual.get(key)
            if _same(was, now):
                continue
            touched.add(key)
            item = {"sheet": sheet, "cell": f"{get_column_letter(key[1])}{key[0]}", "before": _plain(was), "after": _plain(now)}
            if isinstance(now, str) and now.startswith("=") and key in new_values:
                item["value"] = _plain(new_values[key])
            changes.cells.append(item)
        for key, value in sorted(new_values.items()):
            where = f"{get_column_letter(key[1])}{key[0]}"
            old = old_values.get(key)
            if isinstance(value, str) and value in ERRORS and old != value:
                changes.new_errors.append({"sheet": sheet, "cell": where, "error": value})
            elif key not in touched and isinstance(actual.get(key), str) and str(actual[key]).startswith("=") and not _same(old, value):
                changes.followed.append({"sheet": sheet, "cell": where, "before": _plain(old), "after": _plain(value)})
        for key, now in actual.items():
            if isinstance(now, str) and now.startswith("=") and REF_ERROR in now and not had_ref[sheet].get(key):
                where = f"{get_column_letter(key[1])}{key[0]}"
                if not any(e["sheet"] == sheet and e["cell"] == where for e in changes.new_errors):
                    changes.new_errors.append({"sheet": sheet, "cell": where, "error": REF_ERROR})
        now_merges = {str(r) for r in after[sheet].merged_cells.ranges}
        changes.merges_removed += [f"{sheet}!{m}" for m in sorted(set(merges[sheet]) - now_merges)]
        changes.merges_added += [f"{sheet}!{m}" for m in sorted(now_merges - set(merges[sheet]))]
        old_f, new_f = _features(before[sheet]), _features(after[sheet])
        changes.added_features += [f"{kind} on sheet {sheet}" for kind in new_f if new_f[kind] > old_f[kind]]
        changes.style_changes += _styles(before[sheet], after[sheet], moves, sheet)

    for sheet in changes.sheets_added:
        feats = _features(after[sheet])
        changes.added_features += [f"{kind} on new sheet {sheet}" for kind, n in feats.items() if n]

    old_parts, new_parts = _parts(original), _parts(edited)
    changes.lost_parts = [kind for kind in _PARTS if new_parts[kind] < old_parts[kind]]
    return changes


def _styles(before_ws, after_ws, moves: list[dict[str, Any]], sheet: str) -> list[str]:
    """원본에 있던 칸(옮긴 자리)의 글꼴·채우기·테두리가 바뀐 곳."""
    out = []
    for row in before_ws.iter_rows():
        for cell in row:
            r, c = cell.row, cell.column
            gone = False
            for move in moves:
                if move["sheet"] != sheet:
                    continue
                line = r if move["axis"] == "row" else c
                at, count = int(move["at"]), int(move["count"])
                if count < 0 and at <= line < at - count:
                    gone = True
                    break
                if line >= at:
                    line += count
                r, c = (line, c) if move["axis"] == "row" else (r, line)
            if gone:
                continue
            other = after_ws.cell(r, c)
            # 스타일 프록시끼리는 같은 값이어도 ==가 False라서 내용(repr)으로 비교한다
            if _style(cell) != _style(other):
                out.append(f"{sheet}!{get_column_letter(c)}{r}")
    return out


def _style(cell: Any) -> tuple[str, str, str]:
    return repr(cell.font), repr(cell.fill), repr(cell.border)


def describe(changes: Changes, limit: int = 30) -> str:
    """모델에게 보여 줄 사실. 무엇을 하라고 하지 않는다."""
    lines = []
    if changes.empty:
        lines.append("No cell value, row, column, merge or sheet differs from the original.")
    else:
        lines.append(f"Cells that differ from the original: {len(changes.cells)}.")
        for item in changes.cells[:limit]:
            extra = f" (now {item['value']!r})" if "value" in item else ""
            lines.append(f"- {item['sheet']}!{item['cell']}: {item['before']!r} -> {item['after']!r}{extra}")
        if len(changes.cells) > limit:
            lines.append(f"- ... {len(changes.cells) - limit} more")
    for move in changes.moves:
        what = ("rows" if move["axis"] == "row" else "columns")
        verb = "inserted" if move["count"] > 0 else "deleted"
        lines.append(f"{abs(move['count'])} {what} {verb} at {move['at']} on sheet {move['sheet']}.")
    for label, items in (
        ("Merges removed", changes.merges_removed),
        ("Merges added", changes.merges_added),
        ("Sheets added", changes.sheets_added),
        ("Sheets removed", changes.sheets_removed),
    ):
        if items:
            lines.append(f"{label}: {', '.join(items)}.")
    if changes.recalculated:
        if changes.followed:
            lines.append("Formula cells you did not change whose recalculated value changed:")
            lines += [f"- {f['sheet']}!{f['cell']}: {f['before']!r} -> {f['after']!r}" for f in changes.followed[:limit]]
    else:
        lines.append("Formulas were not recalculated (LibreOffice is not available), so formula values are unknown.")
    if changes.problems:
        lines.append("Problems: " + "; ".join(changes.problems) + ".")
    return "\n".join(lines)
