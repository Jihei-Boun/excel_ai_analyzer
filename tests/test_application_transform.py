"""CLI transform: 새 엔진의 답 표를 원본 사본에 새 시트로 붙인다. 원본은 바뀌지 않는다.

모델은 정해 둔 답을 차례로 돌려주는 가짜로 바꾼다. 엔진, 코드 실행 상자, 엑셀 쓰기는 진짜로 돈다.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from core.application.contracts import CLI_EXIT_CODES
from core.application.transform import sheet_title, transform_excel
from core.io import table_structure


@pytest.fixture
def fake_model(monkeypatch: pytest.MonkeyPatch):
    seen: list[list[dict[str, str]]] = []

    def _set(actions: list[dict]):
        replies = iter(json.dumps(a, ensure_ascii=False) for a in actions)

        def _factory(*_a, **_k):
            def _chat(messages):
                seen.append([dict(m) for m in messages])
                return next(replies)

            return _chat

        monkeypatch.setattr("core.analysis.step_engine.ollama_chat", _factory)
        return seen

    return _set


def _book(path: Path) -> Path:
    """시트 두 개. '명단'은 머리글 위 제목이 병합돼 있고 굵은 글씨다 (사본에도 남아야 한다)."""
    book = Workbook()
    sheet = book.active
    sheet.title = "명단"
    sheet.append(["부서별 명단"])
    sheet.merge_cells("A1:C1")
    sheet["A1"].font = sheet["A1"].font.copy(bold=True)
    sheet.append(["이름", "부서", "점수"])
    for row in (["가", "영업", 70], ["나", "개발", 90], ["다", "영업", 85]):
        sheet.append(row)
    other = book.create_sheet("메모")
    other.append(["내용"])
    other.append(["참고"])
    book.save(path)
    return path


def _request(book: Path, out: Path, prompt: str = "영업 부서만 새 시트로 뽑아줘", **extra) -> dict:
    payload = {
        "contract_version": "1.0",
        "request_id": "t-1",
        "operation": "transform",
        "source": {"path": str(book)},
        "user_prompt": prompt,
        "timeout_seconds": 60,
        "model": {"base_url": "http://127.0.0.1:11434", "name": "m"},
        "output_directory": str(out),
        "policies": {"output_mode": "copy_with_new_sheet"},
    }
    payload.update(extra)
    return payload


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


PICK = {
    "action": "python",
    "code": "t = tables['명단 원본_셀']\nresult = t.iloc[2:][t.iloc[2:, 1] == '영업']",
    "save_as": "영업 명단",
}


def _out(tmp_path: Path) -> Path:
    out = tmp_path / "out"
    out.mkdir()
    return out


def test_answer_table_is_added_as_a_new_sheet_on_a_copy(tmp_path: Path, fake_model) -> None:
    seen = fake_model([PICK, {"action": "answer", "table": "영업 명단", "note": "영업 2명을 뽑았습니다."}])
    source = _book(tmp_path / "명단.xlsx")
    before = _sha(source)
    response = transform_excel(_request(source, _out(tmp_path)))

    assert response["status"] == "success", response
    assert _sha(source) == before
    assert response["data"]["new_sheet"] == "영업 명단"
    workbook = [a for a in response["artifacts"] if a["kind"] == "workbook"]
    assert len(workbook) == 1 and workbook[0]["filename"] == "t-1_transformed.xlsx"
    copy = load_workbook(workbook[0]["path"])
    assert copy.sheetnames == ["명단", "메모", "영업 명단"]
    assert [list(r) for r in copy["영업 명단"].iter_rows(min_row=2, values_only=True)] == [["가", "영업", 70], ["다", "영업", 85]]
    # 원래 시트는 병합과 서식까지 그대로다.
    assert [str(r) for r in copy["명단"].merged_cells.ranges] == ["A1:C1"]
    assert copy["명단"]["A1"].font.bold is True
    # 엔진은 모든 시트를 시트 이름으로 받는다.
    first = seen[0][-1]["content"]
    assert '"명단"' in first and '"메모"' in first


def test_response_warns_when_a_sheet_layout_could_not_be_verified(
    tmp_path: Path, fake_model, monkeypatch: pytest.MonkeyPatch
) -> None:
    """표 구조를 확인하지 못한 시트는 analyze와 똑같이 응답의 warnings로 알린다. 답과 사본은 그대로 나온다."""

    def _reader(_model):
        def _ask(_system, prompt):
            # '메모' 시트(1열 2행)만 올바로 읽고, '명단'은 읽지 못한다.
            if "참고" not in prompt:
                return {}
            return {"header_rows": [1], "first_column": "A", "last_column": "A", "first_data_row": 2, "last_data_row": 2}

        return _ask

    monkeypatch.delenv(table_structure.ENABLE_ENV)
    monkeypatch.setattr(table_structure, "_ollama_ask", _reader)
    fake_model([PICK, {"action": "answer", "table": "영업 명단", "note": "영업 2명을 뽑았습니다."}])
    response = transform_excel(_request(_book(tmp_path / "명단.xlsx"), _out(tmp_path)))

    assert response["status"] == "success", response
    assert response["data"]["new_sheet"] == "영업 명단"
    assert [(w["code"], w["stage"]) for w in response["warnings"]] == [
        (table_structure.NOTICE_UNVERIFIED, "file_loading")
    ]
    assert response["warnings"][0]["message"].startswith("[명단] ")


def test_question_back_writes_no_file(tmp_path: Path, fake_model) -> None:
    fake_model([{"action": "ask", "message": "어느 시트인가요?"}])
    out = _out(tmp_path)
    response = transform_excel(_request(_book(tmp_path / "명단.xlsx"), out))
    assert response["status"] == "cannot_plan"
    assert response["error"]["code"] == "needs_clarification"
    assert list(out.iterdir()) == []


@pytest.mark.parametrize(
    ("name", "existing", "expected"),
    [
        ("영업 명단", ["명단"], "영업 명단"),
        ("명단", ["명단"], "명단_2"),
        ("A/B: [초안]?", [], "A_B_ _초안__"),
        ("x" * 40, [], "x" * 31),
        ("", [], "결과"),
        ("결과", ["결과", "결과_2"], "결과_3"),
    ],
)
def test_sheet_title_follows_excel_rules(name: str, existing: list[str], expected: str) -> None:
    assert sheet_title(name, existing) == expected


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"contract_version": "0.9"}, "unsupported_contract_version"),
        ({"request_id": ""}, "missing_request_id"),
        ({"user_prompt": " "}, "missing_user_prompt"),
        ({"source": {"path": "relative.xlsx"}}, "invalid_input"),
        ({"extra": 1}, "forbidden_request_field"),
        ({"policies": "copy"}, "invalid_policies"),
    ],
)
def test_bad_requests_are_invalid(tmp_path: Path, change: dict, code: str) -> None:
    response = transform_excel(_request(_book(tmp_path / "명단.xlsx"), _out(tmp_path), **change))
    assert response["status"] == "invalid_request"
    assert response["error"]["code"] == code


def test_csv_and_missing_output_folder_are_invalid(tmp_path: Path) -> None:
    csv = tmp_path / "a.csv"
    csv.write_text("a\n1\n")
    assert transform_excel(_request(csv, _out(tmp_path)))["error"]["code"] == "unsupported_extension"
    book = _book(tmp_path / "명단.xlsx")
    assert transform_excel(_request(book, tmp_path / "없음"))["error"]["code"] == "invalid_output_directory"
    assert transform_excel(_request(book, tmp_path))["error"]["code"] == "invalid_output_directory"


def test_cli_dispatches_transform(
    tmp_path: Path, fake_model, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_model([PICK, {"action": "answer", "table": "영업 명단", "note": "끝"}])
    payload = _request(_book(tmp_path / "명단.xlsx"), _out(tmp_path))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload, ensure_ascii=False)))
    from core.application.cli import main

    code = main()
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["status"] == "success"
    assert code == CLI_EXIT_CODES["success"]
