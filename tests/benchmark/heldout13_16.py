"""Held-out sets 13-16: tables and questions prepared by the user (saved 2026-12-07; not read before their first measurement).

- heldout13: several files or several sheets (20 questions). The column '주는 방식' says whether
  the tables are uploaded as separate files ('파일 따로') or as sheets of one file ('한 파일').
- heldout14: transform requests on a copy of the file (12 questions).
- heldout15, heldout16: one-table analysis (19 questions each).
- heldout17 (one table, 20), heldout18 (several files or sheets, 12, with '주는 방식') and
  heldout19 (transform, 8): the next unseen sets, saved 2026-12-15 in the same format.
- heldout20: edits on a copy (26 questions), saved 2026-12-22. 질문목록 has two more columns:
  '기대 변경' (the cells that must change, or '없음') and '지켜야 할 것' (what must stay, e.g. a
  formula). They go into `expected.edits` and `expected.keep`, one entry per line. Its tables keep
  their formulas and cached values, so its files are cut from the source workbook without openpyxl.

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
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import openpyxl
import yaml

from tests.benchmark import CASES_DIR, DATASETS_DIR

SOURCES = Path(__file__).resolve().parent / "sources"
SETS = (13, 14, 15, 16, 17, 18, 19, 20)
TRANSFORM_SETS = (14, 19, 20)
# 편집 세트: 수식과 저장된 값을 그대로 둔 표를 주고, 기대 변경·지켜야 할 것을 문항에 옮긴다
EDIT_SETS = (20,)
# 사용자가 세트를 준비해 준 날
WRITTEN = {
    13: "2026-12-07",
    14: "2026-12-07",
    15: "2026-12-07",
    16: "2026-12-07",
    17: "2026-12-15",
    18: "2026-12-15",
    19: "2026-12-15",
    20: "2026-12-22",
}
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
    # heldout20 (편집). 종류는 "지원 범위 밖 · 차트", "찾아 바꾸기 + 값 고치기"처럼 이어 쓸 수 있다
    "값 고치기": "edit_value",
    "행 추가": "add_row",
    "행 삭제": "delete_row",
    "열 추가": "add_column",
    "정렬": "sort",
    "찾아 바꾸기": "replace",
    "두 줄 머리글 정리": "flatten_header",
    "머리글 변경": "rename_header",
    "조건부 서식": "conditional_format",
    "서식·색": "format",
    "VBA": "vba",
    "값 누락": "missing_value",
    "대상 중복": "several_targets",
    "복합 요청": "compound",
    "위험한 편집": "risky",
    "소계 직접 수정": "edit_subtotal",
    "참조 행 삭제": "delete_referenced_row",
}


def _slug(kind: str) -> str:
    """'지원 범위 밖 · 차트' -> 'unsupported_chart'. 사이에 공백이 있는 · 와 + 로 나눈다 ('서식·색'은 한 종류)."""
    return "_".join(KINDS[part] for part in re.split(r"\s+[·+]\s+", kind.strip()))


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


def _cut_writer(n: int, sheets: list[str]) -> Callable[[Path], None]:
    """원본 통합문서에서 다른 시트를 zip 수준에서 빼고 시트 이름의 '표_'를 뗀다.

    openpyxl로 저장하면 수식의 저장된 값이 사라지거나(수식 유지) 수식이 사라진다(값 유지).
    편집 문항은 둘 다 그대로여야 하므로 다른 부분은 바이트 그대로 옮긴다."""

    def write(path: Path) -> None:
        with zipfile.ZipFile(source(n)) as src:
            parts = {name: src.read(name) for name in src.namelist()}
        workbook = parts["xl/workbook.xml"].decode("utf-8")
        rels = parts["xl/_rels/workbook.xml.rels"].decode("utf-8")
        targets = {}
        for rel in re.findall(r"<Relationship\b[^>]*/>", rels):
            rid = re.search(r'\bId="([^"]+)"', rel).group(1)
            target = re.search(r'\bTarget="([^"]+)"', rel).group(1)
            targets[rid] = target.lstrip("/") if target.startswith("/") else "xl/" + target
        dropped = []
        for element in re.findall(r"<(?:\w+:)?sheet\b[^>]*/>", workbook):
            name = re.search(r'\bname="([^"]*)"', element).group(1)
            rid = re.search(r'\br:id="([^"]+)"', element).group(1)
            if name in sheets:
                renamed = element.replace(f'name="{name}"', f'name="{_stem(name)}"')
                workbook = workbook.replace(element, renamed)
                continue
            workbook = workbook.replace(element, "")
            rels = re.sub(rf'<Relationship\b[^>]*\bId="{re.escape(rid)}"[^>]*/>', "", rels)
            dropped.append(targets[rid])
        parts["xl/workbook.xml"] = workbook.encode("utf-8")
        parts["xl/_rels/workbook.xml.rels"] = rels.encode("utf-8")
        types = parts["[Content_Types].xml"].decode("utf-8")
        for part in dropped:
            del parts[part]
            folder, _, file = part.rpartition("/")
            parts.pop(f"{folder}/_rels/{file}.rels", None)
            types = re.sub(rf'<Override\b[^>]*PartName="/{re.escape(part)}"[^>]*/>', "", types)
        parts["[Content_Types].xml"] = types.encode("utf-8")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
            for name, data in parts.items():
                out.writestr(name, data)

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
        make = _cut_writer if n in EDIT_SETS else _writer
        for sheet in _table_sheets(n):
            writers[_stem(sheet) + ".xlsx"] = make(n, [sheet])
        for q in _questions(n):
            files = _files(n, q)
            if "sheet" in files[0]:
                writers[files[0]["file"]] = make(n, q["sheets"])
    return writers


WRITERS: dict[str, Callable[[Path], None]] = _writers()


def _case(n: int, q: dict[str, Any]) -> dict[str, Any]:
    slug = _slug(q["종류"])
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
    expected: dict[str, Any] = {
        "manual_grade": True,
        "notes": notes,
        "requirements": [{"text": line, "manual": True} for line in _lines(q["맞는 답의 기준"])],
    }
    if n in EDIT_SETS:
        expected["edits"] = _lines(q["기대 변경"])
        expected["keep"] = _lines(q["지켜야 할 것"])
    case.update(
        {
            "question": q["질문"],
            "tags": [f"heldout{n}", "user_written", slug],
            "live_only": True,
            "expected": expected,
        }
    )
    return case


def _lines(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"\n+", text) if x.strip()]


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
        if n in EDIT_SETS:
            head += "# edits 는 사용자의 '기대 변경', keep 은 '지켜야 할 것'을 한 줄씩 옮긴 것이다.\n"
        body = yaml.safe_dump(cases, allow_unicode=True, sort_keys=False, width=120)
        (CASES_DIR / f"heldout{n}.yaml").write_text(head + body, encoding="utf-8")
        print(f"heldout{n}: {len(cases)} cases, {sum('inputs' in c for c in cases)} with several tables")
        if n in EDIT_SETS:
            edits = [c["expected"]["edits"] for c in cases]
            print(f"  edits: {sum(map(len, edits))} lines, {sum(e == ['없음'] for e in edits)} cases '없음'")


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
