"""측정기가 표 여러 개(inputs)와 변환(operation: transform) 문항을 앱·CLI와 같은 입구로 돌리는지. 모델은 가짜."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from tests.benchmark.runner import input_names, run_case_live
from tests.benchmark.schema import load_case_dict


@pytest.mark.parametrize(
    ("inputs", "names"),
    [
        ([{"file": "a.xlsx", "sheet": "1월"}, {"file": "a.xlsx", "sheet": "2월"}], ["1월", "2월"]),
        ([{"file": "a.xlsx"}, {"file": "b.xlsx"}], ["a.xlsx", "b.xlsx"]),
        (
            [{"file": "a.xlsx", "sheet": "x"}, {"file": "a.xlsx", "sheet": "y"}, {"file": "b.xlsx", "sheet": "z"}],
            ["a.xlsx / x", "a.xlsx / y", "b.xlsx / z"],
        ),
    ],
)
def test_input_names_follow_the_app(inputs, names) -> None:
    assert input_names(inputs) == names


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch):
    seen: list[str] = []

    def _set(actions: list[dict]):
        replies = iter(json.dumps(a, ensure_ascii=False) for a in actions)

        def _factory(*_a, **_k):
            def _chat(messages):
                seen.append(messages[-1]["content"])
                return next(replies)

            return _chat

        monkeypatch.setattr("core.analysis.step_engine.ollama_chat", _factory)
        return seen

    return _set


def _write(path: Path, **sheets: pd.DataFrame) -> None:
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        for name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=name, index=False)


def test_case_with_several_sheets_gives_the_engine_every_table(tmp_path: Path, fake_model) -> None:
    _write(
        tmp_path / "월별.xlsx",
        **{"1월": pd.DataFrame({"품목": ["A"], "수량": [1]}), "2월": pd.DataFrame({"품목": ["A"], "수량": [2]})},
    )
    seen = fake_model(
        [
            {"action": "python", "code": "result = pd.concat([tables['1월'], tables['2월']]).groupby('품목', as_index=False)['수량'].sum()", "save_as": "합"},
            {"action": "answer", "table": "합", "note": "합쳤습니다."},
        ]
    )
    case = load_case_dict(
        {
            "id": "m1",
            "question": "두 달 합계",
            "inputs": [{"file": "월별.xlsx", "sheet": "1월"}, {"file": "월별.xlsx", "sheet": "2월"}],
        }
    )
    result = run_case_live(case, datasets_dir=tmp_path, base_url="http://x", model="m")
    assert '"1월"' in seen[0] and '"2월"' in seen[0]
    assert result.details["engine_stopped"] == "answered"
    assert result.details["result_preview"] == [{"품목": "A", "수량": 3}]


def test_transform_case_is_graded_on_the_new_sheet(tmp_path: Path, fake_model) -> None:
    _write(tmp_path / "명단.xlsx", 명단=pd.DataFrame({"이름": ["가", "나"], "부서": ["영업", "개발"]}))
    fake_model(
        [
            {"action": "python", "code": "t = tables['명단']\nresult = t[t['부서'] == '영업']", "save_as": "영업"},
            {"action": "answer", "table": "영업", "note": "뽑았습니다."},
        ]
    )
    case = load_case_dict({"id": "t1", "dataset": "명단.xlsx", "question": "영업만 새 시트로", "operation": "transform"})
    result = run_case_live(case, datasets_dir=tmp_path, base_url="http://x", model="m")
    assert result.details["new_sheet"] == "영업"
    assert result.details["source_sheets_kept"] is True
    assert result.details["result_preview"] == [{"이름": "가", "부서": "영업"}]


def test_case_graded_by_a_person_is_left_for_reading(tmp_path: Path, fake_model) -> None:
    """사람이 판정하는 문항은 표가 나와도 "정답"으로 세지 않고 사람이 읽도록 남긴다."""
    _write(tmp_path / "명단.xlsx", 명단=pd.DataFrame({"이름": ["가", "나"], "부서": ["영업", "개발"]}))
    case_dict = {"id": "p1", "dataset": "명단.xlsx", "question": "영업 사람", "expected": {"manual_grade": True}}
    for manual, outcome in ((True, "needs_reading"), (False, "correct")):
        fake_model(
            [
                {"action": "python", "code": "t = tables['표']\nresult = t[t['부서'] == '영업']", "save_as": "영업"},
                {"action": "answer", "table": "영업", "note": "뽑았습니다."},
            ]
        )
        case_dict["expected"]["manual_grade"] = manual
        result = run_case_live(load_case_dict(case_dict), datasets_dir=tmp_path, base_url="http://x", model="m")
        assert result.outcome == outcome
