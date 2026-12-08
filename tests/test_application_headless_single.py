"""CLI analyze (표 하나·여러 개)가 새 엔진으로 답하고, 그 답을 계약 1.0 응답에 그대로 옮기는지.

모델은 정해 둔 답을 차례로 돌려주는 가짜로 바꾼다. 엔진과 코드 실행 상자는 진짜로 돈다.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from core.application import analyze_excel
from core.application.contracts import CLI_EXIT_CODES
from tests.application_support import base_request, write_table


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch):
    """fake_model([행동, ...]) — 엔진이 모델을 부를 때마다 다음 행동(JSON)을 준다. 받은 메시지는 seen에 남는다."""
    seen: list[list[dict[str, str]]] = []

    def _set(actions: list[dict]):
        replies = iter(json.dumps(a, ensure_ascii=False) for a in actions)

        def _factory(*_a, **_k):
            def _chat(messages):
                seen.append([dict(m) for m in messages])
                return next(replies)

            return _chat

        monkeypatch.setattr("core.analysis.step_engine.ollama_chat", _factory)
        return seen

    return _set


GROUP_SUM = {
    "action": "python",
    "code": "result = tables['표'].groupby('지역')['매출'].sum().to_frame()",
    "save_as": "지역별",
}


def test_single_answer_becomes_a_success_response(tmp_path: Path, fake_model) -> None:
    fake_model([GROUP_SUM, {"action": "answer", "table": "지역별", "note": "지역별 합계입니다."}])
    path = write_table(tmp_path / "sales.xlsx", {"지역": ["서울", "부산", "서울"], "매출": [10, 20, 5]})
    before = path.read_bytes()
    response = analyze_excel(base_request(tmp_path, paths=[path], prompt="지역별 매출 합계"))
    assert response["status"] == "success"
    assert response["text"] == "지역별 합계입니다."
    assert response["data"]["route"] == "step_engine"
    assert response["data"]["engine_stopped"] == "answered"
    assert response["data"]["columns"] == ["지역", "매출"]
    assert {r["지역"]: r["매출"] for r in response["data"]["preview_records"]} == {"부산": 20, "서울": 15}
    assert [a["artifact_id"] for a in response["artifacts"]] == ["result-table"]
    # 새 엔진의 답은 계획 검증을 거치지 않는다. 검증했다고 적지 않는다.
    assert response["safety"]["validation_status"] == "not_run"
    assert path.read_bytes() == before


def test_question_back_is_cannot_plan_with_the_question(tmp_path: Path, fake_model) -> None:
    fake_model([{"action": "ask", "message": "어느 열을 기준으로 할까요?"}])
    path = write_table(tmp_path / "sales.xlsx")
    response = analyze_excel(base_request(tmp_path, paths=[path], prompt="비교해줘"))
    assert response["status"] == "cannot_plan"
    assert response["error"]["code"] == "needs_clarification"
    assert response["text"] == "어느 열을 기준으로 할까요?"
    assert response["artifacts"] == []


def test_several_files_reach_the_engine_by_their_names(tmp_path: Path, fake_model) -> None:
    seen = fake_model(
        [
            {
                "action": "python",
                "code": "result = pd.concat([tables['1월.xlsx'], tables['2월.xlsx']])",
                "save_as": "합침",
            },
            {"action": "answer", "table": "합침", "note": "두 달을 합쳤습니다."},
        ]
    )
    jan = write_table(tmp_path / "1월.xlsx", {"상품": ["A"], "수량": [1]})
    feb = write_table(tmp_path / "2월.xlsx", {"상품": ["B"], "수량": [2]})
    response = analyze_excel(base_request(tmp_path, paths=[jan, feb], prompt="두 달 합쳐줘"))
    assert response["status"] == "success"
    assert response["data"]["analysis_mode"] == "multi"
    assert response["data"]["shape"] == [2, 2]
    first = seen[0][-1]["content"]
    assert '"1월.xlsx"' in first and '"2월.xlsx"' in first


def test_same_display_name_gets_the_source_id(tmp_path: Path, fake_model) -> None:
    seen = fake_model([{"action": "ask", "message": "?"}])
    a = write_table(tmp_path / "a" / "data.xlsx")
    b = write_table(tmp_path / "b" / "data.xlsx")
    analyze_excel(base_request(tmp_path, paths=[a, b], prompt="비교", display_names=["data.xlsx", "data.xlsx"]))
    first = seen[0][-1]["content"]
    assert '"data.xlsx"' in first and '"data.xlsx [file-2]"' in first


def test_chart_becomes_an_artifact(tmp_path: Path, fake_model, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXCEL_ANALYZER_CHARTS_DIR", str(tmp_path / "charts"))
    chart = {"type": "vertical_bar", "labels": "지역", "values": ["매출"]}
    fake_model([GROUP_SUM, {"action": "answer", "table": "지역별", "note": "끝", "chart": chart}])
    path = write_table(tmp_path / "sales.xlsx", {"지역": ["서울", "부산"], "매출": [10, 20]})
    response = analyze_excel(base_request(tmp_path, paths=[path], prompt="지역별 매출 막대그래프"))
    assert response["data"]["chart"] == chart
    kinds = {a["kind"] for a in response["artifacts"]}
    assert kinds == {"chart", "table"}


def test_chart_that_cannot_be_drawn_is_a_warning(tmp_path: Path, fake_model) -> None:
    bad = {"type": "pie", "labels": "월", "values": ["매출"]}
    fake_model([GROUP_SUM, {"action": "answer", "table": "지역별", "note": "끝", "chart": bad}])
    path = write_table(tmp_path / "sales.xlsx", {"지역": ["서울", "부산"], "매출": [10, 20]})
    response = analyze_excel(base_request(tmp_path, paths=[path], prompt="지역별 매출"))
    assert response["status"] == "success"
    assert [w["code"] for w in response["warnings"]] == ["chart_not_drawn"]


def test_model_error_is_execution_failed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def _factory(*_a, **_k):
        def _chat(_messages):
            raise RuntimeError("model broke")

        return _chat

    monkeypatch.setattr("core.analysis.step_engine.ollama_chat", _factory)
    path = write_table(tmp_path / "sales.xlsx")
    response = analyze_excel(base_request(tmp_path, paths=[path], prompt="합계"))
    assert response["status"] == "execution_failed"
    assert response["error"]["exception_type"] == "RuntimeError"
    assert response["artifacts"] == []


def test_cli_exit_code_follows_the_answer(
    tmp_path: Path, fake_model, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_model([{"action": "ask", "message": "어떤 기간인가요?"}])
    path = write_table(tmp_path / "sales.xlsx")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(base_request(tmp_path, paths=[path], prompt="추이"))))
    from core.application.cli import main

    code = main()
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["status"] == "cannot_plan"
    assert code == CLI_EXIT_CODES["cannot_plan"]


def test_headless_does_not_import_streamlit(tmp_path: Path, fake_model) -> None:
    fake_model([{"action": "ask", "message": "?"}])
    retained = {name: mod for name, mod in sys.modules.items() if name == "streamlit" or name.startswith("streamlit.")}
    for name in list(retained):
        del sys.modules[name]
    from core.application.headless import analyze_excel as fresh_analyze

    path = write_table(tmp_path / "sales.xlsx")
    fresh_analyze(base_request(tmp_path, paths=[path], prompt="요약"))
    assert "streamlit" not in sys.modules
    sys.modules.update(retained)
