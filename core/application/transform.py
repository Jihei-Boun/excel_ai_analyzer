"""operation "transform": 질문대로 엑셀을 바꾼 사본을 만든다 (계약 1.0).

새 엔진(core.answer.ask)이 통합 문서의 시트들을 표로 받고, 원본 바이트도 받는다.
- 모델이 edit로 사본을 고쳤으면 그 사본을 저장한다. 결과 표는 코드가 계산한 바뀐 칸 목록이다.
- 모델이 답 표를 냈으면 그 표를 (고친) 사본에 새 시트로 붙인다.
무엇을 고칠지, 어떤 행·열을 뽑을지는 모델이 정한다. 원본 파일은 바꾸지 않는다.

응답 data.changes (편집했을 때만): 코드가 원본과 사본을 비교한 차이 (core.editing.changes).
계약 버전은 1.0 그대로이고 칸만 더한다 (2026-12-22 결정: 1.0을 쓰는 쪽이 깨지지 않게).
warnings는 사실만 알린다: 다시 계산하지 못함, 칸 목록이 잘림, 사본의 수식 칸에 저장된 값이 없음.

요청: {"contract_version": "1.0", "request_id", "operation": "transform", "source": {"path"},
       "user_prompt", "model": {"base_url", "name"}, "timeout_seconds", "output_directory", "policies"}
결과: output_directory/<request_id>_transformed.xlsx (kind "workbook") + 결과 표 (result.xlsx)
"""

from __future__ import annotations

import datetime as dt
import io
import math
import re
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.answer import ask
from core.application.artifacts import (
    json_safe,
    resolve_output_root,
    sanitize_request_dirname,
    sha256_file,
    write_bytes_artifact,
)
from core.application.contracts import (
    CONTRACT_VERSION,
    DEFAULT_TIMEOUT_SECONDS,
    ContractError,
    WarningItem,
    error_response,
)
from core.application.headless import (
    _elapsed_ms,
    _exception_response,
    _parse_model,
    _parse_timeout,
    answer_response,
    table_structure_warnings,
    work_seconds,
)
from core import deadline
from core.constants import DEFAULT_OLLAMA_MODEL
from core.io.excel_loader import load_tabular

OPERATION = "transform"
_REQUEST_KEYS = frozenset(
    {
        "contract_version",
        "request_id",
        "operation",
        "source",
        "user_prompt",
        "model",
        "timeout_seconds",
        "output_directory",
        "policies",
    }
)
_SHEET_TITLE_BAD = re.compile(r"[\[\]:*?/\\]")
DEFAULT_SHEET_TITLE = "결과"


def is_transform_request(payload: Any) -> bool:
    return isinstance(payload, dict) and payload.get("operation") == OPERATION


def transform_excel(payload: Any) -> dict[str, Any]:
    """JSON 요청 → JSON 응답. 원본이 바뀌면 예외로 끝난다 (성공으로 돌려주지 않는다)."""
    started = time.perf_counter()
    request_id = str(payload.get("request_id") or "") if isinstance(payload, dict) else ""
    source: Path | None = None
    source_sha = ""
    try:
        request = _parse(payload)
        request_id = request["request_id"]
        source = request["source"]
        source_sha = sha256_file(source)
        with deadline.until(work_seconds(request["timeout_seconds"], started)):
            response = _transform(request, started=started)
        _assert_unchanged(source, source_sha)
        return json_safe(response.to_dict())
    except ContractError as exc:
        if source is not None and source_sha:
            _assert_unchanged(source, source_sha)
        return json_safe(
            error_response(
                request_id=request_id,
                status="invalid_request",
                code=exc.code,
                message=exc.message,
                stage=exc.stage,
                retryable=exc.retryable,
                elapsed_ms=_elapsed_ms(started),
            ).to_dict()
        )
    except Exception as exc:  # noqa: BLE001 — 모델 연결 실패 등은 analyze와 같은 상태로 알린다
        if source is not None and source_sha:
            _assert_unchanged(source, source_sha)
        return json_safe(_exception_response(request_id=request_id, exc=exc, elapsed_ms=_elapsed_ms(started)).to_dict())


