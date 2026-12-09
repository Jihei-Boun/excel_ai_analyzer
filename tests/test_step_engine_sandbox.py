"""새 엔진의 코드 실행 상자 (core/analysis/sandbox.py). 모델은 부르지 않는다.

코드 내용은 검사하지 않고 운영체제 한도로 막으므로, 막혀야 할 일을 실제로 시켜 본다.
"""

from __future__ import annotations

import json

import datetime as dt

import pandas as pd
import pytest

from core.analysis import sandbox, step_engine

TABLES = {
    "표": pd.DataFrame(
        {
            "부서": ["가", "나", "나"],
            "값": [1, 2, 3],
            "섞임": ["x", 3, None],
            "날짜": pd.to_datetime(["2024-01-01", "2024-02-01", "2024-03-01"]),
        }
    )
}


def test_pandas_code_runs_and_keeps_index_and_types() -> None:
    out = sandbox.run_code("result = tables['표'].groupby('부서')['값'].sum().to_frame()", TABLES)
    assert out.index.name == "부서"
    assert out["값"].tolist() == [1, 5]
    assert str(out["값"].dtype) == "int64"


def test_mixed_and_date_columns_come_back_unchanged() -> None:
    out = sandbox.run_code("result = tables['표']", TABLES)
    pd.testing.assert_frame_equal(out, TABLES["표"])
    assert out["섞임"].tolist()[:2] == ["x", 3]  # 문자열 "3"이 되면 안 된다


def test_missing_result_takes_the_last_new_table() -> None:
    out = sandbox.run_code("a = tables['표'].head(1)\nb = tables['표'].tail(2)", TABLES)
    assert len(out) == 2


def test_error_reports_message_and_line() -> None:
    with pytest.raises(sandbox.CodeError) as err:
        sandbox.run_code("x = 1\nresult = tables['표']['없는 열']", TABLES)
    assert "KeyError" in str(err.value)
    assert err.value.line == 2


def test_reading_a_file_is_blocked() -> None:
    with pytest.raises(sandbox.CodeError, match="Too many open files"):
        sandbox.run_code("result = pd.DataFrame({'v': [open('/etc/hostname').read()]})", TABLES)


def test_writing_a_file_is_blocked(tmp_path) -> None:
    target = tmp_path / "out.csv"
    with pytest.raises(sandbox.CodeError):
        sandbox.run_code(f"tables['표'].to_csv({str(target)!r})\nresult = tables['표']", TABLES)
    assert not target.exists()


def test_network_is_blocked() -> None:
    with pytest.raises(sandbox.CodeError, match="Too many open files"):
        sandbox.run_code("import socket\nsocket.create_connection(('127.0.0.1', 9), timeout=1)", TABLES)


def test_starting_a_program_is_blocked() -> None:
    # os.system은 새 프로세스를 못 만들면 0이 아닌 값을 돌려준다.
    with pytest.raises(sandbox.CodeError, match="blocked"):
        sandbox.run_code("import os\nassert os.system('true') == 0, 'blocked'", TABLES)


def test_endless_loop_is_stopped() -> None:
    with pytest.raises(sandbox.CodeError, match="seconds"):
        sandbox.run_code("while True:\n    pass", TABLES, timeout=2)


def test_memory_bomb_is_stopped() -> None:
    with pytest.raises(sandbox.CodeError, match="MemoryError"):
        sandbox.run_code("x = 'a' * (8 * 1024**3)", TABLES)


@pytest.mark.parametrize(
    "value",
    [None, True, 3, 2.5, "글자", pd.Timestamp("2024-01-02 03:04"), dt.date(2024, 1, 2), pd.Timedelta(minutes=5), ("a", 1)],
)
def test_values_survive_the_round_trip(value) -> None:
    frame = pd.DataFrame({"v": pd.Series([value], dtype=object)})
    assert sandbox.decode_frame(sandbox.encode_frame(frame))["v"].tolist() == [value]


