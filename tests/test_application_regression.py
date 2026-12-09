"""Regression guards: headless layer must not change production routing."""

from __future__ import annotations

from pathlib import Path



ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "core" / "application"


def _read(*parts: str) -> str:
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def test_application_layer_does_not_import_ui_or_candidate_pipeline() -> None:
    for path in APP_DIR.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "import streamlit" not in text
        assert "from streamlit" not in text
        assert "from ui.chat" not in text
        assert "from ui.chat_panel" not in text
        assert "run_integration_pipeline(" not in text
        assert "process_user_prompt(" not in text
        assert "st.session_state" not in text


def test_headless_and_transform_use_the_shared_entry() -> None:
    """CLI의 analyze와 transform은 앱 화면과 같은 입구(core.answer.ask)로 답한다."""
    for name in ("headless.py", "transform.py"):
        text = _read("core", "application", name)
        assert "from core.answer import" in text
        assert "load_tabular" in text
        assert "route_single_prompt" not in text
        assert "route_multi_prompt" not in text
        assert "try_integrate_pipeline" not in text
    assert "from core.io.export_utils" in _read("core", "application", "artifacts.py")
