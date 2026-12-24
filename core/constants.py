"""프로젝트 전역 상수 — 경로, 기본 설정."""

from __future__ import annotations

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# 경로
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
UPLOAD_DIR = PROJECT_ROOT / "data" / "uploads"
EXPORTS_DIR = PROJECT_ROOT / "exports"
CHARTS_DIR = EXPORTS_DIR / "charts"
MERGES_DIR = EXPORTS_DIR / "merges"


def active_merges_dir() -> Path:
    """환경 변수가 있으면 그 경로, 없으면 기존 exports/merges."""
    override = os.environ.get("EXCEL_ANALYZER_MERGES_DIR", "").strip()
    if override:
        return Path(override)
    return MERGES_DIR


def active_charts_dir() -> Path:
    """환경 변수가 있으면 그 경로, 없으면 기존 exports/charts."""
    override = os.environ.get("EXCEL_ANALYZER_CHARTS_DIR", "").strip()
    if override:
        return Path(override)
    return CHARTS_DIR

# ---------------------------------------------------------------------------
# Ollama 기본값
# ---------------------------------------------------------------------------
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
# 질문에 답하는 모델. 표 구조도 기본으로 같은 모델이 읽는다 (core/io/table_structure.py).
DEFAULT_OLLAMA_MODEL = "gemma4:31b"
# 한 모델이 두 일을 하므로 문맥 크기를 맞춘다. 다르면 Ollama가 요청마다 모델을 다시 올린다.
OLLAMA_NUM_CTX = 32768
# 답 한 번(모델의 생각 포함)의 길이 한도(토큰). 없으면 같은 줄을 끝없이 되풀이할 때 멈추지 않는다.
# 더 줄이지 않는다: 12-24 측정에서 정답으로 끝난 문항에도 164초(1초에 약 27토큰) 걸린 답이 있었다.
OLLAMA_NUM_PREDICT = 4096
OLLAMA_TIMEOUT_SEC = 5

# ---------------------------------------------------------------------------
# 채팅 화면 한도
# ---------------------------------------------------------------------------
CHAT_EXAMPLE_LIMIT = 4
CHAT_PREVIEW_ROWS = 10