def test_engine_shows_the_failing_line_to_the_model() -> None:
    replies = iter(
        [
            '{"action": "python", "code": "x = 1\\nresult = tables[\'표\'][\'없음\']", "save_as": "t"}',
            '{"action": "answer", "table": "표", "note": "끝"}',
        ]
    )
    seen: list[str] = []

    def chat(messages):
        seen.append(messages[-1]["content"])
        return next(replies)

    res = step_engine.run("질문", TABLES, chat)
    assert res.stopped == "answered"
    assert seen[-1].startswith("Observation:\nERROR while running the code: KeyError: '없음'")
    assert "failing line 2: result = tables['표']['없음']" in seen[-1]


def test_code_text_is_not_checked() -> None:
    """막는 근거는 운영체제 한도다. 이미 올라온 모듈을 import하는 정상 코드는 돈다."""
    out = step_engine._run_python("import math\nresult = tables['표'].assign(r=math.sqrt(4))", TABLES)
    assert out["r"].tolist() == [2.0, 2.0, 2.0]


@pytest.mark.parametrize(
    "code",
    [
        "result = tables['표'].pivot_table(index='부서', values='값', aggfunc='sum')",
        "result = pd.crosstab(tables['표']['부서'], tables['표']['섞임'].astype(str))",
        "result = tables['표'].groupby('부서').agg(합=('값', 'sum'))",
        "result = tables['표'].describe()",
        "result = tables['표'].assign(r=tables['표']['값'] / tables['표']['값'].sum()).sort_values('r')",
    ],
)
def test_common_pandas_calls_work_behind_the_closed_door(code: str) -> None:
    """numpy·pandas가 처음 쓸 때 늦게 읽는 모듈도 미리 읽혀 있어야 한다 (8504 화면 확인에서 막혔던 것들)."""
    assert isinstance(sandbox.run_code(code, TABLES), pd.DataFrame)


def test_blocked_file_access_says_why() -> None:
    with pytest.raises(sandbox.CodeError) as err:
        sandbox.run_code("open('/etc/hostname')", TABLES)
    assert sandbox.CLOSED_NOTE in str(err.value)


def test_missing_result_says_so_and_names_what_the_code_made() -> None:
    """result를 비워 두면 '표가 아니다'가 아니라 비어 있다는 사실과 새 변수를 알린다."""
    with pytest.raises(sandbox.CodeError) as err:
        sandbox.run_code("등록_수 = len(tables['표'])", TABLES)
    message = str(err.value)
    assert "`result` was not set" in message
    assert "등록_수 = int" in message


def test_result_that_is_not_a_table_says_what_it_is() -> None:
    with pytest.raises(sandbox.CodeError) as err:
        sandbox.run_code("result = 4", TABLES)
    assert "`result` is of type int (4), not a DataFrame" in str(err.value)


def test_name_error_says_steps_start_fresh_and_where_a_saved_table_is() -> None:
    """앞 단계에서 저장한 표를 변수처럼 부르면, 각 단계가 새로 시작하고 그 표는 tables 안에 있다는 사실을 알린다."""
    replies = iter(
        [
            '{"action": "python", "code": "result = tables[\'표\'].head(1)", "save_as": "중간"}',
            '{"action": "python", "code": "result = 중간.head(1)", "save_as": "다음"}',
            '{"action": "answer", "table": "중간", "note": "끝"}',
        ]
    )
    seen: list[str] = []

    def chat(messages):
        seen.append(messages[-1]["content"])
        return next(replies)

    step_engine.run("질문", TABLES, chat)
    assert "NameError: name '중간' is not defined" in seen[-1]
    assert "variables from earlier steps do not exist" in seen[-1]
    assert "\"중간\" is a saved table: tables['중간']" in seen[-1]


def test_other_errors_get_no_scope_note() -> None:
    report = step_engine._error_report(sandbox.CodeError("KeyError: 'x'"), "result = 1", TABLES)
    assert "starts fresh" not in report


def test_error_shows_the_columns_of_tables_the_code_made() -> None:
    """중간 표에서 뺀 열을 찾다 실패하면, 그 순간의 중간 표와 열이 보여야 한다 (시작 표의 열만으로는 모른다)."""
    code = "part = tables['표'][['부서']]\nresult = part[['값']]"
    with pytest.raises(sandbox.CodeError) as err:
        sandbox.run_code(code, TABLES)
    assert err.value.frames == {"part": ["부서"]}
    report = step_engine._error_report(err.value, code, TABLES)
    assert "DataFrames in the code when it failed (name: columns):\n- part: ['부서']" in report


