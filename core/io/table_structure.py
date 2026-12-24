"""Read a sheet's table layout with an LLM, then verify it before trusting it.

The LLM decides where the header rows are, where the data starts and ends, and
which rows inside the table are group labels, subtotals, totals or blank.
Code adds no layout rules of its own. It only checks facts that must hold for
any correct reading:

- every row outside the table holds no numbers (no data was left out)
- columns outside the table hold no numbers inside the table rows
- a row called a subtotal or total equals the sum or mean of the rows it covers
  in at least one numeric column
- rows called a breakdown together equal the sum of the records above them
- a group label row has exactly one non-empty cell
- a blank row is empty
- every column that holds data gets a non-empty name

Only rows whose role these checks can prove are dropped. A row the LLM might
call a remark stays a record, because a record with empty values looks the same.
When a check fails, the LLM is told which one and asked once more.

If the LLM is unavailable, answers in the wrong shape, or a check fails, the
caller falls back to the old loader and reports that the layout is unverified.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import pandas as pd
from openpyxl.utils import column_index_from_string, get_column_letter

from core.constants import DEFAULT_OLLAMA_BASE_URL, DEFAULT_OLLAMA_MODEL, OLLAMA_NUM_CTX

ATTRS_KEY = "table_structure"
ENABLE_ENV = "EXCEL_ANALYZER_STRUCTURE"  # "off" disables the LLM step
MODEL_ENV = "EXCEL_ANALYZER_STRUCTURE_MODEL"
BASE_URL_ENV = "EXCEL_ANALYZER_OLLAMA_URL"
DEFAULT_MODEL = DEFAULT_OLLAMA_MODEL
TIMEOUT_SEC = 180

HEAD_ROWS = 40
TAIL_ROWS = 15
FULL_SHEET_ROWS = HEAD_ROWS + TAIL_ROWS
MAX_COLUMNS = 40
MAX_CELL_CHARS = 40

ROLES = ("group_label", "subtotal", "total", "breakdown", "blank")
RETRIES = 1
_SUMMARY_ROLES = ("subtotal", "total")

AskFn = Callable[[str, str], dict[str, Any]]


class StructureError(Exception):
    """The LLM answer is unusable or fails verification."""


@dataclass
class Grid:
    values: dict[tuple[int, int], Any]
    max_row: int
    max_col: int
    merges: list[tuple[int, int, int, int]]  # min_row, min_col, max_row, max_col

    def get(self, row: int, col: int) -> Any:
        return self.values.get((row, col))

    def row_cells(self, row: int, first: int = 1, last: int | None = None) -> list[tuple[int, Any]]:
        last = self.max_col if last is None else last
        return [(c, self.values[(row, c)]) for c in range(first, last + 1) if (row, c) in self.values]


@dataclass
class Structure:
    header_rows: list[int]
    first_col: int
    last_col: int
    first_row: int
    last_row: int
    roles: dict[int, str] = field(default_factory=dict)
    group_column: str = ""


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def enabled() -> bool:
    return os.environ.get(ENABLE_ENV, "").strip().lower() not in {"off", "0", "false", "no"}


_CACHE: dict[tuple[str, str, str], tuple[pd.DataFrame, dict[str, Any]]] = {}
# 검사를 끝내 통과하지 못한 읽기도 기억한다. 같은 파일을 다시 물으면 같은 실패에 LLM 호출만 더 쓰기 때문이다.
# 모델에 닿지 못한 실패(llm_unavailable)는 잠깐의 문제일 수 있어 기억하지 않는다.
_FAILED: dict[tuple[str, str, str], str] = {}


def read_with_llm(
    path: str | Path,
    sheet_name: str | int,
    *,
    ask: AskFn | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Return (raw DataFrame, info). Raises StructureError when it cannot be trusted.

    The DataFrame still needs the loader's usual cleaning (sanitize_dataframe).
    """
    path = Path(path)
    model = os.environ.get(MODEL_ENV, "").strip() or DEFAULT_MODEL
    # Only answers from the configured model are cached; a caller-supplied `ask` always runs.
    key = (_file_digest(path), str(sheet_name), model) if ask is None else None
    if key is not None and key in _CACHE:
        frame, info = _CACHE[key]
        return frame.copy(), dict(info)
    if key is not None and key in _FAILED:
        raise StructureError(_FAILED[key])

    grid = read_grid(path, sheet_name)
    if ask is None:
        ask = _ollama_ask(model)
    snapshot = render_snapshot(grid)
    prompt = snapshot
    attempts: list[str] = []
    while True:
        try:
            answer = ask(SYSTEM_PROMPT, prompt)
        except Exception as exc:  # network, timeout, bad JSON
            raise StructureError(f"llm_unavailable: {type(exc).__name__}") from exc
        try:
            structure = parse_answer(answer, grid)
            verify(structure, grid)
            break
        except StructureError as exc:
            attempts.append(str(exc))
            if len(attempts) > RETRIES:
                if key is not None:
                    _FAILED[key] = "; ".join(attempts)
                raise StructureError("; ".join(attempts)) from exc
            prompt = (
                f"{snapshot}\n\nYour previous answer was:\n{_json(answer)}\n"
                f"It failed this check: {exc}\nLook at the cells again and answer with corrected JSON."
            )
    frame, info = build_frame(structure, grid)
    info["model"] = model
    info["attempts"] = len(attempts) + 1
    if key is not None:
        _CACHE[key] = (frame, info)
    return frame.copy(), dict(info)


