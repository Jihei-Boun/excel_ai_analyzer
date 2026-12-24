"""새 엔진: LLM이 표를 보면서 한 단계씩 일한다. 앱의 분석 질문은 이 엔진이 답한다.

한 번에 계획을 다 쓰는 대신, 모델이 매 단계 하나의 행동을 고르고
코드가 실행해 중간 표를 돌려준다. 모델은 그 결과를 보고 다음 단계를 정한다.

행동 (JSON 한 개):
  {"action": "look", "table": "<이름>", "rows": "all" | N}
  {"action": "python", "code": "...", "save_as": "<새 표 이름>", "why": "..."}
      code 안에서 tables[...] 로 표를 읽고, 마지막에 result 에 DataFrame 을 넣는다.
  {"action": "answer", "table": "<이름>", "note": "..."}
  {"action": "ask", "message": "..."}   되묻기·자료 없음: 표 없이 사용자에게 할 말만 돌려준다.
  {"action": "edit", "why": "...", "code": "..."}   통합문서 사본 고치기 (transform일 때만, EDIT_PROMPT)

코드가 하는 일은 실행과 사실 확인(행 수 변화, 빈 결과, 오류)을 알려 주는 것뿐이다.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import re
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd

from core import deadline
from core.analysis import sandbox
from core.constants import OLLAMA_NUM_CTX, OLLAMA_NUM_PREDICT
from core.display import chart_draw
from core.io.excel_loader import SOURCE_ATTRS_KEY

MAX_STEPS = 24
PREVIEW_ROWS = 40

_PROMPT = """You are a careful spreadsheet analyst. You answer the user's question about Excel tables
by working step by step with pandas, the way a person works in Excel: look, transform, check, continue.

Each turn you reply with exactly ONE JSON object, one of:
{"action": "look", "table": "<name>", "rows": "all"}
{"action": "python", "why": "<what this step does>", "code": "<python>", "save_as": "<new table name>"}
{"action": "answer", "table": "<name of the final table>", "note": "<one or two sentences for the user>",
 "chart": {"type": "vertical_bar|horizontal_bar|line|pie|scatter", "labels": "<column>", "values": ["<column>"]}}
Add "chart" only when the user asks for a chart. It is drawn from the final table: "labels" names each bar,
point or slice; "values" are the number columns.
{"action": "ask", "message": "<to the user: what is unclear or missing, and what you need to answer>"}
Use "ask" instead of answering when the question can be read in more than one materially different way,
or when the data it needs is not in the tables. Do not guess and do not answer from made-up data.

Rules for python steps:
- `tables` is a dict of DataFrames; `pd` and `np` are available. Do not import anything.
- Read inputs from `tables[...]`. Put the step's output DataFrame in a variable named `result`.
- Keep each step small: one idea per step. Build helper tables when useful.
- Never type numbers from the table into the code; compute them from the data.
- You will see the step's output (or the error). Check it before moving on. If it is wrong, fix it.

<<TABLES>>

The final table must contain exactly what the question asks for, in the requested layout and order.
Leave out rows and columns the question did not ask for. Answer in the user's language."""

# 표 하나일 때는 C2(25706d3) 전과 글자 하나까지 같은 지시문을 쓴다. C2가 표 설명을 첫 메시지로 옮긴 뒤
# 같은 29문항에서 경고 없는 오답이 5 -> 8로 늘었다 (12-08 밤 같은 시간대 비교). 그 옮김은 표 이름이
# 바뀌는 여러 파일·시트에만 필요하므로 거기서만 쓴다.
ONE_TABLE = """Tables you start with:
- "표": the sheet as the app read it (header guessed by the app; it may be wrong).
- "원본_셀": the raw sheet cells with no header (row 0 = first sheet row). Use it when the header,
  merged cells, subtotal/total rows or notes need your own judgment."""
SEVERAL_TABLES = "The first message lists the tables you start with and says what each one is."
SYSTEM_PROMPT = _PROMPT.replace("<<TABLES>>", ONE_TABLE)
SEVERAL_TABLES_PROMPT = _PROMPT.replace("<<TABLES>>", SEVERAL_TABLES)

