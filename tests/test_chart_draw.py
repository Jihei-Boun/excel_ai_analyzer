"""새 엔진 차트 (core/display/chart_draw.py): 그릴 수 있는지 사실만 확인하고, 모델이 고른 대로 그린다."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from core.display import chart_draw

TABLE = pd.DataFrame({"월": ["7월", "8월", "9월"], "건수": [3, 5, 4], "증감": [0, 2, -1], "비고": ["a", "b", "c"]})


@pytest.mark.parametrize("kind", chart_draw.CHART_TYPES)
def test_every_chart_type_draws(kind: str, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EXCEL_ANALYZER_CHARTS_DIR", str(tmp_path))
    spec = {"type": kind, "labels": "월", "values": ["건수"]}
    assert chart_draw.check(spec, TABLE) is None
    assert Path(chart_draw.draw(spec, TABLE, title="제목")).is_file()


def test_several_y_columns_draw(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EXCEL_ANALYZER_CHARTS_DIR", str(tmp_path))
    spec = {"type": "vertical_bar", "labels": "월", "values": ["건수", "증감"]}
    assert chart_draw.check(spec, TABLE) is None
    assert chart_draw.draw(spec, TABLE)


@pytest.mark.parametrize(
    ("spec", "fact"),
    [
        ({"type": "donut", "labels": "월", "values": ["건수"]}, "chart type 'donut' is not one of"),
        ({"type": "vertical_bar", "labels": "달", "values": ["건수"]}, "chart columns ['달'] are not in the answer table"),
        ({"type": "vertical_bar", "labels": "월", "values": ["비고"]}, "chart values columns ['비고'] are not numeric"),
        ({"type": "pie", "labels": "월", "values": ["증감"]}, "a pie chart cannot show negative values"),
        ({"type": "pie", "labels": "월", "values": ["건수", "증감"]}, "a pie chart takes exactly one values column"),
        ("bar", "chart must be an object"),
    ],
)
def test_check_states_what_cannot_be_drawn(spec, fact: str) -> None:
    assert fact in chart_draw.check(spec, TABLE)


def test_single_y_given_as_a_string_is_accepted() -> None:
    assert chart_draw.check({"type": "line", "labels": "월", "values": "건수"}, TABLE) is None


def test_numbers_in_an_object_column_count_as_numbers(tmp_path, monkeypatch) -> None:
    """원본 칸에서 뽑은 표는 숫자도 object 열로 온다. 값이 모두 숫자면 그릴 수 있다."""
    monkeypatch.setenv("EXCEL_ANALYZER_CHARTS_DIR", str(tmp_path))
    table = pd.DataFrame({"지점": ["가", "나"], "값": pd.Series([120, 90.5], dtype=object)})
    spec = {"type": "vertical_bar", "labels": "지점", "values": ["값"]}
    assert chart_draw.check(spec, table) is None
    assert chart_draw.draw(spec, table)


def test_text_in_an_object_column_is_not_a_number() -> None:
    table = pd.DataFrame({"지점": ["가", "나"], "값": pd.Series([120, "휴직"], dtype=object)})
    problem = chart_draw.check({"type": "line", "labels": "지점", "values": ["값"]}, table)
    assert "not numeric" in problem