def _json(answer: Any) -> str:
    import json

    try:
        return json.dumps(answer, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(answer)


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ollama_ask(model: str) -> AskFn:
    from core.llm_client import chat_json

    base_url = os.environ.get(BASE_URL_ENV, "").strip() or DEFAULT_OLLAMA_BASE_URL

    def ask(system: str, prompt: str) -> dict[str, Any]:
        # 생각을 켜도 읽은 표는 같고 4.6배 느렸다 (12-16 밤 105시트). 생각이 없는 모델에 false는 무시된다.
        return chat_json(
            prompt, system=system, base_url=base_url, model=model, timeout=TIMEOUT_SEC,
            num_ctx=OLLAMA_NUM_CTX, think=False,
        )

    return ask


NOTICE_EXCLUDED = "table_rows_excluded"
NOTICE_UNVERIFIED = "table_structure_unverified"
_ROLE_LABELS = {"subtotal": "소계", "total": "총계", "breakdown": "총액을 다시 나눈 줄", "blank": "빈 줄"}


def notice(info: Any) -> tuple[str, str] | None:
    """A Korean sentence telling the user how the sheet was read, or None if there is nothing to say.

    Returns (code, message). Only facts that change what is counted are reported:
    a header below row 1, summary rows left out of the calculation, group labels
    moved into a column, or a layout that could not be verified.
    """
    if not isinstance(info, dict):
        return None
    if info.get("source") == "fallback":
        if info.get("reason") in (None, "disabled"):
            return None
        return (
            NOTICE_UNVERIFIED,
            "표 구조(머리글 위치, 합계 행)를 확인하지 못해 기본 방식으로 읽었습니다. "
            "머리글이나 합계 행이 잘못 읽혔을 수 있으니 원본과 대조해 주세요.",
        )
    if info.get("source") != "llm":
        return None
    parts: list[str] = []
    header = info.get("header_rows") or []
    if header and header[0] > 1:
        parts.append(f"원본 {_rows_text(header)}을 머리글로 읽고 그 위 줄은 제외했습니다.")
    excluded = info.get("excluded_rows") or {}
    counted = [(role, rows) for role, rows in excluded.items() if role in ("subtotal", "total", "breakdown") and rows]
    if counted:
        what = ", ".join(f"{_ROLE_LABELS[role]} {len(rows)}행" for role, rows in counted)
        rows = sorted(r for _, rs in counted for r in rs)
        parts.append(f"{what}(원본 {_rows_text(rows)})은 계산에서 제외했습니다.")
    if info.get("group_column"):
        parts.append(f"그룹 제목 줄은 '{info['group_column']}' 열로 옮겼습니다.")
    if not parts:
        return None
    return NOTICE_EXCLUDED, " ".join(parts)


def _rows_text(rows: list[int]) -> str:
    rows = sorted(rows)
    if len(rows) > 1 and rows == list(range(rows[0], rows[-1] + 1)):
        return f"{rows[0]}~{rows[-1]}행"
    return ", ".join(str(r) for r in rows) + "행"


# ---------------------------------------------------------------------------
# Reading the sheet and showing it to the LLM
# ---------------------------------------------------------------------------


def read_grid(path: Path, sheet_name: str | int) -> Grid:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=False, data_only=True)
    try:
        sheet = workbook.worksheets[sheet_name] if isinstance(sheet_name, int) else workbook[sheet_name]
        values: dict[tuple[int, int], Any] = {}
        for row in sheet.iter_rows():
            for cell in row:
                value = cell.value
                if value is None or (isinstance(value, str) and not value.strip()):
                    continue
                values[(cell.row, cell.column)] = value.strip() if isinstance(value, str) else value
        merges = [(m.min_row, m.min_col, m.max_row, m.max_col) for m in sheet.merged_cells.ranges]
        # A cell merged down several rows shows its value on each of those rows, so each row
        # gets it (a vertically merged category column names every record it spans).
        # Merges within one row (titles, group labels) keep their value in the first cell only.
        for r1, c1, r2, c2 in merges:
            value = values.get((r1, c1))
            if value is None or r2 == r1:
                continue
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    values.setdefault((r, c), value)
        max_row = max((r for r, _ in values), default=0)
        max_col = max((c for _, c in values), default=0)
        return Grid(values=values, max_row=max_row, max_col=max_col, merges=merges)
    finally:
        workbook.close()


