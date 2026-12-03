"""자연어 요청 분석 진입점.

한 표 질문(run_analysis)은 새 엔진(step_engine)이 답한다. 차트만 그려 달라는 질문은 그 전에
차트로 보낸다.
여러 표 질문(run_multi_analysis)은 아직 기존 방식(값 일치·목록·PandasAI)을 쓴다.
"""

from __future__ import annotations

import pandas as pd

from core.aggregates import (
    _build_list_seed_frame,
    build_multi_context_aggregate_table,
)
from core.analysis import step_engine
from core.display.chart_utils import generate_fallback_chart, generate_multi_file_chart
from core.pai.pandasai_config import chat_multi
from core.routing.prompt_intent import (
    expects_plot,
    is_complex_analysis,
    is_list_request,
    resolve_output_type,
    wants_table_and_chart,
)
from core.filter.value_filter import (
    _filter_multi_by_mentioned_value,
    is_metric_aggregate_request,
    try_condition_row_filter,
)

__all__ = [
    "run_analysis",
    "run_multi_analysis",
]

# 차트 키워드와 함께 있으면 chart-only display가 아닌 분석+시각화로 본다.
# ('보여줘' 등 단순 표시 동사는 제외 — 차트 명령에 흔함)
_ANALYSIS_WITH_CHART_MARKERS = (
    "분석",
    "비교",
    "합계",
    "평균",
    "비율",
    "상위",
    "하위",
    "높은",
    "낮은",
    "대비",
    "차이",
    "효율",
    "순위",
    "찾아",
    "골라",
)


def _is_chart_only_display(prompt: str) -> bool:
    """명확한 차트 명령만 True. 분석+시각화는 False → Planner 우선."""
    if not expects_plot(prompt):
        return False
    if wants_table_and_chart(prompt):
        return False
    return not any(m in prompt for m in _ANALYSIS_WITH_CHART_MARKERS)


def run_analysis(
    df: pd.DataFrame,
    prompt: str,
    *,
    base_url: str,
    model: str,
    profile_name: str | None = None,
) -> tuple[object, str, dict]:
    """한 표에 대한 분석 질문에 답한다. 결과 표, 답변 문장, meta를 돌려준다."""
    from core.profile_loader import resolve_profile_name, use_profile

    if not prompt.strip():
        raise ValueError("분석 요청을 입력해 주세요.")
    with use_profile(resolve_profile_name(profile_name=profile_name)):
        # Chart-only display (분석 방법을 우회하지 않음)
        if _is_chart_only_display(prompt):
            chart_path = generate_fallback_chart(df, prompt)
            if chart_path:
                return None, "차트 결과를 생성했습니다.", {"chart_path": chart_path}
        return step_engine.answer_for_app(df, prompt, step_engine.ollama_chat(model, base_url))


def run_multi_analysis(
    named_dfs: list[tuple[str, pd.DataFrame]],
    prompt: str,
    *,
    base_url: str,
    model: str,
    profile_name: str | None = None,
    skip_metric_aggregate: bool = False,
) -> tuple[object, str, dict]:
    """여러 DataFrame을 SmartDatalake로 동시에 분석한다."""
    from core.profile_loader import resolve_profile_name, use_profile

    name = resolve_profile_name(
        profile_name=profile_name,
    )
    with use_profile(name):
        return _run_multi_analysis_impl(
            named_dfs,
            prompt,
            base_url=base_url,
            model=model,
            profile_name=name,
            skip_metric_aggregate=skip_metric_aggregate,
        )


