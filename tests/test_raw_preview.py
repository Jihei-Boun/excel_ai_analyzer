"""미리보기의 '원본 그대로': 시트의 칸을 엑셀과 같은 자리로 보여 주는지."""

from __future__ import annotations

import datetime as dt
import sys

import openpyxl
from streamlit.testing.v1 import AppTest

from core.io.excel_loader import read_sheet_as_is


def _workbook(path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "표"
    sheet["A2"] = "분류"
    sheet["B2"] = "금액"
    for row in (["가", 10], ["나", 2.5], ["소계", 12.5], ["N/A", None]):
        sheet.append(row)
    sheet["C3"] = dt.date(2026, 1, 2)
    sheet.merge_cells("A2:A3")
    book.save(path)
    return path


def test_rows_and_columns_match_excel(tmp_path) -> None:
    raw = read_sheet_as_is(_workbook(tmp_path / "a.xlsx"), "표")

    assert list(raw.columns) == ["A", "B", "C"]
    assert list(raw.index) == [1, 2, 3, 4, 5, 6]
    assert raw.loc[1].tolist() == ["", "", ""]  # 위쪽 빈 행도 남는다
    assert raw.loc[2, "A"] == "분류"
    assert raw.loc[3].tolist() == ["", "10", "2026-01-02"]  # 병합된 칸은 첫 칸에만 값이 있다
    assert raw.loc[5].tolist() == ["소계", "12.5", ""]
    assert raw.loc[6].tolist() == ["N/A", "", ""]  # 글자 'N/A'는 빈 칸이 아니다


def test_row_limit(tmp_path) -> None:
    assert len(read_sheet_as_is(_workbook(tmp_path / "a.xlsx"), "표", rows=3)) == 3


def _page(path: str) -> None:
    import pandas as pd
    import streamlit as st

    from ui import preview

    st.session_state.setdefault("uploaded_files", [{"id": "a", "name": "a.xlsx", "path": path, "current_sheet": "표"}])
    st.session_state.setdefault("preview_file_id", "a")
    st.session_state.setdefault("file_frames", {"a": pd.DataFrame({"분류": ["가", "나"], "금액": [10, 2.5]})})
    preview.get_preview_context = lambda: ("a", st.session_state.uploaded_files[0], st.session_state.file_frames["a"])
    preview.render_preview_section()


def test_switching_the_view_shows_the_subtotal_row(tmp_path, monkeypatch) -> None:
    # AppTest는 __main__을 화면 스크립트로 바꿔 둔다. 되돌리지 않으면 뒤 테스트의 작업용 프로세스가 그 스크립트를 다시 실행한다.
    monkeypatch.setitem(sys.modules, "__main__", sys.modules["__main__"])
    page = AppTest.from_function(_page, args=(str(_workbook(tmp_path / "a.xlsx")),)).run()
    assert not page.exception
    assert len(page.dataframe[0].value) == 2

    page.radio(key="preview_view").set_value("원본 그대로").run()
    assert not page.exception
    assert "소계" in page.dataframe[0].value["A"].tolist()

    page.radio(key="preview_view").set_value("계산에 쓰는 표").run()
    assert len(page.dataframe[0].value) == 2
