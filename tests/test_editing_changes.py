"""Change list and checks of an edited copy (synthetic workbooks)."""

from __future__ import annotations

import io

import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference

from core.analysis import sandbox
from core.editing import recalc
from core.editing.changes import compare, describe

needs_lo = pytest.mark.skipif(not recalc.available(), reason="LibreOffice is not installed")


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
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _edit(code: str, original: bytes | None = None):
    original = original or _book()
    edited, moves = sandbox.run_edit(code, {}, original)
    return original, edited, moves


def test_unchanged_copy_is_empty():
    original, edited, moves = _edit("pass\n")
    changes = compare(original, edited, moves)
    assert changes.empty and not changes.problems
    assert describe(changes).startswith("No cell value, row, column, merge or sheet differs")


def test_value_edit_is_listed():
    original, edited, moves = _edit("book['물품']['C4'] = 25\n")
    changes = compare(original, edited, moves)
    assert changes.cells == [{"sheet": "물품", "cell": "C4", "before": 20, "after": 25}]


def test_inserted_row_lists_only_new_cells_not_moved_ones():
    code = "ws = book['물품']\nws.insert_rows(5)\nws['A5'], ws['B5'], ws['C5'] = 'K-4', '지우개', 5\n"
    original, edited, moves = _edit(code)
    changes = compare(original, edited, moves)
    assert [c["cell"] for c in changes.cells] == ["A5", "B5", "C5"]  # 내려간 행과 SUM(C3:C6)은 변경이 아님
    assert moves == [{"sheet": "물품", "axis": "row", "at": 5, "count": 1}]
    assert "1 rows inserted at 5 on sheet 물품." in describe(changes)


@needs_lo
def test_followed_total_and_new_error_with_recalculation():
    original, edited, moves = _edit("book['물품']['C4'] = 25\nbook['물품']['D2'] = '=1/0'\n")
    changes = compare(original, edited, moves, original_values=recalc.recalculate(original), edited_values=recalc.recalculate(edited))
    assert changes.recalculated
    assert changes.followed == [{"sheet": "물품", "cell": "C6", "before": 60, "after": 65}]
    assert changes.new_errors == [{"sheet": "물품", "cell": "D2", "error": "#DIV/0!"}]
    assert changes.problems == ["new formula error #DIV/0! in 물품!D2"]


def test_deleting_referenced_rows_is_a_problem():
    original, edited, moves = _edit("book['물품'].delete_rows(3, 3)\n")
    changes = compare(original, edited, moves)
    assert changes.problems == ["new formula error #REF! in 물품!C3"]


def test_unmerge_is_listed_and_a_style_change_is_a_problem():
    code = "from openpyxl.styles import Font\nws = book['물품']\nws.unmerge_cells('A1:C1')\nws['A2'].font = Font(bold=True)\n"
    original, edited, moves = _edit(code)
    changes = compare(original, edited, moves)
    assert changes.merges_removed == ["물품!A1:C1"]
    assert changes.style_changes == ["물품!A2"]
    assert changes.problems == ["font, fill or border changed in 1 cells (this tool cannot change formatting)"]
    assert "Merges removed: 물품!A1:C1." in describe(changes)


def test_added_chart_is_a_problem():
    code = (
        "from openpyxl.chart import BarChart, Reference\n"
        "ws = book['물품']\nch = BarChart()\nch.add_data(Reference(ws, min_col=3, min_row=3, max_row=5))\n"
        "ws.add_chart(ch, 'E2')\n"
    )
    original, edited, moves = _edit(code)
    assert compare(original, edited, moves).problems == ["chart on sheet 물품 was added (this tool cannot add it)"]


def test_lost_chart_is_a_problem():
    wb = openpyxl.load_workbook(io.BytesIO(_book()))
    ws = wb["물품"]
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=3, min_row=3, max_row=5))
    ws.add_chart(chart, "E2")
    out = io.BytesIO()
    wb.save(out)
    with_chart = out.getvalue()
    without = io.BytesIO()
    openpyxl.load_workbook(io.BytesIO(_book())).save(without)
    changes = compare(with_chart, without.getvalue(), [])
    assert "chart of the original is gone from the copy" in changes.problems


def test_to_dict_is_json_ready():
    import json

    original, edited, moves = _edit("book['물품']['C4'] = 25\n")
    data = compare(original, edited, moves).to_dict()
    assert json.loads(json.dumps(data))["count"] == 1
    assert data["recalculated"] is False