def _parse(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ContractError("invalid_request", "Request must be a JSON object.")
    extra = sorted(set(payload) - _REQUEST_KEYS)
    if extra:
        raise ContractError("forbidden_request_field", f"Unknown transform request fields: {extra}.")
    if str(payload.get("contract_version") or "").strip() != CONTRACT_VERSION:
        raise ContractError("unsupported_contract_version", f"Expected contract_version {CONTRACT_VERSION}.")
    request_id = str(payload.get("request_id") or "").strip()
    if not request_id:
        raise ContractError("missing_request_id", "request_id is required.")
    prompt = payload.get("user_prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ContractError("missing_user_prompt", "user_prompt is required.")
    raw_source = payload.get("source")
    if not isinstance(raw_source, dict) or not isinstance(raw_source.get("path"), str):
        raise ContractError("invalid_input", "source must be an object with a path.")
    source = Path(raw_source["path"])
    if not source.is_absolute():
        raise ContractError("invalid_input", "source.path must be an absolute path.")
    if source.suffix.lower() != ".xlsx":
        raise ContractError("unsupported_extension", "transform accepts one .xlsx workbook.")
    if not source.is_file():
        raise ContractError("missing_file", f"Input file not found: {source.name}.", stage="file_loading")
    output_dir = resolve_output_root(str(payload.get("output_directory") or ""))
    if not output_dir.is_dir():
        raise ContractError("invalid_output_directory", "output_directory must be an existing directory.")
    if output_dir == source.resolve().parent:
        raise ContractError("invalid_output_directory", "output_directory must not be the source folder.")
    policies = payload.get("policies", {})
    if not isinstance(policies, dict):
        raise ContractError("invalid_policies", "policies must be an object.")
    model = _parse_model(payload.get("model") or {"name": DEFAULT_OLLAMA_MODEL})
    return {
        "request_id": request_id,
        "prompt": prompt.strip(),
        "source": source,
        "output_dir": output_dir,
        "model": model,
        "timeout_seconds": _parse_timeout(payload.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)),
    }


def _transform(request: dict[str, Any], *, started: float):
    source: Path = request["source"]
    try:
        sheet_names = [str(name) for name in pd.ExcelFile(source).sheet_names]
        tables = [(name, load_tabular(source, sheet_name=name)) for name in sheet_names]
    except Exception as exc:
        raise ContractError("invalid_file", f"Could not read workbook: {source.name}.", stage="file_loading") from exc
    model = request["model"]
    answer = ask(tables, request["prompt"], model=model.name, base_url=model.base_url, book=source.read_bytes())
    workbook = None
    data_extra: dict[str, Any] = {"operation": OPERATION, "source_sheets": sheet_names}
    warnings = table_structure_warnings(tables)
    changes = answer.meta.get("changes") if answer.book is not None else None
    if isinstance(changes, dict):
        data_extra["changes"] = public_changes(changes)
        warnings += change_warnings(changes)
    payload = answer.book
    if answer.table is not None and answer.meta.get("answer_table"):
        title = sheet_title(str(answer.meta["answer_table"]), sheet_names)
        payload = workbook_with_sheet(payload if payload is not None else source, answer.table, title)
        data_extra["new_sheet"] = title
    if payload is not None:
        filename = f"{sanitize_request_dirname(request['request_id'])}_transformed.xlsx"
        workbook = write_bytes_artifact(
            request["output_dir"], filename, payload, kind="workbook", artifact_id="transformed-workbook"
        )
        if has_formulas(payload):
            warnings.append(_FORMULA_VALUES_NOT_STORED)
    return answer_response(
        request_id=request["request_id"],
        answer=answer,
        dest_dir=request["output_dir"],
        elapsed_ms=_elapsed_ms(started),
        warnings=warnings,
        data_extra=data_extra,
        workbook=workbook,
    )


# 받아들인 사본에는 막는 사실(problems)과 서식 변경이 늘 없으므로 응답에서 뺀다.
_INTERNAL_CHANGE_KEYS = frozenset({"problems", "style_changes"})
_FORMULA_VALUES_NOT_STORED = WarningItem(
    code="formula_values_not_stored",
    message=(
        "Formula cells in the transformed workbook have no stored values. Excel recalculates them "
        "when the file is opened; tools that read stored values see them as empty."
    ),
    stage="output",
)


def public_changes(changes: dict[str, Any]) -> dict[str, Any]:
    """응답 data.changes: 코드가 계산한 차이에서 내부용 칸만 뺀다."""
    return {key: value for key, value in changes.items() if key not in _INTERNAL_CHANGE_KEYS}


def change_warnings(changes: dict[str, Any]) -> list[WarningItem]:
    warnings = []
    if not changes.get("recalculated"):
        warnings.append(
            WarningItem(
                code="recalc_unavailable",
                message=(
                    "The copy was not recalculated (LibreOffice is not available): formula values that "
                    "followed the edit are not listed in data.changes."
                ),
                stage="output",
            )
        )
    if changes.get("truncated"):
        warnings.append(
            WarningItem(
                code="changes_truncated",
                message=f"data.changes lists {len(changes.get('cells') or [])} of {changes.get('count')} changed cells.",
                stage="output",
            )
        )
    return warnings


def has_formulas(book: bytes) -> bool:
    """openpyxl로 저장한 사본은 수식 칸의 값을 남기지 않는다. 수식이 하나라도 있는지만 본다."""
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(book), read_only=True)
    try:
        return any(
            isinstance(value, str) and value.startswith("=")
            for sheet in workbook.worksheets
            for row in sheet.iter_rows(values_only=True)
            for value in row
        )
    finally:
        workbook.close()


def sheet_title(name: str, existing: list[str]) -> str:
    """엑셀 시트 이름 규칙(31자, []:*?/\\ 불가, 대소문자 무시 중복 불가)에 맞춘다. 이름 자체는 모델이 붙인 것."""
    base = _SHEET_TITLE_BAD.sub("_", name).strip().strip("'")[:31] or DEFAULT_SHEET_TITLE
    taken = {item.lower() for item in existing}
    title, n = base, 2
    while title.lower() in taken:
        suffix = f"_{n}"
        title, n = base[: 31 - len(suffix)] + suffix, n + 1
    return title


def workbook_with_sheet(source: Path | bytes, table: pd.DataFrame, title: str) -> bytes:
    """통합 문서(원본 파일 또는 고친 사본의 바이트)를 열어 맨 뒤에 결과 시트를 붙인 사본의 바이트.
    원본 파일은 쓰지 않는다."""
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(source) if isinstance(source, bytes) else source)
    sheet = book.create_sheet(title)
    sheet.append([_cell(c) for c in table.columns])
    for row in table.itertuples(index=False):
        sheet.append([_cell(v) for v in row])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _cell(value: Any) -> Any:
    if isinstance(value, np.generic):
        value = value.item()
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, (bool, int, float, str, dt.datetime, dt.date, dt.time)):
        return value
    return str(value)


def _assert_unchanged(path: Path, sha: str) -> None:
    if sha256_file(path) != sha:
        raise RuntimeError(f"transform must not modify the source workbook {path.name}.")