def render_snapshot(grid: Grid) -> str:
    """Rows as `R<n>: A1=... | B1=...`, with merged ranges listed first."""
    lines = [f"Sheet size: {grid.max_row} rows x {grid.max_col} columns (last column {get_column_letter(max(grid.max_col, 1))})."]
    if grid.merges:
        shown = [
            f"{get_column_letter(c1)}{r1}:{get_column_letter(c2)}{r2}"
            for r1, c1, r2, c2 in sorted(grid.merges)
            if r1 <= HEAD_ROWS or r1 > grid.max_row - TAIL_ROWS
        ]
        if shown:
            lines.append("Merged ranges: " + ", ".join(shown))
    lines.append("Cells (empty cells omitted):")
    if grid.max_row <= FULL_SHEET_ROWS:
        rows = list(range(1, grid.max_row + 1))
    else:
        rows = list(range(1, HEAD_ROWS + 1)) + list(range(grid.max_row - TAIL_ROWS + 1, grid.max_row + 1))
    previous = 0
    for row in rows:
        if row != previous + 1:
            lines.append(f"... rows {previous + 1}-{row - 1} not shown ...")
        previous = row
        cells = grid.row_cells(row, 1, min(grid.max_col, MAX_COLUMNS))
        if not cells:
            lines.append(f"R{row}: (empty)")
            continue
        parts = [f"{get_column_letter(c)}{row}={_show(v)}" for c, v in cells]
        lines.append(f"R{row}: " + " | ".join(parts))
    return "\n".join(lines)