# 사본을 고칠 수 있을 때(transform)만 덧붙인다. 분석 질문의 지시문은 그대로다.
# 행동이 무엇을 하는지, 무엇을 돌려받는지만 적는다 (2단계 설계 3.1~3.3).
_EDIT = """

This request may ask you to change the workbook. One more action does that:
{"action": "edit", "why": "<what this step changes>", "code": "<python>"}
- It runs the code on a copy of the source workbook. The source file is never changed.
- In the code, `book` is the copy as an openpyxl Workbook with the source's sheet names; `tables`, `pd`
  and `np` are available too. Rows and columns are numbered from 1 as in Excel; in a raw cell table,
  row 0 is sheet row 1 and column 0 is column A.
- Edits build on the same copy, one after another. insert_rows, delete_rows, insert_cols and
  delete_cols move formula references and merged ranges the way Excel does.
- After each edit you see what now differs from the original, computed by the app: cells, rows and
  columns, merges, sheets, recalculated formula values and new formula errors.
- The copy can take values, formulas, rows, columns, merges and sheets. Charts, images, conditional
  formatting, data validation, macros and formatting (font, fill, border) cannot be changed or added;
  an edit that does so is not kept.
- {"action": "answer", "note": "..."} ends with the edited copy as the result.
  With "table" as well, that table is also added to the copy as a new sheet named after it."""
EDIT_PROMPT = SEVERAL_TABLES_PROMPT + _EDIT



CODE_ERROR = "ERROR while running the code:"  # 코드가 실패한 단계의 관찰은 이 말로 시작한다


@dataclass
class Step:
    action: str
    detail: dict[str, Any]
    observation: str
    seconds: float


@dataclass
class RunResult:
    answer: pd.DataFrame | None
    note: str
    steps: list[Step] = field(default_factory=list)
    stopped: str = ""
    chart: dict[str, Any] | None = None  # 모델이 답과 함께 고른 차트 (답 표의 열로 그린다)
    chart_problem: str | None = None  # 차트를 그릴 수 없었던 이유. 답은 그대로 낸다.
    book: bytes | None = None  # 고친 사본 (받아들인 edit가 있을 때만)
    changes: Any = None  # 원본과 고친 사본의 차이 (core.editing.changes.Changes)


def shown_table(df: pd.DataFrame) -> pd.DataFrame:
    """사용자에게 보여 줄 모양. 묶음 기준처럼 이름 붙은 index는 열로 꺼낸다. 이름 없는 index는 행 번호일 뿐이다."""
    named = any(name is not None for name in df.index.names)
    return df.reset_index(drop=not named)


# 표가 여러 개면 표마다 무엇인지 첫 메시지에 적는다 (SEVERAL_TABLES_PROMPT). 표 하나면 지시문(SYSTEM_PROMPT)에 있다.
READ_NOTE = "the sheet as the app read it (header guessed by the app; it may be wrong)"
RAW_NOTE = (
    "the raw sheet cells with no header (row 0 = first sheet row). Use it when the header, "
    "merged cells, subtotal/total rows or notes need your own judgment"
)

Source = pd.DataFrame | list[tuple[str, pd.DataFrame]]


def _raw_cells(df: pd.DataFrame) -> tuple[pd.DataFrame | None, str]:
    """df가 어느 시트를 통째로 읽은 표이면 그 시트의 원래 칸과 '파일, 시트' 설명을 돌려준다.

    원래 칸은 df가 그 시트를 통째로 읽은 표일 때만 준다. 필터로 줄였거나 여러 파일을
    합친 표에 시트 전체를 같이 주면 둘이 서로 다른 데이터가 된다.
    """
    source = df.attrs.get(SOURCE_ATTRS_KEY)
    if not isinstance(source, dict):
        return None, ""
    where = f"file {Path(str(source.get('path'))).name}, sheet {source.get('sheet')!r}"
    if list(df.shape) != source.get("shape") or [str(c) for c in df.columns] != source.get("columns"):
        return None, where
    try:
        return pd.read_excel(source["path"], sheet_name=source["sheet"], header=None), where
    except Exception:  # noqa: BLE001 — 파일이 지워졌거나 못 읽으면 앱이 읽은 표만 준다
        return None, where


