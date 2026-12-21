"""Ollama chat API — 구조화 JSON 응답용."""

from __future__ import annotations

import json
import re
from typing import Any

import requests

from core import deadline


def chat_json(
    prompt: str,
    *,
    system: str,
    base_url: str,
    model: str,
    timeout: int = 300,
    num_ctx: int | None = None,
    think: bool | None = None,
) -> dict[str, Any]:
    """Ollama chat API로 JSON 객체 응답을 받는다.

    num_ctx·think가 None이면 보내지 않아 모델 기본값을 쓴다.
    """
    content = _chat_raw(
        prompt,
        system=system,
        base_url=base_url,
        model=model,
        timeout=timeout,
        format_json=True,
        num_ctx=num_ctx,
        think=think,
    )
    return _extract_json_object(content)


def chat_text(
    prompt: str,
    *,
    system: str,
    base_url: str,
    model: str,
    timeout: int = 300,
) -> str:
    """Ollama chat API로 일반 텍스트 응답을 받는다."""
    return _chat_raw(
        prompt,
        system=system,
        base_url=base_url,
        model=model,
        timeout=timeout,
        format_json=False,
    ).strip()


def _chat_raw(
    prompt: str,
    *,
    system: str,
    base_url: str,
    model: str,
    timeout: int,
    format_json: bool,
    num_ctx: int | None = None,
    think: bool | None = None,
) -> str:
    url = f"{base_url.rstrip('/')}/api/chat"
    payload: dict[str, Any] = {
        "model": model,
        "stream": False,
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ],
    }
    if format_json:
        payload["format"] = "json"
    if num_ctx is not None:
        payload["options"]["num_ctx"] = num_ctx
    if think is not None:
        payload["think"] = think

    response = requests.post(url, json=payload, timeout=deadline.cap(timeout))
    response.raise_for_status()
    return str(response.json()["message"]["content"] or "")


def _extract_json_object(text: str) -> dict[str, Any]:
    text = text.strip()

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        raise ValueError(f"LLM 응답에서 JSON을 찾지 못했습니다: {text[:200]!r}")

    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("LLM JSON 응답이 객체가 아닙니다.")

    return data
