"""Open a workbook copy for the model's edit code and make row and column moves behave like Excel.

openpyxl's insert_rows, delete_rows, insert_cols and delete_cols move cell values only. Here each
worksheet of the copy gets versions that also move, as Excel does, every formula reference to
that sheet (on any sheet of the book), the sheet's merged ranges and the book's defined names.
This is how the tool works, not a rule about kinds of request: the model still decides what to
insert or delete.

Not moved (left as openpyxl leaves them): conditional formatting and data validation ranges,
row heights and column widths.
"""

from __future__ import annotations

import datetime as dt
import io
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.drawing.spreadsheet_drawing import SpreadsheetDrawing
from openpyxl.workbook.properties import CalcProperties
from openpyxl.worksheet._writer import WorksheetWriter
from openpyxl.worksheet.formula import ArrayFormula
from openpyxl.worksheet.worksheet import Worksheet
from openpyxl.writer.excel import ExcelWriter

from core.editing.references import REF_ERROR, shift_formula, shift_reference

_MOVES = {
    "insert_rows": ("row", 1),
    "delete_rows": ("row", -1),
    "insert_cols": ("col", 1),
    "delete_cols": ("col", -1),
}


def open_copy(data: bytes) -> Workbook:
    """바이트로 받은 통합문서를 열고, 시트마다 엑셀처럼 움직이는 행·열 함수를 단다."""
    book = load_workbook(io.BytesIO(data))
    book._excel_moves = []  # 행·열 끼움·지움 기록 (moves()로 읽는다)
    for sheet in book.worksheets:
        excel_like(sheet)
    original_create = book.create_sheet

    def create_sheet(*args: Any, **kwargs: Any) -> Worksheet:
        sheet = original_create(*args, **kwargs)
        excel_like(sheet)
        return sheet

    book.create_sheet = create_sheet  # 모델이 새로 만든 시트도 같은 동작
    return book


def moves(book: Workbook) -> list[dict[str, Any]]:
    """open_copy 이후 한 행·열 끼움·지움을 순서대로: {"sheet", "axis": "row"|"col", "at", "count"(+끼움, -지움)}."""
    return list(getattr(book, "_excel_moves", []))


def to_bytes(book: Workbook) -> bytes:
    """통합문서를 바이트로 저장한다. 파일을 하나도 열지 않는다 (격리 프로세스 안에서 쓴다).

    openpyxl의 save는 시트마다 임시 파일을 만들어 쓴 뒤 zip에 넣는다. 격리 프로세스는 새 파일을
    열 수 없으므로, 시트 XML을 메모리에 쓰는 것만 다른 같은 저장 과정을 쓴다."""
    out = io.BytesIO()
    # openpyxl은 수식의 저장된 값을 남기지 않는다. 엑셀이 열 때 모든 수식을 다시 계산하게 한다.
    if book.calculation is None:  # 계산 설정(calcPr)이 없는 통합문서
        book.calculation = CalcProperties()
    book.calculation.fullCalcOnLoad = True
    archive = ZipFile(out, "w", ZIP_DEFLATED, allowZip64=True)
    book.properties.modified = dt.datetime.now(tz=dt.timezone.utc).replace(tzinfo=None)
    _MemoryWriter(book, archive).save()
    return out.getvalue()


class _MemoryWriter(ExcelWriter):
    def write_worksheet(self, ws: Worksheet) -> None:  # openpyxl 3.1 ExcelWriter.write_worksheet, 임시 파일 대신 메모리
        ws._drawing = SpreadsheetDrawing()
        ws._drawing.charts = ws._charts
        ws._drawing.images = ws._images
        writer = WorksheetWriter(ws, out=io.BytesIO())
        writer.write()
        ws._rels = writer._rels
        self._archive.writestr(ws.path[1:], writer.read())
        self.manifest.append(ws)


def excel_like(sheet: Worksheet) -> None:
    for name, (axis, sign) in _MOVES.items():
        original = getattr(sheet, name)
        setattr(sheet, name, _moving(sheet, original, axis, sign))


def _moving(sheet: Worksheet, original: Any, axis: str, sign: int):
    def move(idx: int, amount: int = 1) -> None:
        if amount < 1:
            original(idx, amount)
            return
        count = sign * amount
        merges = [str(r) for r in sheet.merged_cells.ranges]
        for coord in merges:
            sheet.unmerge_cells(coord)
        original(idx, amount)
        book = sheet.parent
        if hasattr(book, "_excel_moves"):
            book._excel_moves.append({"sheet": sheet.title, "axis": axis, "at": idx, "count": count})
        for other in book.worksheets:
            _shift_cells(other, sheet.title, axis, idx, count)
        for coord in merges:
            moved = shift_reference(coord, axis, idx, count)
            if moved != REF_ERROR and ":" in moved and moved.split(":")[0] != moved.split(":")[1]:
                sheet.merge_cells(moved)
        for defined in list(book.defined_names.values()):
            text = defined.attr_text
            if text:
                new = shift_formula("=" + text, "", sheet.title, axis, idx, count)
                defined.attr_text = new[1:]

    return move


def _shift_cells(sheet: Worksheet, target: str, axis: str, at: int, count: int) -> None:
    for row in sheet.iter_rows():
        for cell in row:
            value = cell.value
            if isinstance(value, str) and value.startswith("="):
                new = shift_formula(value, sheet.title, target, axis, at, count)
                if new != value:
                    cell.value = new
            elif isinstance(value, ArrayFormula) and value.text:
                new = shift_formula(value.text, sheet.title, target, axis, at, count)
                if new != value.text:
                    value.text = new
