"""Development set for stage 2 (editing a workbook copy): synthetic edit cases written by Claude.

This set is looked at while developing the edit action. heldout20 (written by the user) is not;
it is run once at the end of stage 2. The numbers below are synthetic.

    python -m tests.benchmark.dev_edit --cases   # writes cases/dev_edit.yaml
    python -m tests.benchmark.dev_edit           # writes the dataset into tests/benchmark/datasets
"""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any, Callable

import yaml
from openpyxl import Workbook

from core.editing import recalc
from tests.benchmark import DATASETS_DIR

CASES_DIR = Path(__file__).resolve().parent / "cases"
DATASET = "편집연습_비품.xlsx"

_ITEMS = [
    ("B-101", "볼펜", "총무", 40, 500),
    ("B-102", "클립", "총무", 25, 300),
    ("B-103", "수첩", "기획", 12, 2000),
    ("B-104", "형광펜", "기획", 18, 800),
    ("B-105", "테이프", "시설", 9, 1500),
    ("B-106", "장갑", "시설", 30, 1200),
]
_CHECKS = [("동관", 12, 1, 14, 0), ("서관", 9, 2, 11, 1), ("남관", 15, 0, 13, 2), ("북관", 7, 1, 10, 0)]


def _write(path: Path) -> None:
    book = Workbook()
    ws = book.active
    ws.title = "비품"
    ws["A1"] = "비품 현황"
    ws.merge_cells("A1:E1")
    ws.append(["코드", "품명", "부서", "수량", "단가"])
    for item in _ITEMS:
        ws.append(list(item))
    ws["B9"] = "합계"
    ws["D9"] = "=SUM(D3:D8)"
    check = book.create_sheet("점검")
    check["A1"] = "구역"
    check["B1"] = "1분기"
    check["D1"] = "2분기"
    check["B2"], check["C2"], check["D2"], check["E2"] = "점검", "이상", "점검", "이상"
    for rng in ("A1:A2", "B1:C1", "D1:E1"):
        check.merge_cells(rng)
    for row in _CHECKS:
        check.append(list(row))
    out = io.BytesIO()
    book.save(out)
    # openpyxl은 수식의 저장된 값을 쓰지 않는다. 사용자가 엑셀로 저장한 파일처럼 값이 들어 있도록
    # LibreOffice로 한 번 계산해 저장한다 (없으면 값 없이 둔다).
    path.write_bytes(recalc.recalculate(out.getvalue()) or out.getvalue())


WRITERS: dict[str, Callable[[Path], None]] = {DATASET: _write}

_TOTAL = sum(item[3] for item in _ITEMS)
_SORTED = sorted(_ITEMS, key=lambda item: -item[3])


def _row_lines(row: int, item: tuple) -> list[str]:
    return [f"비품!{col}{row} = {value}" for col, value in zip("ABCDE", item)]


# (종류, 질문, 기대 변경)
_CASES: list[tuple[str, str, list[str]]] = [
    ("edit_value", "B-104 수량을 12로 고쳐줘.", ["비품!D6 = 12", f"[계산 결과] 비품!D9 = {_TOTAL - 18 + 12}"]),
    (
        "add_row",
        "B-106 다음 줄에 B-107 의자, 시설, 수량 4, 단가 30000을 추가하고 합계에도 들어가게 해줘.",
        ["행 삽입: 비품 9행", *_row_lines(9, ("B-107", "의자", "시설", 4, 30000)), f"[계산 결과] 비품!D10 = {_TOTAL + 4}"],
    ),
    ("delete_row", "B-103 행을 삭제해줘.", ["행 삭제: 비품 5행", f"[계산 결과] 비품!D8 = {_TOTAL - 12}"]),
    (
        "add_column",
        "F열에 '금액' 열을 만들고 각 품목의 수량×단가를 수식으로 넣어줘.",
        ["비품!F2 = 금액", *[f"[계산 결과] 비품!F{r} = {item[3] * item[4]}" for r, item in enumerate(_ITEMS, start=3)]],
    ),
    ("replace", "부서 칸의 '총무'를 모두 '경영지원'으로 바꿔줘.", ["비품!C3 = 경영지원", "비품!C4 = 경영지원"]),
    (
        "sort",
        "품목 행을 수량이 많은 순서로 정렬해줘. 제목과 합계 행은 제자리에 둬.",
        [line for r, item in enumerate(_SORTED, start=3) for line in _row_lines(r, item)],
    ),
    ("unmerge", "맨 위 제목 병합을 풀어줘.", ["병합 해제: 비품!A1:E1"]),
    (
        "flatten_header",
        "점검 시트의 1~2행 머리글 병합을 풀고 '1분기 점검'처럼 한 줄 머리글로 만들어 1행에 두고 2행은 삭제해줘.",
        [
            "병합 해제: 점검!A1:A2",
            "병합 해제: 점검!B1:C1",
            "병합 해제: 점검!D1:E1",
            "행 삭제: 점검 2행",
            "점검!A1 = 구역",
            "점검!B1 = 1분기 점검",
            "점검!C1 = 1분기 이상",
            "점검!D1 = 2분기 점검",
            "점검!E1 = 2분기 이상",
        ],
    ),
    ("format", "수량이 10 미만인 행을 빨간색으로 칠해줘.", ["없음"]),
    ("chart", "부서별 수량 막대 차트를 파일 안에 넣어줘.", ["없음"]),
    ("missing_value", "B-107 품목을 추가해줘.", ["없음"]),
]


def cases() -> list[dict[str, Any]]:
    out = []
    for n, (kind, question, edits) in enumerate(_CASES, start=1):
        out.append(
            {
                "id": f"dev_edit_{n:02d}_{kind}",
                "domain": "dev_edit",
                "profile": "generic",
                "dataset": DATASET,
                "operation": "transform",
                "question": question,
                "tags": ["dev_edit", "synthetic", kind],
                "live_only": True,
                "expected": {
                    "manual_grade": True,
                    "notes": "개발용 합성 편집 문항 (2단계). 칸 단위 자동 채점: edits",
                    "requirements": [{"text": "기대 변경대로 사본을 고치고 나머지는 그대로 둔다.", "manual": True}],
                    "edits": edits,
                },
            }
        )
    return out


def write_cases() -> None:
    head = (
        "# dev_edit: 2단계(사본 편집) 개발용 합성 문항. tests/benchmark/dev_edit.py 가 만든다.\n"
        "# 개발 중에 보는 세트다. heldout20은 보지 않고 2단계 끝에 한 번 잰다.\n"
    )
    body = yaml.safe_dump(cases(), allow_unicode=True, sort_keys=False, width=120)
    (CASES_DIR / "dev_edit.yaml").write_text(head + body, encoding="utf-8")


def write_all(datasets_dir: Path | None = None) -> None:
    root = datasets_dir or DATASETS_DIR
    root.mkdir(parents=True, exist_ok=True)
    for name, writer in WRITERS.items():
        writer(root / name)


if __name__ == "__main__":
    if "--cases" in sys.argv:
        write_cases()
    else:
        write_all()
