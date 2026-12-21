"""요청의 시간 제한(timeout_seconds)을 CLI가 지키는지.

부르는 쪽(coding_agent)은 시간 제한이 지나면 프로세스를 끝낸다. 그 전에 멈추고 timeout 응답을 써야
몇 단계까지 했는지와 경고가 남는다. 모델은 느린 가짜로 바꾼다. 엔진과 코드 실행 상자는 진짜로 돈다.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from openpyxl import Workbook

from core import deadline
from core.analysis import step_engine
from core.application import analyze_excel
from core.application.contracts import CLI_EXIT_CODES, DEFAULT_TIMEOUT_SECONDS
from core.application.headless import work_seconds
from core.application.transform import transform_excel
from tests.application_support import base_request, write_table

LOOK = json.dumps({"action": "look", "table": "표", "rows": "all"})


def _slow_model(monkeypatch: pytest.MonkeyPatch, seconds: float) -> list[int]:
    """부를 때마다 seconds초 걸려 같은 'look' 행동을 주는 가짜 모델. 부른 횟수를 센다.

    진짜 모델 호출(step_engine.ollama_chat)처럼 남은 시간보다 오래 기다리지 않고, 마감에 끊기면 DeadlineExceeded.
    """
    calls: list[int] = []

    def _factory(*_a, **_k):
        def _chat(_messages):
            calls.append(1)
            wait = deadline.cap(seconds)
            time.sleep(wait)
            if wait < seconds:
                raise deadline.DeadlineExceeded("the request's time limit was reached")
            return LOOK

        return _chat

    monkeypatch.setattr("core.analysis.step_engine.ollama_chat", _factory)
    return calls


def test_without_a_deadline_nothing_changes() -> None:
    assert not deadline.expired()
    assert deadline.cap(600) == 600


def test_cap_shortens_waits_and_refuses_after_the_deadline() -> None:
    with deadline.until(0.2):
        assert deadline.cap(600) <= 0.2
        time.sleep(0.25)
        assert deadline.expired()
        with pytest.raises(deadline.DeadlineExceeded):
            deadline.cap(600)
    assert not deadline.expired()


def test_engine_stops_before_a_step_once_time_is_up() -> None:
    calls: list[int] = []

    def chat(_messages):
        calls.append(1)
        return LOOK

    with deadline.until(0):
        res = step_engine.run("질문", {"표": write_frame()}, chat)
    assert res.stopped == "time limit"
    assert calls == []


def test_engine_stops_when_a_model_call_runs_out_of_time() -> None:
    def chat(_messages):
        raise deadline.DeadlineExceeded("the request's time limit was reached")

    res = step_engine.run("질문", {"표": write_frame()}, chat)
    assert res.stopped == "time limit"
    assert res.steps == []


def test_analyze_answers_timeout_before_the_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _slow_model(monkeypatch, 0.4)
    path = write_table(tmp_path / "sales.xlsx")
    started = time.perf_counter()
    response = analyze_excel(base_request(tmp_path, paths=[path], prompt="합계", timeout_seconds=1.0))
    elapsed = time.perf_counter() - started
    assert response["status"] == "timeout"
    assert response["error"]["code"] == "timeout"
    assert response["error"]["retryable"] is True
    assert response["text"] == step_engine.TIME_LIMIT_REPLY
    assert response["data"]["engine_stopped"] == "time limit"
    assert response["data"]["engine_steps"] == len(calls) - 1 >= 1  # 마지막 호출은 마감에 끊겼다
    assert elapsed < 1.0  # 부르는 쪽이 끝내기 전에 응답한다
    assert CLI_EXIT_CODES[response["status"]] == 6


def test_transform_answers_timeout_and_writes_no_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _slow_model(monkeypatch, 0.4)
    book = Workbook()
    book.active.append(["이름", "점수"])
    book.active.append(["가", 1])
    source = tmp_path / "in" / "book.xlsx"
    source.parent.mkdir()
    book.save(source)
    out = tmp_path / "out"
    out.mkdir()
    response = transform_excel(
        {
            "contract_version": "1.0",
            "request_id": "t-1",
            "operation": "transform",
            "source": {"path": str(source)},
            "user_prompt": "점수만 뽑아줘",
            "timeout_seconds": 1.0,
            "model": {"base_url": "http://127.0.0.1:11434", "name": "m"},
            "output_directory": str(out),
            "policies": {"output_mode": "copy_with_new_sheet"},
        }
    )
    assert response["status"] == "timeout"
    assert response["artifacts"] == []
    assert list(out.iterdir()) == []


def test_work_time_leaves_room_to_write_the_response() -> None:
    now = time.perf_counter()
    assert DEFAULT_TIMEOUT_SECONDS == 300
    assert 294 < work_seconds(300, now) <= 295
    assert 0.8 < work_seconds(1.0, now) <= 0.9


def write_frame():
    import pandas as pd

    return pd.DataFrame({"항목": ["A"], "값": [1]})


def test_model_call_waits_only_the_time_left(monkeypatch: pytest.MonkeyPatch) -> None:
    import requests

    waits: list[float] = []

    def _post(*_a, timeout, **_k):
        """모델이 답하지 않는 서버: timeout만큼 기다린 뒤 끊긴다."""
        waits.append(timeout)
        time.sleep(min(timeout, 0.1))
        raise requests.ReadTimeout("read timed out")

    monkeypatch.setattr(requests, "post", _post)
    chat = step_engine.ollama_chat("m", "http://127.0.0.1:9")
    with pytest.raises(requests.ReadTimeout):  # 마감이 없으면 모델 한 번의 한도(600초) 그대로
        chat([])
    assert waits == [600]
    with deadline.until(0.05):
        with pytest.raises(deadline.DeadlineExceeded):  # 마감에 끊긴 호출은 시간 제한으로 알린다
            chat([])
        assert waits[-1] <= 0.05
        with pytest.raises(deadline.DeadlineExceeded):  # 마감이 지났으면 부르지도 않는다
            chat([])
    assert len(waits) == 2
