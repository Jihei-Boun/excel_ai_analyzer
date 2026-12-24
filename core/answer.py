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
    book: bytes | None = None  # 모델이 고친 통합문서 사본 (book을 줬고 edit가 받아들여졌을 때만)


def ask(
    source: pd.DataFrame | list[tuple[str, pd.DataFrame]],
    question: str,
    *,
    model: str,
    base_url: str,
    chat: Callable[[list[dict[str, str]]], str] | None = None,
    book: bytes | None = None,
) -> Answer:
    """표 하나 또는 여러 개에 대한 질문에 답한다. chat을 주면 그 함수로 모델을 부른다 (테스트용).

    book(원본 통합문서 바이트)을 주면 모델이 그 사본을 고칠 수 있다 (transform)."""
    if not question.strip():
        raise ValueError("질문을 입력해 주세요.")
    if chat is None:
        # 분석은 생각을 꺼도 정답 수가 같고 3배 빨랐다 (12-24, 380문항). 편집은 틀린 답이 늘어(26문항 중 9 → 15) 모델 기본값에 맡긴다.
        chat = step_engine.ollama_chat(model, base_url, think=False if book is None else None)
    table, text, meta = step_engine.answer_for_app(source, question, chat, book=book)
    edited = meta.pop("edited_book", None)
    return Answer(text=text, table=table, meta=meta, book=edited)