def start(source: Source) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """엔진이 처음 받는 표와 그 설명.

    표 하나면 앱이 읽은 표("표")와, 가능하면 그 시트의 원래 칸("원본_셀"). 설명은 지시문에 있으므로 비워 둔다.
    표가 여러 개(파일 여러 개·시트 여러 개)면 표마다 받은 이름 그대로, 원래 칸은 "<이름> 원본_셀".
    """
    named = [("표", source)] if isinstance(source, pd.DataFrame) else list(source)
    single = isinstance(source, pd.DataFrame)
    tables: dict[str, pd.DataFrame] = {}
    notes: dict[str, str] = {}
    for name, df in named:
        raw, where = _raw_cells(df)
        tables[name] = df
        notes[name] = f"{where}: {READ_NOTE}" if where else READ_NOTE
        if raw is not None:
            raw_name = "원본_셀" if single else f"{name} 원본_셀"
            tables[raw_name] = raw
            notes[raw_name] = f"{RAW_NOTE} (same sheet as \"{name}\")"
    return tables, ({} if single else notes)


def starting_tables(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """start(df)의 표만 (설명 없이 표만 쓰는 곳용)."""
    return start(df)[0]


def _column_names(df: pd.DataFrame) -> list[Any]:
    """열 이름을 원래 자료형 그대로 돌려준다. 숫자 열 3을 '3'으로 보여주면 모델이 tables[...]['3']으로 찾다 실패한다."""
    return [c.item() if isinstance(c, np.generic) else c for c in df.columns]


def _preview(df: pd.DataFrame, rows: int | str = PREVIEW_ROWS) -> str:
    shown = df if rows == "all" or len(df) <= int(rows) else df.head(int(rows))
    with pd.option_context("display.max_columns", 60, "display.width", 250, "display.max_colwidth", 40):
        text = shown.to_string()
    more = "" if len(shown) == len(df) else f"\n... ({len(df) - len(shown)} more rows)"
    return f"shape={df.shape}\ncolumns={_column_names(df)}\n{text}{more}"


def _run_python(code: str, tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    # 운영체제 한도가 걸린 별도 프로세스에서 실행한다 (core/analysis/sandbox.py).
    # 요청에 마감이 있으면 남은 시간보다 오래 기다리지 않는다.
    return sandbox.run_code(code, tables, timeout=math.ceil(deadline.cap(sandbox.TIMEOUT_SECONDS)))


def _run_edit(code: str, tables: dict[str, pd.DataFrame], book: bytes) -> tuple[bytes, list[dict[str, Any]]]:
    return sandbox.run_edit(code, tables, book, timeout=math.ceil(deadline.cap(sandbox.TIMEOUT_SECONDS)))


class _Copy:
    """transform의 사본. edit마다 원본과 비교해 차이를 사실로 만든다 (core.editing.changes)."""

    def __init__(self, original: bytes) -> None:
        self.original = original
        self.book = original
        self.moves: list[dict[str, Any]] = []
        self.changes: Any = None
        self.edits = 0
        self._original_values: bytes | None = None
        self._recalculated_original = False

    def _recalculate(self, data: bytes) -> bytes | None:
        from core.editing import recalc

        return recalc.recalculate(data, timeout=math.ceil(deadline.cap(recalc.TIMEOUT_SECONDS)))

    def apply(self, edited: bytes, moves: list[dict[str, Any]]) -> str:
        from core.editing.changes import compare, describe

        if not self._recalculated_original:
            self._original_values = self._recalculate(self.original)
            self._recalculated_original = True
        all_moves = self.moves + moves
        values = self._recalculate(edited) if self._original_values is not None else None
        changes = compare(
            self.original, edited, all_moves, original_values=self._original_values, edited_values=values
        )
        text = describe(changes)
        if changes.problems:
            # 막는 사실이 있으면 이 edit를 사본에 남기지 않는다. 무엇이 어긋났는지만 알린다.
            return text + "\nThis edit was not kept: the copy is as it was before this step."
        self.book, self.moves, self.changes = edited, all_moves, changes
        self.edits += 1
        return text


def _error_report(exc: Exception, code: str, tables: dict[str, pd.DataFrame]) -> str:
    """오류와 함께 실패한 코드 줄, 그 시점 표들의 열 이름을 돌려준다."""
    if isinstance(exc, sandbox.CodeError):  # 이미 "KeyError: '열'" 형태로 와 있다
        message = str(exc)
    else:
        message = traceback.format_exception_only(type(exc), exc)[-1].strip()
    line_no = getattr(exc, "line", None)  # 작업용 프로세스가 알려 준 줄 번호
    lines = code.splitlines()
    where = ""
    if line_no and 0 < line_no <= len(lines):
        where = f"\nfailing line {line_no}: {lines[line_no - 1].strip()}"
    cols = "\n".join(f'- "{name}": {_column_names(df)}' for name, df in tables.items())
    scope = ""
    missing = re.search(r"NameError: name '([^']+)' is not defined", message)
    if missing:
        # 사실만 알린다: 각 단계는 새로 시작하고, 저장한 표는 tables 안에만 있다.
        scope = "\nEach step starts fresh with only `tables`, `pd` and `np`; variables from earlier steps do not exist."
        if missing.group(1) in tables:
            scope += f" \"{missing.group(1)}\" is a saved table: tables[{missing.group(1)!r}]."
    local = getattr(exc, "frames", None) or {}
    made = "".join(f'\n- {name}: {columns}' for name, columns in local.items())
    if made:
        made = "\nDataFrames in the code when it failed (name: columns):" + made
    return f"{CODE_ERROR} {message}{where}{scope}{made}\nColumns of the tables you can use:\n{cols}"


class ReplyCutOff(Exception):
    """모델의 답이 길이 한도에서 끊겼다. text는 끊기기 전까지의 글이다."""

    def __init__(self, text: str) -> None:
        super().__init__(f"the reply was cut off at the length limit of {OLLAMA_NUM_PREDICT} tokens")
        self.text = text


def _parse_action(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            raise ValueError("no JSON object in reply")
        data = json.loads(match.group(0))
    if not isinstance(data, dict) or "action" not in data:
        raise ValueError("reply must be a JSON object with an `action`")
    return data


def run(
    question: str,
    tables: dict[str, pd.DataFrame],
    chat: Callable[[list[dict[str, str]]], str],
    *,
    max_steps: int = MAX_STEPS,
    on_step: Callable[[Step], None] | None = None,
    notes: dict[str, str] | None = None,
    book: bytes | None = None,
) -> RunResult:
    """book(원본 통합문서 바이트)을 주면 edit 행동으로 그 사본을 고칠 수 있다 (transform)."""
    tables = dict(tables)
    copy = _Copy(book) if book is not None else None
    notes = notes or {}  # 설명이 있으면 표 목록은 첫 메시지에, 없으면 지시문에 (표 하나: "표", "원본_셀")
    intro = [f"Question: {question}", "", "Starting tables:"]
    for name, df in tables.items():
        intro.append(f'--- "{name}": {notes[name]} ---' if notes.get(name) else f'--- "{name}" ---')
        intro.append(_preview(df, "all" if len(df) <= 60 else PREVIEW_ROWS))
    system = EDIT_PROMPT if copy else (SEVERAL_TABLES_PROMPT if notes else SYSTEM_PROMPT)
    if copy and not notes:
        raise ValueError("editing needs the tables described in the first message (notes)")
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(intro)},
    ]
    steps: list[Step] = []
    last_error = ""
    last_code = None
    for _ in range(max_steps):
        t0 = time.time()
        if deadline.expired():
            return RunResult(None, "", steps, "time limit")
        try:
            reply = chat(messages)
        except deadline.DeadlineExceeded:
            return RunResult(None, "", steps, "time limit")
        except ReplyCutOff as exc:
            # 끊긴 글은 앞부분만 남긴다. 되풀이한 글을 다 넣으면 다음 답이 쓸 자리가 줄어든다.
            obs = f"ERROR: {exc}, so nothing was run."
            steps.append(Step("invalid", {"raw": exc.text[:500]}, obs, time.time() - t0))
            messages.append({"role": "assistant", "content": exc.text[:500]})
            messages.append({"role": "user", "content": obs})
            continue
        messages.append({"role": "assistant", "content": reply})
        try:
            act = _parse_action(reply)
        except Exception as exc:  # noqa: BLE001
            obs = f"ERROR: {exc}. Reply with one JSON object."
            steps.append(Step("invalid", {"raw": reply[:500]}, obs, time.time() - t0))
            messages.append({"role": "user", "content": obs})
            continue

        kind = str(act.get("action"))
        if kind == "ask":
            # 되묻기·자료 없음: 표 없이 사용자에게 할 말만 돌려준다. 맞는지는 사람이 판정한다.
            steps.append(Step(kind, act, "final", time.time() - t0))
            if on_step:
                on_step(steps[-1])
            return RunResult(None, str(act.get("message") or ""), steps, "asked")
        if kind == "answer" and copy and copy.edits and not act.get("table"):
            # 고친 사본이 답이다. 사용자에게 보이는 변경 목록은 코드가 계산한 것이다.
            steps.append(Step(kind, act, "final", time.time() - t0))
            return RunResult(None, str(act.get("note") or ""), steps, "edited", book=copy.book, changes=copy.changes)
        if kind == "answer":
            name = str(act.get("table"))
            if copy and not act.get("table") and not copy.edits:
                obs = "ERROR: no table was named and the copy has no edit."
                steps.append(Step(kind, act, obs, time.time() - t0))
                messages.append({"role": "user", "content": obs})
                continue
            if name not in tables:
                obs = f"ERROR: no table named {name!r}. Tables: {list(tables)}"
                steps.append(Step(kind, act, obs, time.time() - t0))
                messages.append({"role": "user", "content": obs})
                continue
            chart = act.get("chart") or None
            # 그릴 수 없는 차트는 빼고 답은 그대로 낸다 (확인 실패는 경고와 함께 물러난다).
            # 모델에게 되돌리면 요청하지 않은 차트 때문에 답 대신 사용자에게 차트를 되물었다 (12-07 측정, 6문항).
            problem = chart_draw.check(chart, shown_table(tables[name])) if chart else None
            steps.append(Step(kind, act, "final", time.time() - t0))
            note = str(act.get("note") or "")
            edited = {"book": copy.book, "changes": copy.changes} if copy and copy.edits else {}
            if problem:
                return RunResult(tables[name], note, steps, "answered", None, problem, **edited)
            return RunResult(tables[name], note, steps, "answered", chart, **edited)

        if kind == "look":
            name = str(act.get("table"))
            obs = _preview(tables[name], act.get("rows") or "all") if name in tables else (
                f"ERROR: no table named {name!r}. Tables: {list(tables)}"
            )
        elif kind == "python":
            name = str(act.get("save_as") or f"step{len(steps) + 1}")
            code = str(act.get("code") or "")
            repeated = code == last_code
            last_code = code
            try:
                out = _run_python(code, tables)
                tables[name] = out
                checks = []
                if out.empty:
                    checks.append("CHECK: the result is empty.")
                if out.columns.duplicated().any():
                    checks.append("CHECK: duplicate column names.")
                if repeated:
                    # 사실만 알린다: 같은 코드는 같은 결과를 낸다. 다음에 무엇을 할지는 모델이 정한다.
                    checks.append("CHECK: this is exactly the same code as your previous step, so the result is the same as before.")
                obs = f'saved as "{name}"\n' + _preview(out) + ("\n" + "\n".join(checks) if checks else "")
                last_error = ""
            except deadline.DeadlineExceeded:
                return RunResult(None, "", steps, "time limit")
            except Exception as exc:  # noqa: BLE001
                report = _error_report(exc, code, tables)
                obs = report
                if repeated:
                    # 성공했을 때와 같은 사실: 같은 코드는 같은 오류를 낸다.
                    obs += "\nCHECK: this is exactly the same code as your previous step, so the error is the same as before."
                elif report == last_error:
                    obs += "\nThis is the same error as your previous step. Do not repeat that code; inspect the data (look) or take a different approach."
                # 알림을 붙이기 전 보고와 비교한다. 붙인 뒤의 문장과 비교하면 같은 오류가 한 번 건너 한 번만 잡힌다.
                last_error = report
        elif kind == "edit" and copy:
            code = str(act.get("code") or "")
            try:
                edited, moves = _run_edit(code, tables, copy.book)
                obs = copy.apply(edited, moves)
            except deadline.DeadlineExceeded:
                return RunResult(None, "", steps, "time limit")
            except Exception as exc:  # noqa: BLE001
                obs = _error_report(exc, code, tables) + "\nThe copy is as it was before this step."
        else:
            obs = f"ERROR: unknown action {kind!r}."
        steps.append(Step(kind, act, obs, time.time() - t0))
        if on_step:
            on_step(steps[-1])
        messages.append({"role": "user", "content": "Observation:\n" + obs})
    return RunResult(None, "", steps, "step limit")


def ollama_chat(model: str, base_url: str = "http://localhost:11434", timeout: int = 600, think: bool | None = None):
    import requests

    def _chat(messages: list[dict[str, str]]) -> str:
        payload = {
            "model": model,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0, "num_ctx": OLLAMA_NUM_CTX, "num_predict": OLLAMA_NUM_PREDICT},
            "messages": messages,
        }
        if think is not None:  # None이면 모델 기본값(qwen3는 켜짐)
            payload["think"] = think
        try:
            resp = requests.post(f"{base_url}/api/chat", json=payload, timeout=deadline.cap(timeout))
        except requests.Timeout as exc:
            if deadline.expired():  # 요청의 마감 때문에 끊었다 (모델 한 번의 한도가 아니라)
                raise deadline.DeadlineExceeded("the request's time limit was reached") from exc
            raise
        resp.raise_for_status()
        data = resp.json()
        content = str(data["message"]["content"] or "")
        if data.get("done_reason") == "length":
            raise ReplyCutOff(content)
        return content

    return _chat


