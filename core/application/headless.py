"""Streamlit-free production facade for Excel analysis.

Call flow (v1, one-shot):
  parse/validate request
  → load_tabular
  → core.answer.ask (the step engine; the same entry the app uses)
  → put the answer into the JSON contract

Does not call ui.chat.process_user_prompt, fake session_state, or the
Candidate integration pipeline (run_integration_pipeline).
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from core.application.artifacts import (
    dataframe_preview,
    json_safe,
    materialize_existing_file,
    request_output_dir,
    write_dataframe_xlsx,
    write_manifest,
)
from core.application.contracts import (
    CONTRACT_VERSION,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_TIMEOUT_SECONDS,
    PREVIEW_ROW_LIMIT,
    SAFE_OUTCOME_META_KEYS,
    SUPPORTED_ANALYSIS_MODES,
    SUPPORTED_EXTENSIONS,
    SUPPORTED_OPERATIONS,
    AnalyzeRequest,
    AnalyzeResponse,
    Artifact,
    ContractError,
    InputSource,
    ModelConfig,
    SafetyInfo,
    TimingInfo,
    WarningItem,
    structural_validation_info,
    empty_result_data,
    error_response,
)
from core.constants import DEFAULT_OLLAMA_BASE_URL, DEFAULT_OLLAMA_MODEL
from core.io.excel_loader import (
    CSV_SHEET_NAME,
    is_csv_path,
    is_excel_path,
    load_tabular,
)
from core import deadline
from core.answer import Answer, ask
from core.io import table_structure

# 시간 제한 안에서 응답(JSON, 결과 파일)을 쓰는 데 남겨 두는 시간.
RESPONSE_MARGIN_SECONDS = 5.0

_UNSAFE_OUTPUT_MARKERS = ("안전하지 않은 코드", "shouldn't use", "malicious")


@dataclass
class _LoadedInput:
    source: InputSource
    path: Path
    frame: pd.DataFrame
    frame_snapshot: pd.DataFrame
    sheet_name: str | int
    sheet_names: list[str]
    label: str
    original_bytes: bytes


def analyze_excel(request: AnalyzeRequest | dict[str, Any] | None) -> dict[str, Any]:
    """Public Python entry: JSON-like request → JSON-like response."""
    started = time.perf_counter()
    request_id = ""
    try:
        parsed = parse_analyze_request(request)
        request_id = parsed.request_id
        response = _execute(parsed, started=started)
    except ContractError as exc:
        response = error_response(
            request_id=request_id or _peek_request_id(request),
            status="invalid_request",
            code=exc.code,
            message=exc.message,
            stage=exc.stage,
            retryable=exc.retryable,
            elapsed_ms=_elapsed_ms(started),
        )
    except Exception as exc:
        response = _exception_response(
            request_id=request_id or _peek_request_id(request),
            exc=exc,
            elapsed_ms=_elapsed_ms(started),
        )
    return json_safe(response.to_dict())


def parse_analyze_request(payload: AnalyzeRequest | dict[str, Any] | None) -> AnalyzeRequest:
    if isinstance(payload, AnalyzeRequest):
        _validate_parsed(payload)
        return payload
    if not isinstance(payload, dict):
        raise ContractError("invalid_request", "Request must be a JSON object.")

    version = str(payload.get("contract_version") or "").strip()
    if version != CONTRACT_VERSION:
        raise ContractError(
            "unsupported_contract_version",
            f"Unsupported contract_version: {version!r}. Expected {CONTRACT_VERSION}.",
        )

    request_id = payload.get("request_id")
    if request_id is None or not str(request_id).strip():
        raise ContractError("missing_request_id", "request_id is required.")
    request_id = str(request_id).strip()

    operation = str(payload.get("operation") or "").strip() or "analyze"
    if operation not in SUPPORTED_OPERATIONS:
        raise ContractError(
            "invalid_operation",
            f"Unsupported operation: {operation!r}.",
        )

    analysis_mode = str(payload.get("analysis_mode") or "").strip().lower()
    if analysis_mode not in SUPPORTED_ANALYSIS_MODES:
        raise ContractError(
            "invalid_analysis_mode",
            "analysis_mode must be 'single' or 'multi'.",
        )

    user_prompt = payload.get("user_prompt")
    if not isinstance(user_prompt, str) or not user_prompt.strip():
        raise ContractError("missing_user_prompt", "user_prompt is required.")

    # 계약 1.0 필드라 받기는 하지만 새 엔진은 프로필을 쓰지 않는다.
    profile_name = str(payload.get("profile_name") or "generic").strip().lower() or "generic"

    model = _parse_model(payload.get("model"))
    timeout_seconds = _parse_timeout(payload.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS))
    output_directory = payload.get("output_directory")
    if not isinstance(output_directory, str) or not output_directory.strip():
        raise ContractError(
            "invalid_output_directory",
            "output_directory is required and must be an absolute path.",
        )
    # Structural check only; directory is created later.
    from core.application.artifacts import resolve_output_root

    resolve_output_root(output_directory.strip())

    inputs = _parse_inputs(payload.get("inputs"), analysis_mode=analysis_mode)
    parsed = AnalyzeRequest(
        contract_version=CONTRACT_VERSION,
        request_id=request_id,
        operation=operation,
        inputs=tuple(inputs),
        user_prompt=user_prompt.strip(),
        analysis_mode=analysis_mode,
        profile_name=profile_name,
        model=model,
        timeout_seconds=timeout_seconds,
        output_directory=str(output_directory).strip(),
    )
    _validate_parsed(parsed)
    return parsed


def _validate_parsed(request: AnalyzeRequest) -> None:
    if request.analysis_mode == "single" and len(request.inputs) != 1:
        raise ContractError(
            "invalid_input_count",
            "analysis_mode 'single' requires exactly one input.",
        )
    if request.analysis_mode == "multi" and len(request.inputs) < 2:
        raise ContractError(
            "invalid_input_count",
            "analysis_mode 'multi' requires at least two inputs.",
        )


def _parse_model(raw: Any) -> ModelConfig:
    if raw is None:
        return ModelConfig(base_url=DEFAULT_OLLAMA_BASE_URL, name=DEFAULT_OLLAMA_MODEL)
    if not isinstance(raw, dict):
        raise ContractError("invalid_model", "model must be an object.")
    base_url = str(raw.get("base_url") or DEFAULT_OLLAMA_BASE_URL).strip()
    name = str(raw.get("name") or DEFAULT_OLLAMA_MODEL).strip()
    if not base_url or not name:
        raise ContractError("invalid_model", "model.base_url and model.name are required.")
    return ModelConfig(base_url=base_url, name=name)


def _parse_timeout(raw: Any) -> float:
    if raw is None:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ContractError("invalid_timeout", "timeout_seconds must be a positive number.") from exc
    if not math.isfinite(value) or value <= 0 or value > MAX_TIMEOUT_SECONDS:
        raise ContractError(
            "invalid_timeout",
            "timeout_seconds must be a finite number greater than 0.",
        )
    return value


def _parse_inputs(raw: Any, *, analysis_mode: str) -> list[InputSource]:
    if not isinstance(raw, list) or not raw:
        expected = "exactly one input" if analysis_mode == "single" else "at least two inputs"
        raise ContractError("invalid_input_count", f"inputs must contain {expected}.")
    seen: set[str] = set()
    parsed: list[InputSource] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ContractError("invalid_input", f"inputs[{index}] must be an object.")
        source_id = str(item.get("source_id") or "").strip()
        if not source_id:
            raise ContractError("missing_source_id", f"inputs[{index}].source_id is required.")
        if source_id in seen:
            raise ContractError(
                "duplicate_source_id",
                f"Duplicate source_id: {source_id!r}.",
            )
        seen.add(source_id)
        path_raw = item.get("path")
        if not isinstance(path_raw, str) or not path_raw.strip():
            raise ContractError("missing_input_path", f"inputs[{index}].path is required.")
        path = Path(path_raw.strip())
        if not path.is_absolute():
            raise ContractError(
                "invalid_input_path",
                f"inputs[{index}].path must be an absolute path.",
            )
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise ContractError(
                "unsupported_extension",
                f"Unsupported file extension: {suffix or path.name!r}.",
            )
        display_name = str(item.get("display_name") or path.name).strip() or path.name
        parsed.append(
            InputSource(
                source_id=source_id,
                path=str(path),
                sheet=_parse_sheet(item.get("sheet", 0), index=index),
                display_name=display_name,
            )
        )
    return parsed


def _parse_sheet(raw: Any, *, index: int) -> str | int:
    if raw is None:
        return 0
    if isinstance(raw, bool):
        raise ContractError("invalid_sheet", f"inputs[{index}].sheet is invalid.")
    if isinstance(raw, int):
        if raw < 0:
            raise ContractError("invalid_sheet", f"inputs[{index}].sheet must be >= 0.")
        return raw
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    raise ContractError("invalid_sheet", f"inputs[{index}].sheet is invalid.")


def _execute(request: AnalyzeRequest, *, started: float) -> AnalyzeResponse:
    dest_dir = request_output_dir(request.output_directory, request.request_id)
    with deadline.until(work_seconds(request.timeout_seconds, started)):
        loaded = [_load_input(item) for item in request.inputs]
        try:
            answer = _ask(request, loaded)
            return answer_response(
                request_id=request.request_id,
                answer=answer,
                dest_dir=dest_dir,
                elapsed_ms=_elapsed_ms(started),
                warnings=table_structure_warnings([(item.label, item.frame) for item in loaded]),
                data_extra={"analysis_mode": request.analysis_mode},
            )
        finally:
            _assert_inputs_unchanged(loaded)


def work_seconds(timeout_seconds: float, started: float) -> float:
    """요청의 시간 제한에서 이미 쓴 시간과 응답을 쓸 여유를 뺀, 일할 수 있는 시간.

    부르는 쪽은 시간 제한이 지나면 프로세스를 끝내므로, 그 전에 멈추고 timeout 응답을 써야 한다.
    """
    margin = min(RESPONSE_MARGIN_SECONDS, timeout_seconds * 0.1)
    return timeout_seconds - margin - (time.perf_counter() - started)


def _load_input(source: InputSource) -> _LoadedInput:
    path = Path(source.path)
    if not path.is_file():
        raise ContractError(
            "missing_file",
            f"Input file not found: {path.name}.",
            stage="file_loading",
        )
    original_bytes = path.read_bytes()
    if is_csv_path(path):
        sheet_names = [CSV_SHEET_NAME]
        sheet_name: str | int = CSV_SHEET_NAME
        if isinstance(source.sheet, str) and source.sheet not in {CSV_SHEET_NAME, path.name}:
            raise ContractError(
                "invalid_sheet",
                f"CSV input {source.source_id!r} has no sheet named {source.sheet!r}.",
                stage="file_loading",
            )
        if isinstance(source.sheet, int) and source.sheet not in {0}:
            raise ContractError(
                "invalid_sheet",
                f"CSV input {source.source_id!r} only supports sheet 0.",
                stage="file_loading",
            )
        frame = load_tabular(path)
    elif is_excel_path(path):
        try:
            excel = pd.ExcelFile(path)
            sheet_names = [str(name) for name in excel.sheet_names]
        except Exception as exc:
            raise ContractError(
                "invalid_file",
                f"Could not read Excel workbook: {path.name}.",
                stage="file_loading",
            ) from exc
        if not sheet_names:
            raise ContractError(
                "invalid_sheet",
                f"Workbook {path.name} has no sheets.",
                stage="file_loading",
            )
        sheet_name = _resolve_sheet(source.sheet, sheet_names, source_id=source.source_id)
        try:
            frame = load_tabular(path, sheet_name=sheet_name)
        except Exception as exc:
            raise ContractError(
                "invalid_sheet",
                f"Could not load sheet {sheet_name!r} from {path.name}.",
                stage="file_loading",
            ) from exc
    else:
        raise ContractError(
            "unsupported_extension",
            f"Unsupported file extension: {path.suffix!r}.",
            stage="file_loading",
        )
    copied = frame.copy()
    return _LoadedInput(
        source=source,
        path=path,
        frame=copied,
        frame_snapshot=copied.copy(),
        sheet_name=sheet_name,
        sheet_names=sheet_names,
        label=source.display_name,
        original_bytes=original_bytes,
    )


def _resolve_sheet(
    requested: str | int,
    sheet_names: list[str],
    *,
    source_id: str,
) -> str:
    if isinstance(requested, int):
        if requested >= len(sheet_names):
            raise ContractError(
                "invalid_sheet",
                f"Sheet index {requested} is out of range for {source_id!r}.",
                stage="file_loading",
            )
        return sheet_names[requested]
    if requested in sheet_names:
        return requested
    raise ContractError(
        "invalid_sheet",
        f"Sheet {requested!r} was not found for {source_id!r}.",
        stage="file_loading",
    )


def _ask(request: AnalyzeRequest, loaded: list[_LoadedInput]) -> Answer:
    """표 하나면 그 표를, 여러 개면 (이름, 표) 목록을 새 엔진에 넘긴다. 앱 화면과 같은 입구다."""
    if request.analysis_mode == "single":
        source: pd.DataFrame | list[tuple[str, pd.DataFrame]] = loaded[0].frame.copy()
    else:
        labels = _unique_frame_labels(loaded)
        source = [(label, item.frame.copy()) for label, item in zip(labels, loaded)]
    return ask(source, request.user_prompt, model=request.model.name, base_url=request.model.base_url)


def _unique_frame_labels(loaded: list[_LoadedInput]) -> list[str]:
    used: dict[str, int] = {}
    labels: list[str] = []
    for item in loaded:
        base = item.source.display_name or item.path.name
        count = used.get(base, 0)
        used[base] = count + 1
        if count == 0:
            labels.append(base)
        else:
            labels.append(f"{base} [{item.source.source_id}]")
    if len(set(labels)) != len(labels):
        labels = [f"{item.source.display_name} [{item.source.source_id}]" for item in loaded]
    return labels


# 엔진이 답을 내지 않은 경우의 (상태, 코드, 다시 시도할 만한지). 되묻기와 단계 한도는 실패가 아니라 cannot_plan이다.
_NOT_ANSWERED = {
    "asked": ("cannot_plan", "needs_clarification", False),
    "time limit": ("timeout", "timeout", True),
}
_NO_ANSWER = ("cannot_plan", "no_answer", False)


def answer_response(
    *,
    request_id: str,
    answer: Answer,
    dest_dir: Path,
    elapsed_ms: int,
    warnings: list[WarningItem] | None = None,
    data_extra: dict[str, Any] | None = None,
    workbook: Artifact | None = None,
) -> AnalyzeResponse:
    """새 엔진의 답(core.answer.Answer)을 계약 1.0 응답으로 옮긴다. analyze와 transform이 함께 쓴다."""
    meta = answer.meta if isinstance(answer.meta, dict) else {}
    stopped = str(meta.get("engine_stopped") or "")
    data = empty_result_data(route="step_engine")
    data.update(data_extra or {})
    data.update(_allowlisted_meta(meta))
    warnings = list(warnings or [])
    if answer.table is None:
        status, code, retryable = _NOT_ANSWERED.get(stopped, _NO_ANSWER)
        return error_response(
            request_id=request_id,
            status=status,
            code=code,
            message=_public_error_message(answer.text),
            stage="analysis",
            retryable=retryable,
            elapsed_ms=elapsed_ms,
            text=answer.text,
            data=data,
            warnings=warnings,
            safety=SafetyInfo(
                validation_status="not_applicable",
                validation=structural_validation_info("not_run"),
            ),
        )
    data.update(dataframe_preview(answer.table, limit=PREVIEW_ROW_LIMIT))
    if meta.get("chart_problem"):
        warnings.append(
            WarningItem(code="chart_not_drawn", message=str(meta["chart_problem"]), stage="analysis")
        )
    artifacts: list[Artifact] = [workbook] if workbook is not None else []
    chart_path = meta.get("chart_path")
    if chart_path:
        copied = materialize_existing_file(dest_dir, chart_path, kind="chart", artifact_id="chart")
        if copied is not None:
            artifacts.append(copied)
    if not answer.table.empty:
        artifacts.append(
            write_dataframe_xlsx(dest_dir, answer.table, filename="result.xlsx", artifact_id="result-table")
        )
    write_manifest(dest_dir, artifacts)
    return AnalyzeResponse(
        contract_version=CONTRACT_VERSION,
        request_id=request_id,
        status="success",
        text=answer.text,
        data=data,
        artifacts=artifacts,
        warnings=warnings,
        # 새 엔진의 답은 계획 검증을 거치지 않는다. 코드는 운영체제 한도가 걸린 프로세스에서만 돈다.
        safety=SafetyInfo(
            validation_status="not_run",
            unsafe_output_blocked=False,
            validation=structural_validation_info("not_run"),
        ),
        timing=TimingInfo(elapsed_ms=elapsed_ms),
    )


def _allowlisted_meta(meta: dict | None) -> dict[str, Any]:
    if not isinstance(meta, dict):
        return {}
    out: dict[str, Any] = {}
    for key in SAFE_OUTCOME_META_KEYS:
        if key not in meta:
            continue
        value = meta[key]
        if key == "workbook_sheets" and value:
            out[key] = [str(item) for item in value]
        else:
            out[key] = json_safe(value)
    return out


def table_structure_warnings(tables: list[tuple[str, pd.DataFrame]]) -> list[WarningItem]:
    """How each (label, table) was read (header row, summary rows left out, unverified layout)."""
    warnings: list[WarningItem] = []
    for label, frame in tables:
        found = table_structure.notice(frame.attrs.get(table_structure.ATTRS_KEY))
        if not found:
            continue
        code, message = found
        if len(tables) > 1:
            message = f"[{label}] {message}"
        warnings.append(WarningItem(code=code, message=message, stage="file_loading"))
    return warnings


def _looks_like_unsafe_block(reply: str | None) -> bool:
    text = str(reply or "").lower()
    return any(marker.lower() in text for marker in _UNSAFE_OUTPUT_MARKERS)


def _assert_inputs_unchanged(loaded: list[_LoadedInput]) -> None:
    for item in loaded:
        current = item.path.read_bytes()
        if current != item.original_bytes:
            raise RuntimeError(
                f"Headless analysis must not modify input file {item.path.name}."
            )
        if not item.frame.equals(item.frame_snapshot):
            raise RuntimeError(
                f"Headless analysis must not mutate source DataFrame {item.source.source_id}."
            )


def _peek_request_id(payload: AnalyzeRequest | dict[str, Any] | None) -> str:
    if isinstance(payload, AnalyzeRequest):
        return payload.request_id
    if isinstance(payload, dict):
        return str(payload.get("request_id") or "")
    return ""


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _public_error_message(message: str, *, limit: int = 500) -> str:
    text = str(message or "").strip()
    lowered = text.lower()
    if "traceback" in lowered:
        text = text.split("Traceback", 1)[0].strip() or "An analysis error occurred."
    text = text.replace("\x00", "")
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _exception_response(
    *,
    request_id: str,
    exc: BaseException,
    elapsed_ms: int,
) -> AnalyzeResponse:
    status, code, stage, retryable, exception_type = _classify_exception(exc)
    return error_response(
        request_id=request_id,
        status=status,
        code=code,
        message=_public_error_message(str(exc) or exc.__class__.__name__),
        stage=stage,
        retryable=retryable,
        elapsed_ms=elapsed_ms,
        exception_type=exception_type,
        safety=SafetyInfo(
            validation_status="not_applicable",
            unsafe_output_blocked=_looks_like_unsafe_block(str(exc)),
            validation=structural_validation_info("not_run"),
        ),
    )


def _exception_chain(exc: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(chain) < 8:
        seen.add(id(current))
        chain.append(current)
        cause = current.__cause__
        if cause is None and not getattr(current, "__suppress_context__", False):
            cause = current.__context__
        current = cause
    return chain


def _classify_exception(exc: BaseException) -> tuple[str, str, str, bool, str]:
    chain = _exception_chain(exc)
    if any(isinstance(item, KeyboardInterrupt) for item in chain):
        return "cancelled", "cancelled", "execution", True, "KeyboardInterrupt"
    try:
        import requests
    except ImportError:
        requests = None  # type: ignore[assignment]
    if requests is not None:
        for item in chain:
            if isinstance(item, requests.exceptions.Timeout):
                return "timeout", "model_timeout", "model", True, type(item).__name__
            if isinstance(item, requests.exceptions.ConnectionError):
                return (
                    "model_unavailable",
                    "model_unavailable",
                    "model",
                    True,
                    type(item).__name__,
                )
            if isinstance(item, requests.exceptions.HTTPError):
                text = str(item).lower()
                if "404" in text or "not found" in text:
                    return (
                        "model_unavailable",
                        "model_not_found",
                        "model",
                        True,
                        type(item).__name__,
                    )
    for item in chain:
        if isinstance(item, TimeoutError):
            return "timeout", "timeout", "execution", True, type(item).__name__
        name = item.__class__.__name__.lower()
        text = str(item).lower()
        if "cancelled" in name:
            return "cancelled", "cancelled", "execution", True, type(item).__name__
        if "timeout" in name or "timed out" in text:
            return "timeout", "timeout", "execution", True, type(item).__name__
        if "connection refused" in text or "failed to establish" in text:
            return (
                "model_unavailable",
                "model_unavailable",
                "model",
                True,
                type(item).__name__,
            )
        if "model" in text and ("not found" in text or "does not exist" in text):
            return "model_unavailable", "model_not_found", "model", True, type(item).__name__
        if "cannot_plan" in text:
            return "cannot_plan", "cannot_plan", "planning", False, type(item).__name__
    return "execution_failed", "execution_failed", "execution", True, type(exc).__name__
