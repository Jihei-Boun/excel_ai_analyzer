"""모델의 답이 길이 한도에서 끊겼을 때: 실행하지 않고 사실을 알린 뒤 계속한다."""

from __future__ import annotations

import json

import pandas as pd
import pytest
import requests

from core.analysis import step_engine
from core.constants import OLLAMA_NUM_PREDICT


def _server(monkeypatch, *replies: tuple[str, str]) -> list[dict]:
    """(글, done_reason)을 차례로 돌려주는 가짜 Ollama. 받은 요청을 모은다."""
    sent: list[dict] = []
    left = iter(replies)

    class Reply:
        def __init__(self, content: str, reason: str) -> None:
            self.body = {"message": {"content": content}, "done_reason": reason}

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return self.body

    def _post(_url, json, timeout):
        sent.append({**json, "messages": list(json["messages"])})
        return Reply(*next(left))

    monkeypatch.setattr(requests, "post", _post)
    return sent


def test_every_request_carries_the_limit(monkeypatch) -> None:
    sent = _server(monkeypatch, ("{}", "stop"))
    assert step_engine.ollama_chat("m")([{"role": "user", "content": "q"}]) == "{}"
    assert sent[0]["options"]["num_predict"] == OLLAMA_NUM_PREDICT


@pytest.mark.parametrize("text", ["", '{"action": "python", "code": "' + "# pass\\n" * 3000])
def test_a_reply_that_was_cut_off_is_reported_and_the_run_goes_on(monkeypatch, text) -> None:
    answer = json.dumps({"action": "answer", "table": "표", "note": "끝"})
    sent = _server(monkeypatch, (text, "length"), (answer, "stop"))

    res = step_engine.run("q", {"표": pd.DataFrame({"가": [1]})}, step_engine.ollama_chat("m"))

    assert res.stopped == "answered"
    assert [s.action for s in res.steps] == ["invalid", "answer"]
    kept, told = sent[1]["messages"][-2:]
    assert len(kept["content"]) <= 500  # 되풀이한 글을 다음 요청에 다 싣지 않는다
    assert "cut off" in told["content"] and str(OLLAMA_NUM_PREDICT) in told["content"]


def test_a_complete_looking_reply_that_was_cut_off_is_not_run(monkeypatch) -> None:
    whole = json.dumps({"action": "answer", "table": "표", "note": "a"})
    _server(monkeypatch, (whole, "length"), (json.dumps({"action": "ask", "message": "b"}), "stop"))
    res = step_engine.run("q", {"표": pd.DataFrame({"가": [1]})}, step_engine.ollama_chat("m"))
    assert res.stopped == "asked"
