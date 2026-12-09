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
DEFAULT_OLLAMA_MODEL = "qwen2.5-coder:32b"
OLLAMA_TIMEOUT_SEC = 5

# ---------------------------------------------------------------------------
# 채팅 화면 한도
# ---------------------------------------------------------------------------
CHAT_EXAMPLE_LIMIT = 4
CHAT_PREVIEW_ROWS = 10
