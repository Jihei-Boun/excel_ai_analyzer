"""Benchmark cases and datasets load (no live LLM).

Included in normal pytest. Live suite is separate (`benchmark_live` / runner --live).
"""

from __future__ import annotations

import pytest

from tests.benchmark.generate_datasets import ensure_datasets
from tests.benchmark.runner import run_suite
from tests.benchmark.schema import load_all_cases


@pytest.fixture(scope="module", autouse=True)
def _datasets() -> None:
    ensure_datasets(force=True)


def test_benchmark_datasets_exist() -> None:
    paths = ensure_datasets(force=False)
    assert len(paths) >= 8
    for path in paths.values():
        assert path.is_file()


def test_benchmark_cases_load() -> None:
    cases = load_all_cases()
    assert len(cases) >= 30
    domains = {c.domain for c in cases}
    for required in (
        "budget",
        "sales",
        "inventory",
        "hr",
        "survey",
        "sensor",
        "orders",
        "dirty",
        "negative",
        "ambiguous",
        "multi",
    ):
        assert required in domains


def test_every_input_file_of_a_generated_case_exists() -> None:
    """표를 만드는 스크립트가 있는 문항(heldout 원본 제외)은 입력 파일이 모두 만들어진다."""
    paths = ensure_datasets(force=False)
    for case in load_all_cases(domains=["multi"]):
        for item in case.inputs:
            assert item["file"] in paths, (case.id, item["file"])


@pytest.mark.benchmark_live
def test_live_benchmark_opt_in() -> None:
    """Skipped unless -m benchmark_live and Ollama is available.

    Prefer: python -m tests.benchmark.runner --live
    """
    import os

    if not os.environ.get("BENCHMARK_LIVE"):
        pytest.skip("Set BENCHMARK_LIVE=1 to run live Ollama benchmark in pytest")
    summary = run_suite(live=True, save=True)
    assert summary["total_cases"] >= 1
