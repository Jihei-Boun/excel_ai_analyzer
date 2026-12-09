"""Shared test setup."""

from __future__ import annotations

import os

import pytest

from core.io import table_structure


@pytest.fixture(autouse=True)
def _no_llm_table_structure(monkeypatch):
    """Unit tests never call the LLM to read table layouts.

    Tests that exercise the LLM step pass their own fake `ask`. The live benchmark
    (BENCHMARK_LIVE=1) keeps the real step on.
    """
    if os.environ.get("BENCHMARK_LIVE") != "1":
        monkeypatch.setenv(table_structure.ENABLE_ENV, "off")
        # 질문 종류 판정(LLM)도 끈다: 판정 없이는 분석 경로로 간다.
        # 정해진 처리기를 시험하는 테스트는 request_kind를 직접 넘긴다.
        monkeypatch.setenv("EXCEL_ANALYZER_REQUEST_KIND", "off")
    table_structure._CACHE.clear()
    yield


