"""요청 하나의 마감 시각.

CLI가 요청을 받을 때 정한다. 모델 호출과 코드 실행은 기다릴 시간을 남은 시간으로 줄이고,
단계 엔진은 단계를 시작하기 전에 마감이 지났는지 본다.
마감을 정하지 않으면(앱 화면) 아무것도 바뀌지 않는다.
"""

from __future__ import annotations

import contextvars
import time
from contextlib import contextmanager
from typing import Iterator

_DEADLINE: contextvars.ContextVar[float | None] = contextvars.ContextVar("deadline", default=None)


class DeadlineExceeded(TimeoutError):
    """요청의 마감 시각이 지났다."""


@contextmanager
def until(seconds: float) -> Iterator[None]:
    """지금부터 seconds초 뒤를 마감으로 정한다. 블록을 나가면 원래대로 돌아간다."""
    token = _DEADLINE.set(time.monotonic() + max(0.0, seconds))
    try:
        yield
    finally:
        _DEADLINE.reset(token)


def expired() -> bool:
    end = _DEADLINE.get()
    return end is not None and time.monotonic() >= end


def cap(timeout: float) -> float:
    """timeout을 남은 시간 이하로 줄인다. 마감이 이미 지났으면 DeadlineExceeded."""
    end = _DEADLINE.get()
    if end is None:
        return timeout
    left = end - time.monotonic()
    if left <= 0:
        raise DeadlineExceeded("the request's time limit was reached")
    return min(timeout, left)
