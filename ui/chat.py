"""채팅 요청 처리 로직."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from core.answer import ask
from core.io.excel_loader import sanitize_dataframe
from core.pai.pandasai_config import _friendly_error
from core.routing.route_helpers import is_unverified_fallback, unverified_fallback_notice
from core.routing.prompt_router import (
    SingleRouteOutcome,
    route_multi_prompt,
)
from core.profile_loader import use_profile
from ui.file_state import (
    analysis_source_label,
    find_file,
    frame_label_parts,
    get_active_named_frames,
    get_analysis_df,
    get_analysis_unit_label,
    is_multi_analysis_mode,
    is_multi_sheet_analysis,
)
from ui.session_store import clear_filter_selection_context


def _active_profile_name() -> str:
    name = str(st.session_state.get("analysis_profile") or "").strip().lower()
    if name:
        return name
    return "budget" if st.session_state.get("budget_table_mode") else "generic"


def process_user_prompt(prompt: str, *, user_already_added: bool = False) -> None:
    # 답 아래에 어느 파일에 대한 답인지 남긴다. 파일을 바꿔도 지난 답이 헷갈리지 않게.
    source_label = analysis_source_label()
    if is_multi_analysis_mode():
        named_frames = get_active_named_frames()
        if len(named_frames) < 2:
            unit = get_analysis_unit_label()
            st.warning(f"동시 분석 모드에서는 {unit} 2개 이상을 선택하세요.")
            return
        if not user_already_added:
            st.session_state.chat_messages.append({"role": "user", "content": prompt})

        unit = get_analysis_unit_label()
        with st.spinner(f"{len(named_frames)}개 {unit} 동시 분석 중..."):
            try:
                with use_profile(_active_profile_name()):
                    reply, extra_df, extra_meta = _run_multi_prompt(prompt, named_frames)
            except Exception as exc:
                reply = f"오류가 발생했습니다: {_friendly_error(exc)}"
                extra_df = None
                extra_meta = {}
                st.session_state.operation_result = None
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

        if not user_already_added:
            st.session_state.chat_messages.append({"role": "user", "content": prompt})

        with st.spinner("분석 중..."):
            try:
                reply, extra_df, extra_meta = _run_prompt(prompt, df)
            except Exception as exc:
                reply = f"오류가 발생했습니다: {_friendly_error(exc)}"
                extra_df = None
                extra_meta = {}
                st.session_state.operation_result = None
    message: dict = {"role": "assistant", "content": reply, "source_label": source_label}
    message.update(extra_meta)
    if extra_df is not None:
        message["dataframe"] = extra_df
    st.session_state.chat_messages.append(message)
    st.rerun()


def _apply_route_outcome(outcome: SingleRouteOutcome) -> tuple[str, pd.DataFrame | None, dict]:
    if outcome.clear_operation:
        st.session_state.operation_result = None
        st.session_state.active_operation = None

    if outcome.reset_filter:
        clear_filter_selection_context()
        if outcome.filter_auto_reset:
            st.session_state.filter_auto_reset = True

    if outcome.set_filter_df is not None:
        st.session_state.analysis_filter_df = outcome.set_filter_df
        st.session_state.selected_df = outcome.set_filter_df

    if outcome.update_context_label:
        st.session_state.analysis_context_label = outcome.update_context_label

    if outcome.update_filter_summary:
        st.session_state.last_filter_summary = outcome.update_filter_summary

    if outcome.remember_aggregate and outcome.dataframe is not None:
        _remember_aggregate_result(
            outcome.dataframe,
            outcome.aggregate_prompt or "",
        )

    meta = dict(outcome.meta)
    if is_unverified_fallback(meta.get("fallback_reason"), outcome.operation_name):
        meta["unverified_notice"] = unverified_fallback_notice(meta.get("fallback_reason"))
    if outcome.filter_auto_reset or st.session_state.get("filter_auto_reset"):
        meta = _attach_auto_reset_note(meta)

    if outcome.set_operation_result is not None:
        st.session_state.operation_result = outcome.set_operation_result
        st.session_state.active_operation = outcome.operation_name

    if outcome.dataframe is not None:
        reply, stored = _store_dataframe_result(
            outcome.dataframe,
            outcome.reply,
            keep_as_filter=outcome.keep_as_filter,
            replace_selection=outcome.replace_selection,
        )
        if meta.get("filter_summary"):
            st.session_state.last_filter_summary = meta["filter_summary"]
        return reply, stored, meta

    return outcome.reply, None, meta


def _run_prompt(
    prompt: str,
    df: pd.DataFrame,
) -> tuple[str, pd.DataFrame | None, dict]:
    """한 표 질문: 새 엔진이 답한다. 답 표는 다음 질문의 분석 범위가 되지 않는다."""
    answer = ask(
        df,
        prompt,
        base_url=st.session_state.ollama_base_url,
        model=st.session_state.ollama_model,
    )
    if answer.table is None:
        st.session_state.operation_result = None
        return answer.text, None, answer.meta
    reply, stored = _store_dataframe_result(answer.table, answer.text, replace_selection=False)
    return reply, stored, answer.meta


def _store_dataframe_result(
    result: pd.DataFrame,
    summary: str,
    *,
    keep_as_filter: bool = False,
    replace_selection: bool = True,
) -> tuple[str, pd.DataFrame]:
    result = result.reset_index(drop=True)
    if keep_as_filter:
        st.session_state.analysis_filter_df = result
        st.session_state.selected_df = result
    elif replace_selection:
        st.session_state.selected_df = result
    else:
        filter_df = st.session_state.get("analysis_filter_df")
        if filter_df is not None and len(filter_df) > 0:
            st.session_state.selected_df = filter_df
    st.session_state.operation_result = None
    st.session_state.work_target = "분석 결과" if not result.empty else "원본 df"
    st.session_state.active_operation = None
    return summary, result


def _run_multi_prompt(
    prompt: str,
    named_frames: list[tuple[str, pd.DataFrame]],
) -> tuple[str, pd.DataFrame | None, dict]:
    prepared = [(name, sanitize_dataframe(frame)) for name, frame in named_frames]
    unit_label = get_analysis_unit_label()

    outcome = route_multi_prompt(
        prompt,
        named_frames=prepared,
        base_url=st.session_state.ollama_base_url,
        model=st.session_state.ollama_model,
        profile_name=_active_profile_name(),
        context_label=st.session_state.get("analysis_context_label"),
        filter_df=st.session_state.get("analysis_filter_df"),
        sheet_info=_multi_unit_sheet_info(prepared),
        unit_label=unit_label,
    )
    return _apply_route_outcome(outcome)


def _multi_unit_sheet_info(
    named_frames: list[tuple[str, pd.DataFrame]],
) -> dict[str, dict]:
    """동시 분석 단위명 → 시트/경로 메타 매핑."""
    info: dict[str, dict] = {}
    files = st.session_state.get("uploaded_files") or []
    by_name = {meta.get("name"): meta for meta in files if meta.get("name")}

    if is_multi_sheet_analysis():
        active_id = st.session_state.get("active_file_id")
        meta = find_file(active_id) if active_id else None
        path = (meta or {}).get("path")
        for name, _frame in named_frames:
            info[name] = {
                "current_sheet": name,
                "sheet_names": [name],
                "path": path,
            }
        return info

    for name, _frame in named_frames:
        file_name, sheet = frame_label_parts(name)
        if file_name and sheet:
            meta = by_name.get(file_name) or {}
            info[name] = {
                "current_sheet": sheet,
                "sheet_names": meta.get("sheet_names"),
                "path": meta.get("path"),
            }
            continue
        meta = by_name.get(name) or {}
        info[name] = {
            "current_sheet": meta.get("current_sheet"),
            "sheet_names": meta.get("sheet_names"),
            "path": meta.get("path"),
        }
    return info


def _remember_aggregate_result(table: pd.DataFrame, prompt: str) -> None:
    """후속 '차트로 보여줘' 요청에 쓸 직전 집계 표를 저장한다."""
    if table is None or table.empty:
        return
    st.session_state.last_aggregate_df = table.reset_index(drop=True)
    st.session_state.last_analysis_prompt = prompt


def _attach_auto_reset_note(meta: dict) -> dict:
    """필터가 원본으로 자동 전환된 경우 안내 문구를 붙인다."""
    if st.session_state.pop("filter_auto_reset", False):
        reason = st.session_state.pop("filter_reset_reason", None)
        if reason == "full_dataset":
            meta["filter_note"] = (
                "요청에 따라 이전 필터를 해제하고 전체 데이터에서 분석했습니다."
            )
        else:
            meta["filter_note"] = (
                "이전 필터에 해당 값이 없어 전체 데이터에서 다시 찾았습니다."
            )
    return meta
