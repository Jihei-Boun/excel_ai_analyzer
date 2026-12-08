"""업로드 파일/시트 품질 진단 — 의도별 응답 렌더링."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import pandas as pd

from core.io.normalize import suggest_key_columns


# 단독 토큰처럼 쓰일 때만 quality로 본다 (부분문자열 금지).


@dataclass
class QualityReport:
    """단일 DataFrame 품질 진단 결과."""

    row_count: int = 0
    col_count: int = 0
    empty_col_count: int = 0
    empty_col_ratio: float = 0.0
    empty_columns: list[str] = field(default_factory=list)
    missing_cells: int = 0
    missing_ratio: float = 0.0
    duplicate_row_count: int = 0
    mixed_type_columns: list[str] = field(default_factory=list)
    high_missing_columns: list[str] = field(default_factory=list)
    missing_columns: list[dict] = field(default_factory=list)
    suspected_key_columns: list[str] = field(default_factory=list)
    key_duplicate_info: list[dict] = field(default_factory=list)
    severity: str = "ok"  # ok | warn | error
    warnings: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def diagnose_dataframe(
    df: pd.DataFrame,
    *,
    label: str = "데이터",
    missing_col_threshold: float = 0.4,
    missing_overall_threshold: float = 0.25,
) -> QualityReport:
    """DataFrame 품질을 점검하고 경고/제안을 생성한다."""
    report = QualityReport()
    if df is None:
        report.severity = "error"
        report.warnings.append(f"`{label}`를 읽을 수 없습니다.")
        report.suggestions.append("파일이 손상되었거나 시트가 비어 있는지 확인하세요.")
        return report

    report.row_count = int(len(df))
    report.col_count = int(len(df.columns))

    if report.row_count == 0 or report.col_count == 0:
        report.severity = "error"
        report.warnings.append(f"`{label}`에 분석할 행/열이 없습니다.")
        report.suggestions.append(
            "헤더 위치·시트 선택·병합 셀 구조를 확인한 뒤 다시 업로드하세요."
        )
        return report

    empty_cols = [str(c) for c in df.columns if df[c].isna().all()]
    report.empty_columns = empty_cols
    report.empty_col_count = len(empty_cols)
    report.empty_col_ratio = len(empty_cols) / max(report.col_count, 1)

    missing = int(df.isna().sum().sum())
    report.missing_cells = missing
    report.missing_ratio = missing / max(df.size, 1)

    try:
        report.duplicate_row_count = int(df.duplicated().sum())
    except TypeError:
        report.duplicate_row_count = 0

    report.mixed_type_columns = _find_mixed_type_columns(df)
    report.missing_columns = [
        {
            "column": str(col),
            "missing_count": int(df[col].isna().sum()),
            "missing_ratio": float(df[col].isna().mean()),
        }
        for col in df.columns
        if bool(df[col].isna().any())
    ]
    report.high_missing_columns = [
        item["column"]
        for item in report.missing_columns
        if float(item["missing_ratio"]) >= missing_col_threshold
    ]
    report.suspected_key_columns = suggest_key_columns(df)
    report.key_duplicate_info = _key_duplicate_info(df, report.suspected_key_columns)

    _fill_warnings_and_suggestions(
        report,
        label=label,
        empty_cols=empty_cols,
        missing_overall_threshold=missing_overall_threshold,
    )
    return report


# 사용자 요청 예시의 별칭


def format_quality_summary(report: QualityReport, *, label: str = "데이터") -> str:
    """짧은 한 줄 요약 (미리보기 캡션용)."""
    return (
        f"`{label}` 품질: {report.severity.upper()} · "
        f"{report.row_count}행×{report.col_count}열 · "
        f"결측 {report.missing_ratio:.1%} · "
        f"중복행 {report.duplicate_row_count}"
    )


# 하위 호환


def friendly_load_error(exc: Exception, *, path: str | None = None) -> str:
    """파싱 실패 시 사용자 친화 메시지."""
    detail = str(exc).strip() or exc.__class__.__name__
    target = f" (`{path}`)" if path else ""
    return (
        f"엑셀을 읽는 중 문제가 발생했습니다{target}.\n"
        f"- 원인 요약: {detail}\n"
        "- 확인 포인트: 시트 보호/암호, 손상된 파일, 비정상 헤더/병합 셀\n"
        "- 조치: 다른 시트를 선택하거나, 헤더 행을 정리한 뒤 다시 업로드하세요."
    )


def _find_mixed_type_columns(df: pd.DataFrame) -> list[str]:
    mixed: list[str] = []
    for col in df.columns:
        series = df[col]
        if pd.api.types.is_numeric_dtype(series) or pd.api.types.is_bool_dtype(series):
            continue
        if pd.api.types.is_datetime64_any_dtype(series):
            continue
        sample = series.dropna()
        if sample.empty:
            continue
        texts = sample.map(lambda v: str(v).strip())
        numeric_like = texts.str.replace(",", "", regex=False).str.fullmatch(
            r"-?\d+(\.\d+)?"
        )
        ratio = float(numeric_like.fillna(False).mean()) if len(texts) else 0.0
        if 0.15 < ratio < 0.85:
            mixed.append(str(col))
    return mixed


def _key_duplicate_info(df: pd.DataFrame, key_cols: list[str]) -> list[dict]:
    info: list[dict] = []
    for col in key_cols[:3]:
        if col not in df.columns:
            continue
        series = df[col]
        non_null = int(series.notna().sum())
        if non_null == 0:
            continue
        dup = int(series.duplicated(keep=False).sum())
        info.append(
            {
                "column": col,
                "non_null": non_null,
                "duplicate_values": dup,
                "duplicate_ratio": dup / max(non_null, 1),
            }
        )
    return info


def _fill_warnings_and_suggestions(
    report: QualityReport,
    *,
    label: str,
    empty_cols: list[str],
    missing_overall_threshold: float,
) -> None:
    severity_rank = 0  # 0 ok, 1 warn, 2 error

    if report.empty_col_count:
        severity_rank = max(severity_rank, 1)
        sample = ", ".join(empty_cols[:5])
        more = f" 외 {len(empty_cols) - 5}개" if len(empty_cols) > 5 else ""
        report.warnings.append(f"비어 있는 열 {report.empty_col_count}개: {sample}{more}")
        report.suggestions.append("완전히 비어 있는 열은 제거하거나 헤더명을 확인하세요.")

    if report.missing_ratio >= missing_overall_threshold:
        severity_rank = max(severity_rank, 1)
        report.warnings.append(
            f"전체 결측 비율이 높습니다 ({report.missing_ratio:.1%})."
        )
        report.suggestions.append(
            "결측이 많은 열을 제외하거나, 분석 전에 값을 채운 뒤 다시 시도하세요."
        )

    if report.high_missing_columns:
        severity_rank = max(severity_rank, 1)
        sample = ", ".join(report.high_missing_columns[:5])
        report.warnings.append(f"결측이 많은 열: {sample}")
        report.suggestions.append(
            f"`{report.high_missing_columns[0]}` 열의 결측 원인을 확인하세요."
        )
    elif report.missing_columns:
        # 비율이 낮아도 전체 요약의 개선 제안에 구체적인 결측 열을 안내한다.
        sample = ", ".join(
            f"`{item['column']}`({item['missing_count']}개)"
            for item in report.missing_columns[:8]
        )
        report.suggestions.append(
            f"결측이 있는 열: {sample}. 분석 전에 값을 채우거나 해당 행을 제외하세요."
        )

    if report.mixed_type_columns:
        severity_rank = max(severity_rank, 1)
        sample = ", ".join(report.mixed_type_columns[:5])
        report.warnings.append(f"문자/숫자가 섞인 열: {sample}")
        report.suggestions.append(
            "혼합 타입 열은 숫자만 남기거나 문자로 통일하면 집계·병합이 안정됩니다."
        )

    if report.duplicate_row_count:
        severity_rank = max(severity_rank, 1)
        report.warnings.append(f"완전 중복 행 {report.duplicate_row_count}개")
        report.suggestions.append("중복 행을 제거하면 합계/평균 왜곡을 줄일 수 있습니다.")

    for item in report.key_duplicate_info:
        if item["duplicate_ratio"] >= 0.3 and item["non_null"] >= 5:
            severity_rank = max(severity_rank, 1)
            report.warnings.append(
                f"키 후보 `{item['column']}`에 중복 값이 많습니다 "
                f"({item['duplicate_ratio']:.0%})."
            )
            report.suggestions.append(
                f"병합 시 `{item['column']}` 단독 키 대신 복합 키를 고려하세요."
            )

    if not report.suspected_key_columns and report.row_count >= 5:
        severity_rank = max(severity_rank, 1)
        report.warnings.append("유니크한 조인 키 후보를 찾기 어렵습니다.")
        report.suggestions.append(
            "파일 간 비교·병합을 위해 ID/코드 성격의 열을 추가하는 것이 좋습니다."
        )

    if severity_rank >= 2:
        report.severity = "error"
    elif severity_rank == 1:
        report.severity = "warn"
    else:
        report.severity = "ok"
        if report.suggestions:
            report.suggestions.append(
                "위 항목만 정리하면 바로 분석하거나 다른 파일과 병합할 수 있습니다."
            )
        else:
            report.suggestions.append(
                f"`{label}` 품질이 양호합니다. 바로 분석하거나 다른 파일과 병합할 수 있습니다."
            )
