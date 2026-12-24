"""분석은 모델의 생각을 끄고, 편집은 모델 기본값으로 부른다."""

from __future__ import annotations

import json

import pandas as pd
import pytest
import requests

from core.answer import ask


@pytest.mark.parametrize(("book", "sent_think"), [(None, False), (b"workbook", None)])
def test_only_analysis_turns_thinking_off(monkeypatch, book, sent_think) -> None:
    sent: list[dict] = []

    class Reply:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {"message": {"content": json.dumps({"action": "ask", "message": "?"})}, "done_reason": "stop"}

    monkeypatch.setattr(requests, "post", lambda _url, json, timeout: sent.append(json) or Reply())
    ask(pd.DataFrame({"가": [1]}), "q", model="m", base_url="http://127.0.0.1:9", book=book)
    assert sent[0].get("think") is sent_think
