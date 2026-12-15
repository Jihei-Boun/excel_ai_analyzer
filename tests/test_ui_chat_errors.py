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


class _Stub:
    """streamlit 대역: 세션 상태와 화면 호출만 흉내 낸다."""

    def __init__(self) -> None:
        import contextlib
        import types

        self.session_state = types.SimpleNamespace(chat_messages=[])
        self.spinner = lambda _text: contextlib.nullcontext()
        self.rerun = lambda: None
        self.warning = lambda _text: None


def test_chat_sends_the_loaded_tables_unchanged(monkeypatch) -> None:
    """화면은 읽은 표를 그대로 넘긴다. 측정기·CLI와 같은 표를 모델이 본다 (다시 정리하지 않는다)."""
    import pandas as pd

    import ui.chat as chat

    one = pd.DataFrame({"이름": ["가", ""], "점수": [1, 2]})
    other = pd.DataFrame({"이름": ["나"], "점수": [3]})
    sent = []
    monkeypatch.setattr(chat, "st", _Stub())
    monkeypatch.setattr(chat, "analysis_source_label", lambda: "")
    monkeypatch.setattr(chat, "_run_prompt", lambda prompt, source: (sent.append(source), ("", None, {}))[1])

    monkeypatch.setattr(chat, "is_multi_analysis_mode", lambda: False)
    monkeypatch.setattr(chat, "get_analysis_df", lambda: one)
    chat.process_user_prompt("질문")
    assert sent[-1] is one

    monkeypatch.setattr(chat, "is_multi_analysis_mode", lambda: True)
    monkeypatch.setattr(chat, "get_active_named_frames", lambda: [("a", one), ("b", other)])
    chat.process_user_prompt("질문")
    assert [name for name, _ in sent[-1]] == ["a", "b"]
    assert sent[-1][0][1] is one and sent[-1][1][1] is other
