"""측정 결과 파일은 benchmark_results 맨 위가 아니라 실행 폴더에 쌓인다."""

from __future__ import annotations

import json
from pathlib import Path

from tests.benchmark.metrics import save_summary


def test_result_goes_to_runs_and_latest_stays_on_top(tmp_path: Path) -> None:
    path = save_summary({"total_cases": 1}, tmp_path)
    assert path.parent == tmp_path / "runs"
    assert [p.name for p in tmp_path.glob("*.json")] == ["latest.json"]
    assert json.loads((tmp_path / "latest.json").read_text(encoding="utf-8")) == {"total_cases": 1}


def test_a_given_run_folder_is_used(tmp_path: Path) -> None:
    path = save_summary({"total_cases": 2}, tmp_path, tmp_path / "ab" / "after")
    assert path.parent == tmp_path / "ab" / "after"
    assert (tmp_path / "latest.json").is_file()
