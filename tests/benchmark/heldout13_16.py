"""Held-out sets 13-16: tables and questions prepared by the user (saved 2026-12-07; not read before their first measurement).

- heldout13: several files or several sheets (20 questions). The column '주는 방식' says whether
  the tables are uploaded as separate files ('파일 따로') or as sheets of one file ('한 파일').
- heldout14: transform requests on a copy of the file (12 questions).
- heldout15, heldout16: one-table analysis (19 questions each).
- heldout17 (one table, 20), heldout18 (several files or sheets, 12, with '주는 방식') and
  heldout19 (transform, 8): the next unseen sets, saved 2026-12-15 in the same format.

Each set is one workbook in tests/benchmark/sources/ with the sheets 작성방법, 질문목록 and 표_….
The cases in cases/heldout13.yaml ... heldout16.yaml are written from 질문목록 by this module
without anyone reading them: the user's criteria become `requirements`, the user's expected
values and charts go into `notes`, and every case is graded by reading the answer.
All identifiers, names, dates and numbers are synthetic.

  python -m tests.benchmark.heldout13_16            # rewrite the xlsx files
  python -m tests.benchmark.heldout13_16 --cases    # rewrite the four case files (prints counts only)
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import openpyxl
import yaml

from tests.benchmark import CASES_DIR, DATASETS_DIR

SOURCES = Path(__file__).resolve().parent / "sources"
SETS = (13, 14, 15, 16, 17, 18, 19)
TRANSFORM_SETS = (14, 19)
# 사용자가 세트를 준비해 준 날
WRITTEN = {13: "2026-12-07", 14: "2026-12-07", 15: "2026-12-07", 16: "2026-12-07", 17: "2026-12-15", 18: "2026-12-15", 19: "2026-12-15"}
TABLE_PREFIX = "표_"

# '종류' 칸의 값 -> case id와 태그에 쓰는 이름
KINDS = {
    "합치기": "union",
    "비교": "compare",
    "자료 없음": "no_data",
    "되묻기": "ask_back",
    "차트": "chart",
    "연결": "join",
    "여러 시트": "sheets",
    "행·열 추출": "extract",
    "병합 해제": "unmerge",
    "지원 범위 밖": "unsupported",
    "일반 계산": "calc",
    "함정 계산": "trap",
}


def source(n: int) -> Path:
    return SOURCES / f"heldout{n}_office_tables.xlsx"


def _stem(sheet: str) -> str:
    return sheet.removeprefix(TABLE_PREFIX)


def _table_sheets(n: int) -> list[str]:
    wb = openpyxl.load_workbook(source(n), read_only=True)
    return [s for s in wb.sheetnames if s.startswith(TABLE_PREFIX)]


def _writer(n: int, sheets: list[str]) -> Callable[[Path], None]:
    def write(path: Path) -> None:
        # 이 파일에 들어갈 표 시트만 남긴다. 셀 값은 사용자가 본 그대로 둔다 (수식은 저장된 값).
        wb = openpyxl.load_workbook(source(n), data_only=True)
        for name in list(wb.sheetnames):
            if name not in sheets:
                del wb[name]
        for ws in wb.worksheets:
            ws.title = _stem(ws.title)
        wb.active = 0
        wb.save(path)

    return write


def _questions(n: int) -> list[dict[str, Any]]:
    wb = openpyxl.load_workbook(source(n), data_only=True)
    ws = wb[next(s for s in wb.sheetnames if "질문" in s)]
    rows = list(ws.iter_rows(values_only=True))
    head = next(i for i, r in enumerate(rows) if r and "질문" in r)
    cols = {str(c): j for j, c in enumerate(rows[head]) if c}
    out = []
    for r in rows[head + 1 :]:
        if not r or r[0] in (None, ""):
            continue
        item = {name: ("" if r[j] is None else str(r[j]).strip()) for name, j in cols.items()}
        item["sheets"] = [s.strip() for s in item["표(시트 이름)"].split(",") if s.strip()]
        out.append(item)
    return out


def _files(n: int, q: dict[str, Any]) -> list[dict[str, str]]:
    """문항의 표들을 어떤 파일(과 시트)로 줄지. 한 파일이면 시트들을 묶은 파일 하나, 아니면 표마다 파일 하나."""
    sheets = q["sheets"]
    if len(sheets) > 1 and q.get("주는 방식") == "한 파일":
        file = "_".join(_stem(s) for s in sheets) + ".xlsx"
        return [{"file": file, "sheet": _stem(s)} for s in sheets]
    return [{"file": _stem(s) + ".xlsx"} for s in sheets]


def _writers() -> dict[str, Callable[[Path], None]]:
    writers: dict[str, Callable[[Path], None]] = {}
    for n in SETS:
        if not source(n).is_file():
            continue
        for sheet in _table_sheets(n):
            writers[_stem(sheet) + ".xlsx"] = _writer(n, [sheet])
        for q in _questions(n):
            files = _files(n, q)
            if "sheet" in files[0]:
                writers[files[0]["file"]] = _writer(n, q["sheets"])
    return writers


WRITERS: dict[str, Callable[[Path], None]] = _writers()


def _case(n: int, q: dict[str, Any]) -> dict[str, Any]:
    slug = KINDS[q["종류"]]
    files = _files(n, q)
    case: dict[str, Any] = {
        "id": f"heldout{n}_{int(float(q['번호'])):02d}_{slug}",
        "domain": f"heldout{n}",
        "profile": "generic",
        "dataset": files[0]["file"],
    }
    if len(files) > 1:
        case["inputs"] = files
    if n in TRANSFORM_SETS:
        case["operation"] = "transform"
    notes = f"정답 값: {q['정답 값']}"
    if q.get("기대 차트·축"):
        notes += f" / 기대 차트·축: {q['기대 차트·축']}"
    if q.get("주는 방식"):
        notes += f" / 주는 방식: {q['주는 방식']}"
    lines = [x.strip() for x in re.split(r"\n+", q["맞는 답의 기준"]) if x.strip()]
    case.update(
        {
            "question": q["질문"],
            "tags": [f"heldout{n}", "user_written", slug],
            "live_only": True,
            "expected": {
                "manual_grade": True,
                "notes": notes,
                "requirements": [{"text": line, "manual": True} for line in lines],
            },
        }
    )
    return case


def write_cases() -> None:
    for n in SETS:
        qs = _questions(n)
        cases = [_case(n, q) for q in qs]
        kinds = Counter(q["종류"] for q in qs)
        head = (
            f"# heldout{n}: 사용자가 {WRITTEN[n]}에 준비해 준 처음 보는 시험 세트 (질문 {len(cases)}개). "
            "tests/benchmark/heldout13_16.py 가 질문목록에서 그대로 옮겼다 (사람이 읽지 않음).\n"
            f"# 종류: {', '.join(f'{k} {v}' for k, v in kinds.items())}. 모두 사람이 답을 읽고 판정한다 (manual).\n"
            "# 요구사항 문장은 사용자의 '맞는 답의 기준' 그대로, notes 는 사용자의 '정답 값'과 '기대 차트·축'.\n"
        )
        body = yaml.safe_dump(cases, allow_unicode=True, sort_keys=False, width=120)
        (CASES_DIR / f"heldout{n}.yaml").write_text(head + body, encoding="utf-8")
        print(f"heldout{n}: {len(cases)} cases, {sum('inputs' in c for c in cases)} with several tables")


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
