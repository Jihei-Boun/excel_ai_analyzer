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
from core.application.transform import change_warnings, sheet_title, transform_excel
from core.editing import recalc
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


def test_edit_changes_the_copy_and_lists_the_changed_cells(tmp_path: Path, fake_model) -> None:
    edit = {"action": "edit", "why": "나의 점수", "code": "book['명단']['C4'] = 95"}
    seen = fake_model([edit, {"action": "answer", "note": "나의 점수를 바꿨습니다."}])
    source = _book(tmp_path / "명단.xlsx")
    before = _sha(source)
    response = transform_excel(_request(source, _out(tmp_path), "나의 점수를 95로 고쳐줘"))

    assert response["status"] == "success", response
    assert _sha(source) == before
    assert "new_sheet" not in response["data"]
    copy = load_workbook([a for a in response["artifacts"] if a["kind"] == "workbook"][0]["path"])
    assert copy.sheetnames == ["명단", "메모"]
    assert copy["명단"]["C4"].value == 95
    assert copy["명단"]["A1"].font.bold is True
    assert response["data"]["preview_records"] == [{"sheet": "명단", "cell": "C4", "before": 90, "after": 95, "value": None}]
    # 계약 1.0 그대로, 코드가 계산한 차이를 data.changes로 더 준다 (막는 사실 목록 같은 내부 칸은 빠진다).
    assert response["contract_version"] == "1.0"
    changes = response["data"]["changes"]
    assert changes["count"] == 1 and changes["truncated"] is False
    assert changes["cells"] == [{"sheet": "명단", "cell": "C4", "before": 90, "after": 95}]
    assert changes["merges_removed"] == [] and changes["rows_and_columns"] == []
    assert "problems" not in changes and "style_changes" not in changes
    json.dumps(response)
    # 이 파일에는 수식이 없다.
    assert "formula_values_not_stored" not in [w["code"] for w in response["warnings"]]
    # 모델은 edit 뒤에 코드가 계산한 차이를 본다.
    assert "명단!C4: 90 -> 95" in seen[-1][-1]["content"]
    assert "action\": \"edit\"" in seen[0][0]["content"] or '"action": "edit"' in seen[0][0]["content"]


def test_edit_response_says_when_the_copy_was_not_recalculated(
    tmp_path: Path, fake_model, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recalc, "recalculate", lambda *_a, **_k: None)  # LibreOffice가 없는 환경
    edit = {"action": "edit", "code": "book['명단']['C4'] = 95"}
    fake_model([edit, {"action": "answer", "note": "고쳤습니다."}])
    response = transform_excel(_request(_book(tmp_path / "명단.xlsx"), _out(tmp_path), "나의 점수를 95로"))
    assert response["status"] == "success", response
    assert response["data"]["changes"]["recalculated"] is False
    assert "recalc_unavailable" in [w["code"] for w in response["warnings"]]


def test_copy_with_formulas_warns_that_their_values_are_not_stored(tmp_path: Path, fake_model) -> None:
    """openpyxl로 저장한 사본은 수식 칸의 값을 남기지 않는다. 새 시트만 붙여도 원래 수식이 그렇다."""
    source = _book(tmp_path / "명단.xlsx")
    book = load_workbook(source)
    book["명단"]["C6"] = "=SUM(C3:C5)"
    book.save(source)
    fake_model([PICK, {"action": "answer", "table": "영업 명단", "note": "뽑았습니다."}])
    response = transform_excel(_request(source, _out(tmp_path)))
    assert response["status"] == "success", response
    assert "changes" not in response["data"]  # 편집이 없으면 차이도 없다
    assert "formula_values_not_stored" in [w["code"] for w in response["warnings"]]


def test_truncated_change_list_is_a_warning() -> None:
    codes = [w.code for w in change_warnings({"recalculated": True, "truncated": True, "count": 250, "cells": [{}] * 200})]
    assert codes == ["changes_truncated"]
    assert change_warnings({"recalculated": True, "truncated": False}) == []


def test_edit_that_adds_a_chart_is_not_kept(tmp_path: Path, fake_model) -> None:
    chart = {
        "action": "edit",
        "code": "from openpyxl.chart import BarChart, Reference\nws = book['명단']\nc = BarChart()\n"
        "c.add_data(Reference(ws, min_col=3, min_row=2, max_row=5))\nws.add_chart(c, 'E2')",
    }
    seen = fake_model([chart, {"action": "ask", "message": "차트는 넣을 수 없습니다."}])
    out = _out(tmp_path)
    response = transform_excel(_request(_book(tmp_path / "명단.xlsx"), out, "차트 넣어줘"))
    assert "This edit was not kept" in seen[-1][-1]["content"]
    assert response["status"] == "cannot_plan"
    assert list(out.iterdir()) == []


def test_answer_without_table_or_edit_is_refused(tmp_path: Path, fake_model) -> None:
    seen = fake_model([{"action": "answer", "note": "했습니다."}, {"action": "ask", "message": "무엇을 바꿀까요?"}])
    transform_excel(_request(_book(tmp_path / "명단.xlsx"), _out(tmp_path), "바꿔줘"))
    assert seen[-1][-1]["content"] == "ERROR: no table was named and the copy has no edit."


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
