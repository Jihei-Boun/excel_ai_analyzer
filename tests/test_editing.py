"""Editing a workbook copy: Excel-like row and column moves, and edit code run in the sandbox (synthetic data)."""

from __future__ import annotations

import io

import openpyxl
import pandas as pd
import pytest

from core.analysis import sandbox
from core.editing.references import REF_ERROR, shift_formula, shift_reference
from core.editing.workbook import open_copy, to_bytes


@pytest.mark.parametrize(
    ("ref", "at", "count", "moved"),
    [
        ("C3:C9", 5, 1, "C3:C10"),  # 범위 안에 끼우면 늘어남
        ("C3:C9", 10, 1, "C3:C9"),  # 범위 바로 아래에 끼우면 그대로 (엑셀과 같음)
        ("C3:C9", 3, 2, "C5:C11"),  # 범위 첫 행에 끼우면 통째로 내려감
        ("$C$3", 2, 1, "$C$4"),  # 절대 참조도 옮김
        ("C3:C9", 5, -2, "C3:C7"),  # 범위 안을 지우면 줄어듦
        ("C3:C9", 2, -3, "C2:C6"),  # 첫 행이 지워지면 지운 자리부터
        ("C5", 5, -1, REF_ERROR),  # 가리키던 칸이 지워짐
        ("C3:C4", 3, -2, REF_ERROR),
        ("C12", 5, -2, "C10"),
        ("A:A", 2, 1, "A:A"),  # 행 작업에서 열 전체 참조는 그대로
        ("3:5", 4, 1, "3:6"),
    ],
)
def test_shift_reference_rows(ref, at, count, moved):
    assert shift_reference(ref, "row", at, count) == moved


def test_shift_reference_cols():
    assert shift_reference("B2:D2", "col", 3, 1) == "B2:E2"
    assert shift_reference("E7", "col", 2, -1) == "D7"


def test_shift_formula_only_target_sheet_and_not_inside_text():
    f = "=SUM(C3:C9)+'물품 2'!C4+물품!C4+IF(A1=\"C5\",1,0)"
    assert shift_formula(f, "물품", "물품", "row", 4, 1) == "=SUM(C3:C10)+'물품 2'!C4+물품!C5+IF(A1=\"C5\",1,0)"
    assert shift_formula(f, "물품 2", "물품", "row", 4, 1) == "=SUM(C3:C9)+'물품 2'!C4+물품!C5+IF(A1=\"C5\",1,0)"
    assert shift_formula("=Total*2", "물품", "물품", "row", 1, 1) == "=Total*2"
    assert shift_formula(12, "물품", "물품", "row", 1, 1) == 12


def _book() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "물품"
    ws["A1"] = "물품 목록"
    ws.merge_cells("A1:C1")
    ws.append(["코드", "이름", "수량"])
    for row in [("K-1", "연필", 10), ("K-2", "공책", 20), ("K-3", "자", 30)]:
        ws.append(row)
    ws["B6"] = "합계"
    ws["C6"] = "=SUM(C3:C5)"
    ws["E2"] = "아래 표"
    ws.merge_cells("E8:F9")
    other = wb.create_sheet("요약")
    other["A1"] = "=물품!C6"
    other["A2"] = "=SUM(물품!C3:C5)"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_insert_and_delete_rows_move_formulas_and_merges():
    book = open_copy(_book())
    ws = book["물품"]
    ws.insert_rows(4)  # K-1 아래, 범위 안
    assert ws["C7"].value == "=SUM(C3:C6)"
    assert book["요약"]["A1"].value == "=물품!C7"
    assert book["요약"]["A2"].value == "=SUM(물품!C3:C6)"
    assert {str(r) for r in ws.merged_cells.ranges} == {"A1:C1", "E9:F10"}
    ws.delete_rows(3, 2)  # K-1과 끼운 빈 행
    assert ws["C5"].value == "=SUM(C3:C4)"
    assert book["요약"]["A1"].value == "=물품!C5"
    assert {str(r) for r in ws.merged_cells.ranges} == {"A1:C1", "E7:F8"}


def test_deleting_every_referenced_row_gives_ref_error():
    book = open_copy(_book())
    book["물품"].delete_rows(3, 3)
    assert book["물품"]["C3"].value == "=SUM(#REF!)"


def test_new_sheet_is_excel_like_too():
    book = open_copy(_book())
    ws = book.create_sheet("새 시트")
    ws["A1"] = 1
    ws["A2"] = 2
    ws["A3"] = "=SUM(A1:A2)"
    ws.insert_rows(2)
    assert ws["A4"].value == "=SUM(A1:A3)"


def test_run_edit_in_sandbox_returns_edited_copy():
    code = (
        "ws = book['물품']\n"
        "ws.insert_rows(6)\n"
        "ws['A6'], ws['B6'], ws['C6'] = 'K-4', '지우개', 5\n"
        "ws['C7'] = '=SUM(C3:C6)'\n"
    )
    original = _book()
    edited, moves = sandbox.run_edit(code, {"표": pd.DataFrame({"a": [1]})}, original)
    assert moves == [{"sheet": "물품", "axis": "row", "at": 6, "count": 1}]
    ws = openpyxl.load_workbook(io.BytesIO(edited))["물품"]
    assert [ws.cell(6, c).value for c in (1, 2, 3)] == ["K-4", "지우개", 5]
    assert ws["C7"].value == "=SUM(C3:C6)"
    assert openpyxl.load_workbook(io.BytesIO(original))["물품"]["C6"].value == "=SUM(C3:C5)"  # 원본 바이트는 그대로


def test_run_edit_reports_the_failing_line():
    with pytest.raises(sandbox.CodeError) as err:
        sandbox.run_edit("ws = book['물품']\nws['A1'] = 1 / 0\n", {}, _book())
    assert err.value.line == 2 and "ZeroDivisionError" in str(err.value)


def test_run_edit_cannot_open_files():
    with pytest.raises(sandbox.CodeError) as err:
        sandbox.run_edit("book.save('/tmp/x.xlsx')\n", {}, _book())
    assert "closed process" in str(err.value) or "Error" in str(err.value)


def test_to_bytes_round_trip():
    book = open_copy(_book())
    book["물품"]["C3"] = 11
    again = openpyxl.load_workbook(io.BytesIO(to_bytes(book)))
    assert again["물품"]["C3"].value == 11


def test_to_bytes_works_without_calculation_properties():
    """calcPr가 없는 통합문서(다른 프로그램이 만든 파일)도 저장되고, 열 때 다시 계산하도록 표시된다."""
    import re
    import zipfile

    src, out = io.BytesIO(_book()), io.BytesIO()
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(out, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "xl/workbook.xml":
                data = re.sub(rb"<calcPr[^>]*/>", b"", data)
            zout.writestr(item, data)
    book = open_copy(out.getvalue())
    assert book.calculation is None
    again = openpyxl.load_workbook(io.BytesIO(to_bytes(book)))
    assert again.calculation.fullCalcOnLoad is True
