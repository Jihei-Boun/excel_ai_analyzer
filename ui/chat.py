"""채팅 요청 처리 로직. 한 표든 여러 표(파일·시트)든 같은 입구(core.answer.ask)로 새 엔진이 답한다."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from core.answer import ask
from core.io.excel_loader import sanitize_dataframe
from ui.file_state import (
    analysis_source_label,
    get_active_named_frames,
    get_analysis_df,
    get_analysis_unit_label,
    is_multi_analysis_mode,
)


def process_user_prompt(prompt: str, *, user_already_added: bool = False) -> None:
    # 답 아래에 어느 파일에 대한 답인지 남긴다. 파일을 바꿔도 지난 답이 헷갈리지 않게.
    source_label = analysis_source_label()
    if is_multi_analysis_mode():
        named_frames = get_active_named_frames()
        if len(named_frames) < 2:
            unit = get_analysis_unit_label()
            st.warning(f"동시 분석 모드에서는 {unit} 2개 이상을 선택하세요.")
            return
        source: pd.DataFrame | list[tuple[str, pd.DataFrame]] = [
            (name, sanitize_dataframe(frame)) for name, frame in named_frames
        ]
        spinner = f"{len(named_frames)}개 {get_analysis_unit_label()} 동시 분석 중..."
    else:
        df: pd.DataFrame | None = get_analysis_df()
        if df is None:
            st.warning("먼저 파일을 업로드하세요.")
            return

        df = sanitize_dataframe(df)
        active_id = st.session_state.get("active_file_id")
        if active_id:
            st.session_state.setdefault("file_frames", {})[active_id] = df
        st.session_state.df = df
        selected = st.session_state.get("selected_df")
        if selected is not None:
            st.session_state.selected_df = sanitize_dataframe(selected)
        filter_df = st.session_state.get("analysis_filter_df")
        if filter_df is not None:
            st.session_state.analysis_filter_df = sanitize_dataframe(filter_df)
        source = df
        spinner = "분석 중..."

    if not user_already_added:
        st.session_state.chat_messages.append({"role": "user", "content": prompt})

    with st.spinner(spinner):
        try:
            reply, extra_df, extra_meta = _run_prompt(prompt, source)
        except Exception as exc:
            reply = f"오류가 발생했습니다: {_error_text(exc)}"
            extra_df = None
            extra_meta = {}
            st.session_state.operation_result = None
    message: dict = {"role": "assistant", "content": reply, "source_label": source_label}
    message.update(extra_meta)
    if extra_df is not None:
        message["dataframe"] = extra_df
    st.session_state.chat_messages.append(message)
    st.rerun()


def _run_prompt(
    prompt: str,
    source: pd.DataFrame | list[tuple[str, pd.DataFrame]],
) -> tuple[str, pd.DataFrame | None, dict]:
    """새 엔진이 답한다. 답 표는 다음 질문의 분석 범위가 되지 않는다."""
    answer = ask(
        source,
        prompt,
        base_url=st.session_state.ollama_base_url,
        model=st.session_state.ollama_model,
    )
    if answer.table is None:
        st.session_state.operation_result = None
        return answer.text, None, answer.meta
    reply, stored = _store_dataframe_result(answer.table, answer.text)
    return reply, stored, answer.meta


def _store_dataframe_result(result: pd.DataFrame, summary: str) -> tuple[str, pd.DataFrame]:
    result = result.reset_index(drop=True)
    filter_df = st.session_state.get("analysis_filter_df")
    if filter_df is not None and len(filter_df) > 0:
        st.session_state.selected_df = filter_df
    st.session_state.operation_result = None
    st.session_state.work_target = "분석 결과" if not result.empty else "원본 df"
    st.session_state.active_operation = None
    return summary, result


def _error_text(exc: BaseException) -> str:
    """새 엔진이 끝까지 가지 못한 이유를 사용자 말로. 코드 오류는 엔진 안에서 모델에게 돌려주므로 여기 오는 것은 모델 연결 문제다."""
    import requests

    if isinstance(exc, requests.exceptions.Timeout):
        return "모델 서버(Ollama)가 제때 답하지 않았습니다. 잠시 뒤 다시 시도해 주세요."
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "모델 서버(Ollama)에 연결하지 못했습니다. 서버 주소와 실행 여부를 확인해 주세요."
    if isinstance(exc, requests.exceptions.HTTPError):
        return f"모델 서버가 오류를 돌려줬습니다 ({exc}). 모델 이름을 확인해 주세요."
    return str(exc) or exc.__class__.__name__
