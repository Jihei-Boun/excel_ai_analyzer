"""Cell-by-cell grading of edit cases (synthetic workbooks only)."""

from __future__ import annotations

import shutil
from pathlib import Path

import openpyxl
import pytest

from tests.benchmark.edit_check import check_edits, parse_edits

needs_soffice = pytest.mark.skipif(
    not (shutil.which("soffice") or shutil.which("libreoffice")), reason="LibreOffice is not installed"
)


def _book(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "물품"
    ws["A1"] = "물품 목록"
    ws.merge_cells("A1:C1")
    ws.append(["코드", "이름", "수량"])
    for code, name, qty in [("K-1", "연필", 10), ("K-2", "공책", 20), ("K-3", "자", 30)]:
        ws.append([code, name, qty])
    ws["B6"] = "합계"
    ws["C6"] = "=SUM(C3:C5)"
    wb.save(path)
    return path


def _edit(src: Path, dst: Path, change) -> Path:
    wb = openpyxl.load_workbook(src)
    change(wb)
    wb.save(dst)
    return dst


def test_parse_all_forms():
    spec = parse_edits(
        [
            "표_물품!C4 = 25",
            "[계산 결과] 표_물품!C6 = 65",
            "표_물품!B4 = [빈 셀]",
            "행 삭제: 표_물품 5행",
            "행 삽입: 표_물품 3행",
            "병합 해제: 표_물품!A1:C1",
        ]
    )
    assert not spec.unreadable
    assert spec.cells[("표_물품", 4, 3)] == ("25", False)
    assert spec.cells[("표_물품", 6, 3)] == ("65", True)
    assert spec.deleted == {"표_물품": [5]} and spec.inserted == {"표_물품": [3]}
    assert spec.unmerged == {"표_물품": ["A1:C1"]}
    assert parse_edits(["없음"]).nothing
    assert parse_edits(["C4를 25로"]).unreadable == ["C4를 25로"]


def test_no_copy():
    assert check_edits(Path("x.xlsx"), None, ["없음"])["ok"] is True
    assert check_edits(Path("x.xlsx"), None, ["표_물품!C4 = 25"])["ok"] is False


@needs_soffice
def test_value_edit_and_recalculated_total(tmp_path):
    src = _book(tmp_path / "a.xlsx")
    out = _edit(src, tmp_path / "b.xlsx", lambda wb: wb["물품"].__setitem__("C4", 25))
    lines = ["표_물품!C4 = 25", "[계산 결과] 표_물품!C6 = 65"]
    assert check_edits(src, out, lines) == {
        "ok": True,
        "format": False,
        "problems": [],
        "problem_count": 0,
        "value_only": [],
        "cells_checked": 15,
    }
    wrong = check_edits(src, out, ["표_물품!C4 = 25", "[계산 결과] 표_물품!C6 = 60"])
    assert wrong["ok"] is False and "C6: formula gives 65" in wrong["problems"][0]


@needs_soffice
def test_unlisted_change_new_sheet_and_overwritten_formula(tmp_path):
    src = _book(tmp_path / "a.xlsx")

    def change(wb):
        wb["물품"]["C4"] = 25
        wb["물품"]["C6"] = 65  # 수식을 값으로 덮어씀
        wb["물품"]["B3"] = "볼펜"  # 요청에 없는 변경
        wb.create_sheet("결과")

    result = check_edits(src, _edit(src, tmp_path / "b.xlsx", change), ["표_물품!C4 = 25", "[계산 결과] 표_물품!C6 = 65"])
    assert result["ok"] is False
    assert result["problems"][0] == "new sheet: 결과"
    assert result["format"] is False
    assert result["value_only"] == ["물품!C6: right value 65 but no formula"]
    assert any("B3: unexpected change '연필' -> '볼펜'" in p for p in result["problems"])


@needs_soffice
def test_row_delete_with_moved_formula(tmp_path):
    src = _book(tmp_path / "a.xlsx")

    def change(wb):
        ws = wb["물품"]
        ws.delete_rows(4)
        ws["C5"] = "=SUM(C3:C4)"

    lines = ["행 삭제: 표_물품 4행", "[계산 결과] 표_물품!C5 = 40"]
    assert check_edits(src, _edit(src, tmp_path / "b.xlsx", change), lines)["ok"] is True


@needs_soffice
def test_unmerge(tmp_path):
    src = _book(tmp_path / "a.xlsx")
    out = _edit(src, tmp_path / "b.xlsx", lambda wb: wb["물품"].unmerge_cells("A1:C1"))
    assert check_edits(src, out, ["병합 해제: 표_물품!A1:C1"])["ok"] is True
    kept = check_edits(src, src, ["병합 해제: 표_물품!A1:C1"])
    assert kept["ok"] is False and kept["problems"] == ["물품: unexpected merge A1:C1"]


@needs_soffice
def test_nothing_but_file_changed(tmp_path):
    src = _book(tmp_path / "a.xlsx")
    out = _edit(src, tmp_path / "b.xlsx", lambda wb: wb.create_sheet("결과"))
    assert check_edits(src, src, ["없음"])["ok"] is True
    assert check_edits(src, out, ["없음"])["problems"] == ["new sheet: 결과"]


@needs_soffice
def test_right_value_without_formula_is_format(tmp_path):
    src = _book(tmp_path / "a.xlsx")

    def change(wb):
        ws = wb["물품"]
        ws["C4"] = 25
        ws["D2"] = "두 배"
        for row in (3, 4, 5):
            ws.cell(row, 4, value=f"=C{row}*2")
        ws["D6"] = 130  # 새 칸에 계산한 값을 그대로 씀

    lines = ["표_물품!C4 = 25", "[계산 결과] 표_물품!C6 = 65", "표_물품!D2 = 두 배"]
    lines += [f"[계산 결과] 표_물품!D{row} = {value}" for row, value in ((3, 20), (4, 50), (5, 60), (6, 130))]
    result = check_edits(src, _edit(src, tmp_path / "b.xlsx", change), lines)
    assert result["ok"] is False and result["format"] is True
    assert result["value_only"] == ["물품!D6: right value 130 but no formula"]
