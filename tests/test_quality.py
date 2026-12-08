"""품질 진단 단위 테스트."""

from __future__ import annotations

import pandas as pd

from core.schema.quality import diagnose_dataframe, friendly_load_error


def test_diagnose_warns_on_high_missing_and_duplicates() -> None:
    df = pd.DataFrame(
        {
            "id": [1, 1, 2, 3, 4],
            "값": [10, 10, None, None, None],
            "빈열": [None, None, None, None, None],
        }
    )
    report = diagnose_dataframe(df, label="샘플")
    assert report.severity in {"warn", "error"}
    assert report.empty_col_count == 1
    assert report.duplicate_row_count >= 1
    assert report.warnings
    assert report.suggestions


def test_diagnose_ok_for_clean_frame() -> None:
    df = pd.DataFrame({"코드": ["A", "B", "C"], "금액": [1, 2, 3]})
    report = diagnose_dataframe(df, label="깨끗")
    assert report.severity == "ok"
    assert report.row_count == 3
    assert "코드" in report.suspected_key_columns


def test_diagnose_empty_is_error() -> None:
    report = diagnose_dataframe(pd.DataFrame(), label="빈표")
    assert report.severity == "error"


def test_friendly_load_error_contains_guidance() -> None:
    message = friendly_load_error(ValueError("bad zip"), path="a.xlsx")
    assert "a.xlsx" in message
    assert "확인 포인트" in message


def test_diagnose_lists_sparse_missing_columns() -> None:
    """비율이 낮아도 결측 열을 개선 제안에 포함한다."""
    df = pd.DataFrame(
        {
            "항목_코드": ["A-001", "A-002", "A-003", "A-004", "A-005", "A-006"],
            "집행_금액": [1, 2, 3, 4, 5, None],
            "집행_일자": ["2026-01-01"] * 5 + [None],
        }
    )
    report = diagnose_dataframe(df, label="집행")
    assert report.severity == "ok"
    assert {item["column"] for item in report.missing_columns} == {
        "집행_금액",
        "집행_일자",
    }
    joined = " ".join(report.suggestions)
    assert "집행_금액" in joined
    assert "집행_일자" in joined