def _show(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        text = str(int(value))
    else:
        text = str(value)
    text = text.replace("\n", " ")
    if len(text) > MAX_CELL_CHARS:
        text = text[: MAX_CELL_CHARS - 1] + "…"
    return text


SYSTEM_PROMPT = """You read the layout of one spreadsheet table so that it can be analysed.
You are shown the sheet's non-empty cells as `R<row>: <cell>=<value> | ...`, plus merged ranges.
Cell text may be in any language.

Find the one main table and answer with JSON only, in exactly this shape:
{
  "header_rows": [<row numbers of the column header, top to bottom; one or more consecutive rows>],
  "first_column": "<letter of the table's first column>",
  "last_column": "<letter of the table's last column>",
  "first_data_row": <first row after the header>,
  "last_data_row": <last row that belongs to the table, including any total rows at its end>,
  "special_rows": [{"row": <n>, "role": "group_label" | "subtotal" | "total" | "breakdown" | "blank"}],
  "group_column_name": "<name for the group labels as a column, or empty>"
}

Meaning of special_rows (list only rows between first_data_row and last_data_row that are not ordinary records):
- group_label: a row that only names the group the following records belong to (one cell filled, no values).
- subtotal: a row that sums or averages the records of one group.
- total: a row that sums or averages all records of the table.
- breakdown: one of several rows that split the sum of the records above in another way, so their amounts are counted twice if kept.
- blank: an empty row inside the table.
Every other row inside the table is a record, even if some of its cells are empty.
Rows above the header (titles, dates, units) and remarks or sign-off lines below the table are outside the table; do not list them.
group_column_name: if there are group_label rows, a short name for what the labels are, in the language of the sheet; otherwise "".
Rows marked "not shown" are ordinary records; do not guess about them.
"""


# ---------------------------------------------------------------------------
# Parsing and verifying the answer
# ---------------------------------------------------------------------------


def parse_answer(answer: Any, grid: Grid) -> Structure:
    if not isinstance(answer, dict):
        raise StructureError("answer_not_object")
    try:
        header_rows = [int(r) for r in answer["header_rows"]]
        first_col = _col(answer["first_column"])
        last_col = _col(answer["last_column"])
        first_row = int(answer["first_data_row"])
        last_row = int(answer["last_data_row"])
    except (KeyError, TypeError, ValueError) as exc:
        raise StructureError(f"answer_shape: {exc}") from exc
    roles: dict[int, str] = {}
    for item in answer.get("special_rows") or []:
        if not isinstance(item, dict):
            raise StructureError("special_row_shape")
        role = str(item.get("role", "")).strip()
        if role not in ROLES:
            raise StructureError(f"unknown_role: {role}")
        try:
            roles[int(item["row"])] = role
        except (KeyError, TypeError, ValueError) as exc:
            raise StructureError("special_row_shape") from exc
    group = str(answer.get("group_column_name") or "").strip()
    return Structure(header_rows, first_col, last_col, first_row, last_row, roles, group)


def _col(value: Any) -> int:
    text = str(value).strip().upper()
    if not text.isalpha():
        raise ValueError(f"bad column {value!r}")
    return column_index_from_string(text)


def verify(s: Structure, grid: Grid) -> None:
    """Raise StructureError naming the first fact that does not hold."""
    if not s.header_rows:
        raise StructureError("no_header_rows")
    if any(b != a + 1 for a, b in zip(s.header_rows, s.header_rows[1:])):
        raise StructureError("header_rows_not_consecutive")
    if s.header_rows[0] < 1 or s.header_rows[-1] >= s.first_row:
        raise StructureError("header_not_above_data")
    if not (1 <= s.first_col <= s.last_col) or not (s.first_row <= s.last_row <= max(grid.max_row, 1)):
        raise StructureError("bad_bounds")
    for row, role in sorted(s.roles.items()):
        if row < s.first_row or row > s.last_row:
            raise StructureError(
                f"special_row_outside_table: R{row} is listed as {role} but the data rows are "
                f"R{s.first_row}-R{s.last_row}. first_data_row is the first row after the header, "
                "and every special row must lie between first_data_row and last_data_row"
            )

    # No data left out: numbers outside the table's rows or columns mean the bounds are wrong.
    header_set = set(s.header_rows)
    for (row, col), value in grid.values.items():
        if not _is_number(value):
            continue
        inside_rows = s.first_row <= row <= s.last_row
        inside_cols = s.first_col <= col <= s.last_col
        if row in header_set and inside_cols:
            continue
        if not (inside_rows and inside_cols):
            raise StructureError(f"number_outside_table: {get_column_letter(col)}{row}")

    # Nothing between the header and the first data row may be dropped: such a row is part of
    # neither and would vanish without a trace.
    for row in range(s.header_rows[-1] + 1, s.first_row):
        if grid.row_cells(row, s.first_col, s.last_col):
            raise StructureError(
                f"row_dropped: R{row} has content but lies between the header (last header row "
                f"R{s.header_rows[-1]}) and first_data_row R{s.first_row}, so it would be lost"
            )

    for row, role in s.roles.items():
        cells = grid.row_cells(row, s.first_col, s.last_col)
        if role == "blank" and cells:
            raise StructureError(f"blank_row_not_empty: R{row}")
        if role == "group_label" and (len(cells) != 1 or _is_number(cells[0][1])):
            raise StructureError(f"group_label_not_single_text: R{row}")
    if any(role == "group_label" for role in s.roles.values()) and not s.group_column:
        raise StructureError("group_column_name_missing")

    records = _record_rows(s)
    if not records:
        raise StructureError("no_records")
    # Group labels name the group of the records below them, so every record needs one above it.
    labels = [r for r, role in s.roles.items() if role == "group_label"]
    if labels:
        orphans = [r for r in records if r < min(labels)]
        if orphans:
            raise StructureError(
                f"records_without_group: R{orphans[0]}-R{orphans[-1]} are above the first "
                f"group_label row R{min(labels)}, so they belong to no group"
            )
    for row, role in s.roles.items():
        if role in _SUMMARY_ROLES:
            covered = _covered_rows(s, row, records)
            mismatch = _mismatch(grid, [row], covered, s.first_col, s.last_col)
            if mismatch is not None:
                raise StructureError(f"{role}_does_not_add_up: R{row}{mismatch}")
    for run in _breakdown_runs(s):
        above = [r for r in records if r < run[0]]
        near = _covered_rows(s, run[0], records)
        mismatch = _mismatch(grid, run, above, s.first_col, s.last_col, mean=False)
        if mismatch is not None and _mismatch(grid, run, near, s.first_col, s.last_col, mean=False) is not None:
            raise StructureError(f"breakdown_does_not_add_up: R{run[0]}-R{run[-1]}{mismatch}")

    names = column_names(s, grid)
    for offset, name in enumerate(names):
        col = s.first_col + offset
        has_data = any((r, col) in grid.values for r in records)
        if has_data and not name:
            raise StructureError(f"unnamed_column: {get_column_letter(col)}")


def _record_rows(s: Structure) -> list[int]:
    return [r for r in range(s.first_row, s.last_row + 1) if r not in s.roles]


def _breakdown_runs(s: Structure) -> list[list[int]]:
    """Neighbouring breakdown rows; only together do they repeat a sum."""
    runs: list[list[int]] = []
    for row in sorted(r for r, role in s.roles.items() if role == "breakdown"):
        if runs and row == runs[-1][-1] + 1:
            runs[-1].append(row)
        else:
            runs.append([row])
    return runs


def _covered_rows(s: Structure, row: int, records: list[int]) -> list[int]:
    """Records a summary row can cover: for a subtotal, the records since the previous
    group boundary; for a total, every record above it."""
    if s.roles[row] == "total":
        return [r for r in records if r < row]
    start = s.first_row
    for r in range(row - 1, s.first_row - 1, -1):
        if s.roles.get(r) in ("subtotal", "total", "group_label"):
            start = r + 1
            break
    return [r for r in records if start <= r < row]


def _mismatch(grid: Grid, rows: list[int], covered: list[int], first_col: int, last_col: int, *, mean: bool = True) -> str | None:
    """None when `rows` together equal the sum (or the mean) of `covered` in at least one column.

    Otherwise what differs, for the message. A column of zeros adds up whatever the rows are, so
    it proves nothing; it counts only when no column holds anything else to compare.
    """
    differs = ""
    zeros_agree = False
    for col in range(first_col, last_col + 1):
        shown = [n for n in (_amount(grid.get(r, col)) for r in rows) if n is not None]
        numbers = [n for n in (_amount(grid.get(r, col)) for r in covered) if n is not None]
        if not shown or not numbers:
            continue
        value, total = sum(shown), sum(numbers)
        if not any(shown) and not any(numbers):
            zeros_agree = True
        elif _same(value, total) or (mean and _same(value, total / len(numbers))):
            return None
        elif not differs:
            differs = (
                f" (column {get_column_letter(col)}: {value:.15g}, but the {len(numbers)} numbers in "
                f"R{covered[0]}-R{covered[-1]} that are records add up to {total:.15g})"
            )
    return None if zeros_agree and not differs else differs


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)