def test_error_without_local_tables_adds_nothing() -> None:
    with pytest.raises(sandbox.CodeError) as err:
        sandbox.run_code("x = 1\nresult = tables['표']['없음']", TABLES)
    assert err.value.frames == {}
    assert "DataFrames in the code" not in step_engine._error_report(err.value, "x", TABLES)


def _observations(codes: list[str]) -> list[str]:
    replies = iter([json.dumps({"action": "python", "code": c, "save_as": "t"}) for c in codes] + ['{"action": "answer", "table": "표", "note": "끝"}'])
    seen: list[str] = []

    def chat(messages):
        seen.append(messages[-1]["content"])
        return next(replies)

    step_engine.run("질문", TABLES, chat)
    return seen[1:]  # 첫 메시지는 질문


def test_same_code_failing_again_is_said_every_time() -> None:
    """같은 코드를 세 번 내면 두 번째와 세 번째 모두 '같은 코드'라고 알린다 (예전에는 한 번 건너 한 번만 알렸다)."""
    bad = "result = tables['표']['없음']"
    obs = _observations([bad, bad, bad])
    assert "same code" not in obs[0]
    assert "CHECK: this is exactly the same code as your previous step, so the error is the same as before." in obs[1]
    assert "CHECK: this is exactly the same code as your previous step, so the error is the same as before." in obs[2]


def test_same_error_from_different_code_is_said_every_time() -> None:
    obs = _observations([f"{v} = 1\nresult = tables['표']['없음']" for v in ("x", "y", "z")])
    assert "same error" not in obs[0]
    assert "This is the same error as your previous step." in obs[1]
    assert "This is the same error as your previous step." in obs[2]


def _answer_with_chart(chart: dict, tables=TABLES):
    replies = iter(
        [
            json.dumps({"action": "python", "code": "result = tables['표'].groupby('부서')['값'].sum().to_frame()", "save_as": "합"}),
            json.dumps({"action": "answer", "table": "합", "note": "끝", "chart": chart}, ensure_ascii=False),
            json.dumps({"action": "answer", "table": "합", "note": "끝"}),
        ]
    )
    seen: list[str] = []

    def chat(messages):
        seen.append(messages[-1]["content"])
        return next(replies)

    return step_engine.run("질문", tables, chat), seen


def test_chart_on_the_answer_table_is_kept() -> None:
    """차트는 답 표의 열로 그린다. 묶음 기준 index(부서)도 보여 주는 표에서는 열이다."""
    res, _ = _answer_with_chart({"type": "vertical_bar", "labels": "부서", "values": ["값"]})
    assert res.stopped == "answered"
    assert res.chart == {"type": "vertical_bar", "labels": "부서", "values": ["값"]}


def test_chart_that_cannot_be_drawn_is_dropped_and_the_answer_stays() -> None:
    """그릴 수 없는 차트 때문에 답을 막지 않는다. 차트만 빼고 그 이유를 남긴다."""
    res, seen = _answer_with_chart({"type": "line", "labels": "월", "values": ["값"]})
    assert res.stopped == "answered"
    assert len(seen) == 2  # 질문, 첫 단계 결과. 차트 때문에 다시 묻지 않았다
    assert res.chart is None
    assert "chart columns ['월'] are not in the answer table" in res.chart_problem


def test_app_answer_says_the_chart_was_not_drawn() -> None:
    replies = iter(
        [
            json.dumps({"action": "python", "code": "result = tables['표'].groupby('부서')['값'].sum().to_frame()", "save_as": "합"}),
            json.dumps({"action": "answer", "table": "합", "note": "끝", "chart": {"type": "pie", "labels": "월", "values": ["값"]}}),
        ]
    )
    table, reply, meta = step_engine.answer_for_app(TABLES["표"], "질문", lambda messages: next(replies))
    assert list(table.columns) == ["부서", "값"]
    assert "chart" not in meta and "chart_path" not in meta
    assert "차트는 그리지 못했습니다" in reply and "월" in meta["chart_problem"]


