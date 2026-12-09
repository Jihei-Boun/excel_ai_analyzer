"""앱 화면과 CLI가 함께 쓰는 입구.

질문은 모두 새 엔진(step_engine)이 답한다. 질문 종류를 미리 나누거나 단어로 경로를 고르지 않는다.
표 하나(DataFrame)든 여러 파일·시트([(이름, DataFrame)])든 같은 입구로 받는다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

from core.analysis import step_engine


@dataclass
class Answer:
    text: str
    table: pd.DataFrame | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def ask(
    source: pd.DataFrame | list[tuple[str, pd.DataFrame]],
    question: str,
    *,
    model: str,
    base_url: str,
    chat: Callable[[list[dict[str, str]]], str] | None = None,
) -> Answer:
    """표 하나 또는 여러 개에 대한 질문에 답한다. chat을 주면 그 함수로 모델을 부른다 (테스트용)."""
    if not question.strip():
        raise ValueError("질문을 입력해 주세요.")
    table, text, meta = step_engine.answer_for_app(
        source, question, chat or step_engine.ollama_chat(model, base_url)
    )
    return Answer(text=text, table=table, meta=meta)