def _number(value: Any) -> float | None:
    """The cell's number, also for numbers stored as text such as "1,250" (as the loader reads them)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return None if isinstance(value, float) and math.isnan(value) else float(value)
    if isinstance(value, str):
        text = value.replace(",", "").strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        return None if math.isnan(number) or math.isinf(number) else number
    return None


_NUMBER_IN_TEXT = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")


def _amount(value: Any) -> float | None:
    """For the subtotal check only: also a number written with a unit, such as "1,800원" or "$1,800".

    A text cell counts when it holds exactly one number; a label like "4월 2~13일 소계" holds
    several and is skipped. Looser reading can only make a summary row easier to accept, and the
    check only ever rejects, so it never turns a wrong table into one that passes other checks.
    """
    number = _number(value)
    if number is not None or not isinstance(value, str):
        return number
    found = _NUMBER_IN_TEXT.findall(value)
    if len(found) != 1:
        return None
    return float(found[0].replace(",", ""))


def _is_number(value: Any) -> bool:
    return _number(value) is not None


# ---------------------------------------------------------------------------
# Building the table
# ---------------------------------------------------------------------------


def column_names(s: Structure, grid: Grid) -> list[str]:
    """Join the header rows top to bottom with "_" (merged cells fill their whole range)."""
    filled: dict[tuple[int, int], Any] = {}
    for r1, c1, r2, c2 in grid.merges:
        value = grid.get(r1, c1)
        if value is None:
            continue
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                filled[(r, c)] = value
    names: list[str] = []
    for col in range(s.first_col, s.last_col + 1):
        parts: list[str] = []
        for row in s.header_rows:
            value = grid.get(row, col)
            if value is None:
                value = filled.get((row, col))
            text = _show_full(value)
            if text and (not parts or parts[-1] != text):
                parts.append(text)
        names.append("_".join(parts))
    return names


def _show_full(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def build_frame(s: Structure, grid: Grid) -> tuple[pd.DataFrame, dict[str, Any]]:
    names = column_names(s, grid)
    records = _record_rows(s)
    groups: dict[int, Any] = {}
    current: Any = None
    for row in range(s.first_row, s.last_row + 1):
        if s.roles.get(row) == "group_label":
            current = grid.row_cells(row, s.first_col, s.last_col)[0][1]
        elif row not in s.roles:
            groups[row] = current

    keep = [i for i, col in enumerate(range(s.first_col, s.last_col + 1))
            if names[i] or any((r, col) in grid.values for r in records)]
    columns = [names[i] for i in keep]
    data = [[grid.get(r, s.first_col + i) for i in keep] for r in records]
    frame = pd.DataFrame(data, columns=columns)
    has_groups = any(role == "group_label" for role in s.roles.values())
    group_column = _free_name(s.group_column, columns) if has_groups else ""
    if group_column:
        frame.insert(0, group_column, [groups[r] for r in records])

    excluded = {role: [r for r, x in sorted(s.roles.items()) if x == role] for role in ROLES}
    info = {
        "source": "llm",
        "header_rows": s.header_rows,
        "range": f"{get_column_letter(s.first_col)}{s.first_row}:{get_column_letter(s.last_col)}{s.last_row}",
        "record_rows": len(records),
        "excluded_rows": {k: v for k, v in excluded.items() if v},
        "group_column": group_column or None,
    }
    return frame, info


def _free_name(name: str, taken: list[str]) -> str:
    if name not in taken:
        return name
    n = 2
    while f"{name}_{n}" in taken:
        n += 1
    return f"{name}_{n}"
