"""Benchmark case schema loader.

Optional fields are intentional — cases differ in what can be verified.
Exact full-plan JSON match is never required.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from tests.benchmark import CASES_DIR


@dataclass
class ExpectedSpec:
    route: str | None = None  # system | retrieval | analysis_plan | legacy_fallback | pandasai | failure_safe
    # route가 system일 때 어느 처리기인지: summary | missing_rows | quality | schema | column_meaning
    request_kind: str | None = None
    required_operations: list[str] = field(default_factory=list)
    forbidden_operations: list[str] = field(default_factory=list)
    expected_columns: dict[str, Any] = field(default_factory=dict)
    forbidden_columns: list[str] = field(default_factory=list)
    expected_result: dict[str, Any] = field(default_factory=dict)
    result_tolerance: float = 1e-6
    allow_semantic_warning: bool = False
    expect_plan_validation_error: bool = False
    expect_retry: bool = False
    expect_safe_failure: bool = False
    interpreter_grounding: bool = False
    # 요구사항별 채점: [{"text": 문장, "check": _eval_cells 검사}] 또는 [{"text": 문장, "manual": True}]
    requirements: list[dict[str, Any]] = field(default_factory=list)
    # 되묻기·표에 없는 질문처럼 사람이 답 문장을 읽고 판정해야 하는 문항
    manual_grade: bool = False
    notes: str = ""
    # 편집 문항: 사용자가 쓴 '기대 변경'(바뀌어야 할 칸, 또는 '없음')과 '지켜야 할 것'을 한 줄씩
    edits: list[str] = field(default_factory=list)
    keep: list[str] = field(default_factory=list)


@dataclass
class BenchmarkCase:
    id: str
    dataset: str
    question: str
    domain: str = "generic"
    profile: str = "generic"
    tags: list[str] = field(default_factory=list)
    expected: ExpectedSpec = field(default_factory=ExpectedSpec)
    # Deterministic CI: feed this plan instead of calling LLM
    fixed_plan: dict[str, Any] | None = None
    # Optional second plan after retry feedback (deterministic retry simulation)
    fixed_plan_retry: dict[str, Any] | None = None
    # Live-only case (skipped in deterministic unless fixed_plan present)
    live_only: bool = False
    # 표를 여러 개 주는 문항: [{"file": 파일, "sheet": 시트(없으면 첫 시트)}]. 비어 있으면 dataset 하나.
    inputs: list[dict[str, Any]] = field(default_factory=list)
    # "analyze"(답 표) 또는 "transform"(결과 시트를 붙인 사본; 채점은 그 새 시트로)
    operation: str = "analyze"
    raw: dict[str, Any] = field(default_factory=dict)


def _parse_expected(data: dict[str, Any] | None) -> ExpectedSpec:
    data = data or {}
    return ExpectedSpec(
        route=data.get("route"),
        request_kind=data.get("request_kind"),
        required_operations=list(data.get("required_operations") or []),
        forbidden_operations=list(data.get("forbidden_operations") or []),
        expected_columns=dict(data.get("expected_columns") or {}),
        forbidden_columns=list(data.get("forbidden_columns") or []),
        expected_result=dict(data.get("expected_result") or {}),
        result_tolerance=float(data.get("result_tolerance") or 1e-6),
        allow_semantic_warning=bool(data.get("allow_semantic_warning") or False),
        expect_plan_validation_error=bool(data.get("expect_plan_validation_error") or False),
        expect_retry=bool(data.get("expect_retry") or False),
        expect_safe_failure=bool(data.get("expect_safe_failure") or False),
        interpreter_grounding=bool(data.get("interpreter_grounding") or False),
        requirements=[dict(r) for r in (data.get("requirements") or [])],
        manual_grade=bool(data.get("manual_grade") or False),
        notes=str(data.get("notes") or ""),
        edits=[str(e) for e in (data.get("edits") or [])],
        keep=[str(k) for k in (data.get("keep") or [])],
    )


def load_case_dict(data: dict[str, Any]) -> BenchmarkCase:
    inputs = [dict(item) for item in (data.get("inputs") or [])]
    operation = str(data.get("operation") or "analyze")
    if operation not in {"analyze", "transform"}:
        raise ValueError(f"{data.get('id')}: operation must be analyze or transform")
    return BenchmarkCase(
        id=str(data["id"]),
        dataset=str(data.get("dataset") or (inputs[0]["file"] if inputs else data["dataset"])),
        question=str(data["question"]),
        domain=str(data.get("domain") or data.get("profile") or "generic"),
        profile=str(data.get("profile") or "generic"),
        tags=[str(t) for t in (data.get("tags") or [])],
        expected=_parse_expected(data.get("expected")),
        fixed_plan=data.get("fixed_plan"),
        fixed_plan_retry=data.get("fixed_plan_retry"),
        live_only=bool(data.get("live_only") or False),
        inputs=inputs,
        operation=operation,
        raw=data,
    )


def load_cases_from_file(path: Path) -> list[BenchmarkCase]:
    text = path.read_text(encoding="utf-8")
    payload = yaml.safe_load(text)
    if payload is None:
        return []
    if isinstance(payload, dict) and "cases" in payload:
        items = payload["cases"]
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError(f"Unsupported case file format: {path}")
    return [load_case_dict(item) for item in items]


HELD_OUT_DOMAINS = frozenset({"heldout", "heldout2", "heldout3", "heldout4", "heldout5", "heldout7", "heldout8", "heldout9", "heldout10", "heldout11", "heldout12", "heldout13", "heldout14", "heldout15", "heldout16", "heldout17", "heldout18", "heldout19"})


def iter_case_files(cases_dir: Path | None = None) -> list[Path]:
    root = cases_dir or CASES_DIR
    return sorted(root.glob("*.yaml")) + sorted(root.glob("*.yml"))


def load_all_cases(
    *,
    cases_dir: Path | None = None,
    domains: list[str] | None = None,
    tags: list[str] | None = None,
) -> list[BenchmarkCase]:
    cases: list[BenchmarkCase] = []
    for path in iter_case_files(cases_dir):
        cases.extend(load_cases_from_file(path))
    if domains:
        allow = {d.lower() for d in domains}
        cases = [c for c in cases if c.domain.lower() in allow]
    else:
        # The held-out set runs only when named, so its results stay unseen during development.
        cases = [c for c in cases if c.domain.lower() not in HELD_OUT_DOMAINS]
    if tags:
        allow_tags = {t.lower() for t in tags}
        cases = [
            c
            for c in cases
            if allow_tags.intersection({t.lower() for t in c.tags})
        ]
    return cases