def changed_cells(changes: Any) -> pd.DataFrame:
    """코드가 계산한 바뀐 칸 목록 (사용자에게 보이는 결과 표)."""
    columns = ["sheet", "cell", "before", "after", "value"]
    return pd.DataFrame([{key: item.get(key) for key in columns} for item in changes.cells], columns=columns)


NOT_FOUND_REPLY = "단계 한도 안에 답을 찾지 못했습니다. 질문을 더 구체적으로 바꿔 다시 물어봐 주세요."
TIME_LIMIT_REPLY = "시간 제한 안에 답을 내지 못했습니다. 질문을 나누거나 시간 제한을 늘려 다시 시도해 주세요."


def answer_for_app(
    source: Source,
    question: str,
    chat: Callable[[list[dict[str, str]]], str],
    *,
    book: bytes | None = None,
) -> tuple[pd.DataFrame | None, str, dict[str, Any]]:
    """표 하나(DataFrame) 또는 여러 개([(이름, DataFrame)])에 대한 질문에 답한다. (결과 표, 답변 문장, meta).

    book(원본 통합문서 바이트)을 주면 모델이 그 사본을 고칠 수 있다. 고쳤으면 meta["edited_book"]에
    사본 바이트, meta["changes"]에 코드가 계산한 차이가 있고, 결과 표는 바뀐 칸 목록이다."""
    tables, notes = start(source)
    if book is not None and not notes:  # edit 지시문은 표 설명이 첫 메시지에 있는 쪽에 붙는다
        name = next(iter(tables))
        notes = {key: (RAW_NOTE + f' (same sheet as "{name}")' if key != name else READ_NOTE) for key in tables}
    res = run(question, tables, chat, notes=notes, book=book)
    code = "\n\n".join(
        f"# {s.detail.get('why') or s.detail.get('save_as') or ''}\n{s.detail.get('code')}".strip()
        for s in res.steps
        if s.action == "python" and s.detail.get("code")
    )
    meta: dict[str, Any] = {
        "engine": "step",
        "engine_stopped": res.stopped,
        "engine_steps": len(res.steps),
        # 코드가 실패한 단계 수. 오류 관찰만 바꾸는 수정은 이 값이 0인 문항의 결과를 바꿀 수 없다.
        "engine_code_errors": sum(s.action == "python" and s.observation.startswith(CODE_ERROR) for s in res.steps),
        "engine_tables": list(tables),
    }
    if code:
        meta["code"] = code
    edit_code = "\n\n".join(
        f"# {s.detail.get('why') or ''}\n{s.detail.get('code')}".strip()
        for s in res.steps
        if s.action == "edit" and s.detail.get("code")
    )
    if edit_code:
        meta["edit_code"] = edit_code
    if res.book is not None:
        meta["edited_book"] = res.book
        meta["changes"] = res.changes.to_dict()
    if res.stopped == "edited":
        return changed_cells(res.changes), res.note or "통합문서 사본을 고쳤습니다.", meta
    if res.stopped == "answered" and res.answer is not None:
        table = shown_table(res.answer)
        reply = res.note or "분석 결과입니다."
        meta["answer_table"] = str(res.steps[-1].detail.get("table"))  # 모델이 붙인 답 표 이름 (변환 결과 시트 이름에 쓴다)
        problem = res.chart_problem
        if res.chart:
            meta["chart"] = res.chart
            path = chart_draw.draw(res.chart, table, title=question)
            if path:
                meta["chart_path"] = path
            else:
                problem = "drawing failed"
        if problem:
            meta["chart_problem"] = problem
            reply += f"\n\n(차트는 그리지 못했습니다: {problem})"
        return table, reply, meta
    if res.stopped == "asked":
        return None, res.note, meta
    if res.stopped == "time limit":
        return None, TIME_LIMIT_REPLY, meta
    return None, NOT_FOUND_REPLY, meta
