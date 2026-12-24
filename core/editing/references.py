"""Move cell references the way Excel does when rows or columns are inserted or deleted.

openpyxl's insert_rows / delete_rows (and the column versions) move cell values but leave every
formula and merged range as it was, so a total such as =SUM(C3:C9) silently stops covering its
rows. These functions give the references Excel would write:

- insert n lines at position `at`: a reference at or after `at` moves by n; a range that spans
  `at` (start before it, end at or after it) grows by n. A range that ends just above `at` does
  not grow (Excel does the same).
- delete n lines starting at `at`: references after them move back by n; a range loses the
  deleted lines and keeps the rest; a reference whose every line was deleted becomes #REF!.

Absolute references ($C$3) move too, as in Excel. Names, table references and other operands
are left alone.
"""

from __future__ import annotations

import re

from openpyxl.formula.tokenizer import Tokenizer
from openpyxl.utils.cell import column_index_from_string, get_column_letter

REF_ERROR = "#REF!"

_PART = re.compile(r"^(?P<cd>\$?)(?P<col>[A-Za-z]{1,3})?(?P<rd>\$?)(?P<row>\d+)?$")
_SHEET = re.compile(r"^(?P<sheet>'(?:[^']|'')+'|[^'!]+)!(?P<ref>.+)$")


def sheet_name(prefix: str) -> str:
    """'물품 2' -> 물품 2 (따옴표와 '' 를 푼다)."""
    if prefix.startswith("'") and prefix.endswith("'"):
        return prefix[1:-1].replace("''", "'")
    return prefix


def _moved_line(line: int, at: int, count: int) -> int | None:
    """한 줄(행 또는 열 번호)의 새 번호. count > 0 이면 끼움, < 0 이면 지움. 지워졌으면 None."""
    if count > 0:
        return line + count if line >= at else line
    gone = -count
    if line < at:
        return line
    if line < at + gone:
        return None
    return line - gone


def _moved_span(first: int, last: int, at: int, count: int) -> tuple[int, int] | None:
    if count > 0:
        if first >= at:
            return first + count, last + count
        if last >= at:
            return first, last + count
        return first, last
    gone = -count
    end = at + gone - 1  # 지운 마지막 줄
    if first >= at and last <= end:
        return None
    new_first = first if first < at else (at if first <= end else first - gone)
    new_last = last if last < at else (at - 1 if last <= end else last - gone)
    return new_first, new_last


def _parse(part: str) -> dict | None:
    m = _PART.match(part)
    if not m or (m["col"] is None and m["row"] is None):
        return None
    return {
        "cd": m["cd"],
        "col": column_index_from_string(m["col"].upper()) if m["col"] else None,
        "rd": m["rd"],
        "row": int(m["row"]) if m["row"] else None,
    }


def _text(part: dict) -> str:
    out = ""
    if part["col"] is not None:
        out += part["cd"] + get_column_letter(part["col"])
    if part["row"] is not None:
        out += part["rd"] + str(part["row"])
    return out


def shift_reference(ref: str, axis: str, at: int, count: int) -> str:
    """'C3:C9' 같은 시트 이름 없는 참조 하나를 옮긴다. axis는 'row' 또는 'col'. 모르는 모양은 그대로."""
    pieces = ref.split(":")
    if len(pieces) > 2:
        return ref
    parts = [_parse(p) for p in pieces]
    if any(p is None for p in parts):
        return ref
    key = axis
    lines = [p[key] for p in parts]
    if any(line is None for line in lines):
        # 이 방향의 번호가 없는 참조(행 작업에서 A:A, 열 작업에서 3:5)는 그대로 둔다
        return ref
    if len(parts) == 1:
        new = _moved_line(lines[0], at, count)
        if new is None:
            return REF_ERROR
        parts[0][key] = new
        return _text(parts[0])
    first, last = sorted(lines)
    span = _moved_span(first, last, at, count)
    if span is None:
        return REF_ERROR
    if lines[0] <= lines[1]:
        parts[0][key], parts[1][key] = span
    else:
        parts[1][key], parts[0][key] = span
    return f"{_text(parts[0])}:{_text(parts[1])}"


def shift_formula(formula: str, own_sheet: str, target_sheet: str, axis: str, at: int, count: int) -> str:
    """수식 안에서 target_sheet를 가리키는 참조만 옮긴다. own_sheet는 이 수식이 있는 시트."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return formula
    try:
        tokens = Tokenizer(formula).items
    except Exception:  # noqa: BLE001 — 읽을 수 없는 수식은 건드리지 않는다
        return formula
    changed = False
    out = []
    for token in tokens:
        value = token.value
        if token.type == "OPERAND" and token.subtype == "RANGE":
            m = _SHEET.match(value)
            prefix, ref = (m["sheet"], m["ref"]) if m else ("", value)
            sheet = sheet_name(prefix) if prefix else own_sheet
            if sheet == target_sheet:
                moved = shift_reference(ref, axis, at, count)
                if moved != ref:
                    changed = True
                    value = REF_ERROR if moved == REF_ERROR else (f"{prefix}!{moved}" if prefix else moved)
        out.append(value)
    return "=" + "".join(out) if changed else formula