def test_app_answer_draws_the_chart(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("EXCEL_ANALYZER_CHARTS_DIR", str(tmp_path))
    replies = iter(
        [
            json.dumps({"action": "python", "code": "result = tables['표'].groupby('부서')['값'].sum().to_frame()", "save_as": "합"}),
            json.dumps({"action": "answer", "table": "합", "note": "끝", "chart": {"type": "pie", "labels": "부서", "values": ["값"]}}),
        ]
    )
    table, _, meta = step_engine.answer_for_app(TABLES["표"], "질문", lambda messages: next(replies))
    assert list(table.columns) == ["부서", "값"]
    assert meta["chart"]["type"] == "pie"
    assert meta["chart_path"].startswith(str(tmp_path))


def _sheet_file(tmp_path, name: str, frame: pd.DataFrame):
    """앱처럼 파일에서 읽은 표 (어느 파일·시트를 통째로 읽었는지 attrs에 남는다)."""
    from core.io.excel_loader import SOURCE_ATTRS_KEY

    path = tmp_path / name
    frame.to_excel(path, index=False, sheet_name="시트")
    read = frame.copy()
    read.attrs[SOURCE_ATTRS_KEY] = {"path": str(path), "sheet": "시트", "shape": list(read.shape), "columns": [str(c) for c in read.columns]}
    return read


def test_one_table_starts_with_the_read_table_and_its_raw_cells(tmp_path) -> None:
    df = _sheet_file(tmp_path, "a.xlsx", pd.DataFrame({"이름": ["가"], "값": [1]}))
    tables, notes = step_engine.start(df)
    assert list(tables) == ["표", "원본_셀"]
    assert notes == {}  # 표 하나면 설명은 지시문에 있다 (C2 전과 같은 메시지)


def test_one_table_gets_the_prompt_from_before_the_table_notes_moved() -> None:
    seen: list[list[dict[str, str]]] = []

    def chat(messages):
        seen.append(messages)
        return '{"action": "answer", "table": "표", "note": "끝"}'

    step_engine.answer_for_app(TABLES["표"], "질문", chat)
    system, first = seen[0][0]["content"], seen[0][1]["content"]
    assert system == step_engine.SYSTEM_PROMPT
    assert step_engine.ONE_TABLE in system and step_engine.SEVERAL_TABLES not in system
    assert '--- "표" ---' in first


def test_several_tables_keep_their_names_and_each_gets_its_raw_cells(tmp_path) -> None:
    a = _sheet_file(tmp_path, "a.xlsx", pd.DataFrame({"이름": ["가"], "값": [1]}))
    b = _sheet_file(tmp_path, "b.xlsx", pd.DataFrame({"이름": ["나"], "값": [2]}))
    tables, notes = step_engine.start([("a.xlsx", a), ("b.xlsx", b)])
    assert list(tables) == ["a.xlsx", "a.xlsx 원본_셀", "b.xlsx", "b.xlsx 원본_셀"]
    assert notes["b.xlsx"].startswith("file b.xlsx, sheet '시트'")
    assert notes["b.xlsx 원본_셀"].endswith('(same sheet as "b.xlsx")')


def test_first_message_says_what_each_table_is() -> None:
    seen: list[str] = []

    def chat(messages):
        seen.append(messages[0]["content"])
        seen.append(messages[-1]["content"])
        return '{"action": "answer", "table": "가", "note": "끝"}'

    step_engine.run("질문", {"가": TABLES["표"], "나": TABLES["표"]}, chat, notes={"가": "첫 표 설명"})
    assert seen.pop(0) == step_engine.SEVERAL_TABLES_PROMPT
    assert '--- "가": 첫 표 설명 ---' in seen[0]
    assert '--- "나" ---' in seen[0]


def test_app_answer_takes_several_tables() -> None:
    replies = iter(
        [
            json.dumps({"action": "python", "code": "result = pd.concat([tables['a'], tables['b']])", "save_as": "합침"}),
            json.dumps({"action": "answer", "table": "합침", "note": "끝"}),
        ]
    )
    table, _, meta = step_engine.answer_for_app([("a", TABLES["표"]), ("b", TABLES["표"])], "질문", lambda m: next(replies))
    assert len(table) == 6
    assert meta["engine_tables"][:2] == ["a", "b"]
