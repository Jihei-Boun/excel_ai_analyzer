"""측정 결과 파일은 benchmark_results 맨 위가 아니라 runs/<날짜> 폴더(또는 지정한 실행 폴더)에 쌓인다."""

from __future__ import annotations

import json
from pathlib import Path

from tests.benchmark.metrics import save_summary


def test_result_goes_to_a_date_folder_in_runs_and_latest_stays_on_top(tmp_path: Path) -> None:
    path = save_summary({"total_cases": 1}, tmp_path)
    day = path.name[:10]  # 파일 이름은 그대로 "YYYY-MM-DD_HHMMSS.json"
    assert path.parent == tmp_path / "runs" / day
    assert path.name.endswith(".json") and path.name[10] == "_"
    assert [p.name for p in tmp_path.glob("*.json")] == ["latest.json"]
    assert json.loads((tmp_path / "latest.json").read_text(encoding="utf-8")) == {"total_cases": 1}


def test_a_given_run_folder_is_used(tmp_path: Path) -> None:
    path = save_summary({"total_cases": 2}, tmp_path, tmp_path / "ab" / "after")
    assert path.parent == tmp_path / "ab" / "after"
    assert (tmp_path / "latest.json").is_file()
