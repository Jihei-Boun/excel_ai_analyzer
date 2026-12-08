"""채팅 화면이 모델 연결 문제를 사용자 말로 알리는지."""

from __future__ import annotations

import requests

from ui.chat import _error_text


def test_connection_problems_are_explained() -> None:
    assert "연결하지 못했습니다" in _error_text(requests.exceptions.ConnectionError("refused"))
    assert "제때 답하지 않았습니다" in _error_text(requests.exceptions.ReadTimeout("slow"))
    assert "모델 이름" in _error_text(requests.exceptions.HTTPError("404 model not found"))


def test_other_errors_keep_their_message() -> None:
    assert _error_text(ValueError("질문을 입력해 주세요.")) == "질문을 입력해 주세요."