def _run_multi_analysis_impl(
    named_dfs: list[tuple[str, pd.DataFrame]],
    prompt: str,
    *,
    base_url: str,
    model: str,
    profile_name: str | None = None,
    skip_metric_aggregate: bool = False,
) -> tuple[object, str, dict]:
    """run_multi_analysis 본문 (활성 프로필 컨텍스트 안에서 실행).

    multi-file Planner는 Phase 6+ 범위. 기존 multi fallback은 유지한다.
    """
    if len(named_dfs) < 2:
        raise ValueError("동시 분석에는 파일 2개 이상이 필요합니다.")
    if not prompt.strip():
        raise ValueError("분석 요청을 입력해 주세요.")

    output_type = resolve_output_type(prompt)

    if output_type == "plot":
        chart_path = generate_multi_file_chart(named_dfs, prompt)
        if chart_path:
            return None, "차트 결과를 생성했습니다.", {"chart_path": chart_path}

    metric_aggregate = is_metric_aggregate_request(prompt, named_dfs=named_dfs)
    if output_type == "dataframe" and metric_aggregate and not skip_metric_aggregate:
        contextual = build_multi_context_aggregate_table(named_dfs, prompt)
        if contextual is not None:
            table, summary = contextual
            return table, summary, {}

    if output_type == "dataframe":
        cond_parts: list[pd.DataFrame] = []
        conditioned_any = False
        for name, frame in named_dfs:
            part = try_condition_row_filter(
                frame, prompt, profile_name=profile_name
            )
            if part is None:
                continue
            conditioned_any = True
            if part.empty:
                continue
            tagged = part.copy()
            tagged.insert(0, "출처파일", name)
            cond_parts.append(tagged)
        if conditioned_any:
            if cond_parts:
                merged = pd.concat(cond_parts, ignore_index=True)
                file_count = (
                    merged["출처파일"].nunique()
                    if "출처파일" in merged.columns
                    else len(cond_parts)
                )
                return (
                    merged,
                    f"조건 필터 결과: {len(merged):,}행 ({file_count}개 파일)",
                    {},
                )
            empty = named_dfs[0][1].iloc[0:0].copy()
            return empty, "조건 필터 결과: 0행", {}

    if output_type == "dataframe" and not is_complex_analysis(
        prompt, profile_name=profile_name
    ):
        direct = _filter_multi_by_mentioned_value(named_dfs, prompt)
        if direct is not None and not direct.empty:
            file_count = (
                direct["출처파일"].nunique()
                if "출처파일" in direct.columns
                else len(named_dfs)
            )
            return (
                direct,
                f"데이터 값 일치 결과: {len(direct):,}행 ({file_count}개 파일)",
                {"aggregation": {"operation": "value_match"}},
            )

    if output_type == "dataframe" and is_list_request(prompt):
        list_parts: list[pd.DataFrame] = []
        for name, frame in named_dfs:
            seed = _build_list_seed_frame(frame, prompt)
            if seed is None or seed.empty:
                continue
            part = seed.copy()
            part.insert(0, "출처파일", name)
            list_parts.append(part)
        if list_parts:
            merged = pd.concat(list_parts, ignore_index=True)
            file_count = merged["출처파일"].nunique() if "출처파일" in merged.columns else 0
            return merged, f"리스트 결과: {len(merged):,}행 ({file_count}개 파일)", {}

    from core.profile_loader import dataframe_request_hint_for

    file_names = ", ".join(name for name, _ in named_dfs)
    df_hint = dataframe_request_hint_for(profile_name=profile_name) or (
        "'list', 'table', 'show' requests must return a DataFrame."
    )
    query = (
        "여러 엑셀 파일의 DataFrame이 동시에 제공됩니다. "
        "각 dfs[i]는 서로 다른 파일이며, 파일명과 테이블명을 참고하세요.\n"
        "비교, 병합(merge/join), 교차 집계, 공통 컬럼 탐색 등 요청을 판단해 pandas로 수행하세요.\n"
        "특정 컬럼이나 데이터 형식을 가정하지 마세요.\n"
        "반복된 상위 분류 값은 원본의 빈 상세 행을 분석용으로 채운 값이므로 "
        "같은 분류의 모든 행을 필터링할 때 사용하세요.\n"
        f"{df_hint}\n"
        "차트·그래프·시각화 요청은 plot type으로 차트를 저장하고 경로를 반환하세요.\n"
        "단일 계산만 숫자나 문자열로 반환하세요.\n"
        f"분석 대상 파일: {file_names}\n"
        f"사용자 요청: {prompt}"
    )
    try:
        result, summary, meta = chat_multi(
            named_dfs,
            query,
            base_url=base_url,
            model=model,
            output_type=output_type,
        )
    except RuntimeError:
        if output_type == "plot" and named_dfs:
            chart_path = generate_multi_file_chart(named_dfs, prompt)
            if chart_path:
                return None, "차트 결과를 생성했습니다.", {"chart_path": chart_path}
        if output_type == "dataframe" and not metric_aggregate:
            fallback = _filter_multi_by_mentioned_value(named_dfs, prompt)
            if fallback is not None and not fallback.empty:
                file_count = (
                    fallback["출처파일"].nunique()
                    if "출처파일" in fallback.columns
                    else len(named_dfs)
                )
                return (
                    fallback,
                    f"데이터 값 일치 결과: {len(fallback):,}행 ({file_count}개 파일)",
                    {},
                )
        if output_type == "dataframe" and metric_aggregate:
            contextual = build_multi_context_aggregate_table(named_dfs, prompt)
            if contextual is not None:
                table, summary = contextual
                return table, summary, {}
        raise

    if (
        output_type == "dataframe"
        and isinstance(result, pd.DataFrame)
        and result.empty
    ):
        if metric_aggregate:
            contextual = build_multi_context_aggregate_table(named_dfs, prompt)
            if contextual is not None:
                table, summary = contextual
                return table, summary, {}
        fallback = _filter_multi_by_mentioned_value(named_dfs, prompt)
        if fallback is not None and not fallback.empty:
            file_count = (
                fallback["출처파일"].nunique()
                if "출처파일" in fallback.columns
                else len(named_dfs)
            )
            return (
                fallback,
                f"데이터 값 일치 결과: {len(fallback):,}행 ({file_count}개 파일)",
                {},
            )

    if output_type == "plot" and not meta.get("chart_path") and named_dfs:
        if isinstance(result, pd.DataFrame) and not result.empty:
            chart_path = generate_fallback_chart(result, prompt)
        else:
            chart_path = None
        if not chart_path:
            chart_path = generate_multi_file_chart(named_dfs, prompt)
        if chart_path:
            meta = {**meta, "chart_path": chart_path}
            summary = "차트 결과를 생성했습니다."

    return result, summary, meta
