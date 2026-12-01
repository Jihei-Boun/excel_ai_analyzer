"""heldout9 채점 기준 자체를 확인한다 (모델은 부르지 않는다).

- 사용자가 확인한 정답 표는 전체 판정과 모든 요구사항 검사를 통과해야 한다.
- 조건 하나를 빠뜨린 오답 표는 그 요구사항에서 떨어지고, 전체 판정도 오답이어야 한다.
- 빈 답은 어떤 요구사항도 통과하면 안 된다 (부재 검사만으로 점수가 부풀지 않게).
"""

from __future__ import annotations

import pandas as pd
import pytest

from tests.benchmark import CASES_DIR
from tests.benchmark.evaluate import _eval_cells, score_requirements
from tests.benchmark.heldout9 import SHEETS, SOURCE, WRITERS, write_all
from tests.benchmark.schema import load_cases_from_file

CASES = {c.id[9:11]: c for c in load_cases_from_file(CASES_DIR / "heldout9.yaml")}
ZONES = ["가람관", "누리관", "마루관"]

RIGHT = {
    "01": pd.DataFrame({"대출 건수(건)": [9]}),
    "02": pd.DataFrame({"출원월": ["8월", "9월"], "출원 건수(건)": [4, 4]}),
    "03": pd.DataFrame({"폐지 평균 순중량(kg)": [41.75]}),
    "04": pd.DataFrame({"채식 예약 식수(식)": [527]}),
    "05": pd.DataFrame({"자료 분류": ["기술서", "정기간행물", "사내 간행물"], "기한 초과 반납(건)": [2, 4, 3]}),
    "06": pd.DataFrame({"계측 출원 중 등록 비율(%)": [44.44]}),
    "07": pd.DataFrame({"유리 순중량 합계(kg)": [105]}),
    "08": pd.DataFrame({"운영 번호": ["운영-314", "운영-318"]}),
    "09": pd.DataFrame({"연장 대출 건수(건)": [2]}),
    "10": pd.DataFrame({"운영 번호": ["운영-310", "운영-323"], "식당": ["가람관", "누리관"]}),
    "11": pd.DataFrame(
        {"발생 구역": ZONES, "9/2~15 순중량(kg)": [196, 236, 126], "9/16~25 순중량(kg)": [106, 234, 111], "차이(kg)": [-90, -2, -15]}
    ),
    "12": pd.DataFrame({"식당": ZONES, "총 배식(식)": [514, 540, 713]}),
    "14": pd.DataFrame({"출원코드": ["출원-616", "출원-619"], "발명 명칭": ["박막 제어 16", "펄스 감지 19"]}),
}

# (문항, 빠뜨린 요구사항 번호(0부터), 그 실수로 나오는 표). 값은 원본 표에서 계산한 것.
WRONG = [
    ("01", 0, pd.DataFrame({"자료 수": [6]})),  # 자료명 중복 제거
    ("02", 0, pd.DataFrame({"월": [8, 9], "건수": [12, 12]})),  # 권역 조건 없음
    ("02", 1, pd.DataFrame({"월": [8, 9], "건수": [2, 2]})),  # 등록된 행만
    ("02", 1, pd.DataFrame({"등록월": [10], "건수": [4]})),  # 등록일 기준 월
    ("03", 1, pd.DataFrame({"평균": [49.75]})),  # 총중량 평균
    ("04", 0, pd.DataFrame({"예약": [721]})),  # 집계 중 포함
    ("04", 1, pd.DataFrame({"예약 배식": [493]})),  # 예약 배식 열
    ("05", 0, pd.DataFrame({"분류": ["기술서", "정기간행물", "사내 간행물"], "건수": [6, 7, 6]})),  # 미반납·당일 반납 포함
    ("06", 1, pd.DataFrame({"비율": [66.67]})),  # 심사 중을 분모에서 뺌
    ("07", 1, pd.DataFrame({"합계": [129]})),  # 총중량 합
    ("08", 0, pd.DataFrame({"운영 번호": ["운영-320", "운영-315"]})),  # 예약 배식으로 순위
    ("08", 1, pd.DataFrame({"운영 번호": ["운영-314", "운영-318"], "현장 배식": [34, 31]})),  # 다른 열을 붙임
    ("09", 1, pd.DataFrame({"건수": [3]})),  # 반납일로 기간을 거름
    ("10", 0, pd.DataFrame({"운영 번호": ["운영-305", "운영-310", "운영-316", "운영-323"], "식당": ["누리관", "가람관", "가람관", "누리관"]})),  # 취소 포함
    ("11", 1, pd.DataFrame({"구역": ZONES + ["합계"], "앞": [196, 236, 126, 558], "뒤": [106, 234, 111, 451], "차이": [-90, -2, -15, -107]})),  # 합계 행
    ("11", 2, pd.DataFrame({"구역": ZONES, "앞": [196, 236, 126], "뒤": [106, 234, 111]})),  # 차이 없음
    ("12", 1, pd.DataFrame({"식당": ZONES, "총": [529, 561, 750]})),  # 예약자 수로 대체
    ("12", 1, pd.DataFrame({"식당": ZONES, "예약 배식": [405, 420, 562]})),  # 한쪽만
    ("12", 2, pd.DataFrame({"식당": ZONES + ["합계"], "총": [514, 540, 713, 1767]})),  # 합계 행
    ("14", 0, pd.DataFrame({"출원코드": ["출원-616", "출원-619", "출원-622"], "발명 명칭": ["박막 제어 16", "펄스 감지 19", "박막 제어 22"]})),  # 등록일 공란으로 취하 포함
    ("14", 0, pd.DataFrame({"출원코드": ["출원-604", "출원-616", "출원-619"], "발명 명칭": ["박막 제어 4", "박막 제어 16", "펄스 감지 19"]})),  # 9월 조건 없음
    ("14", 0, pd.DataFrame({"출원코드": ["출원-614", "출원-616", "출원-619"], "발명 명칭": ["정렬 보정 14", "박막 제어 16", "펄스 감지 19"]})),  # 국내 조건 없음
    ("14", 1, pd.DataFrame({"출원코드": ["출원-616", "출원-619"], "발명 명칭": ["박막 제어 16", "펄스 감지 19"], "진행 상태": ["심사 중", "심사 중"]})),  # 열 추가
]


def test_case_file_loads_and_every_dataset_has_a_writer() -> None:
    assert len(CASES) == 18
    for case in CASES.values():
        assert case.dataset in WRITERS
        assert case.expected.requirements


def test_written_tables_keep_the_values_the_user_saw(tmp_path) -> None:
    """순중량·소계·합계 칸은 수식이다. 다시 저장해도 계산값이 남아 있어야 한다."""
    write_all(tmp_path)
    for sheet, file in SHEETS.items():
        want = pd.read_excel(SOURCE, sheet_name=sheet, header=None)
        got = pd.read_excel(tmp_path / file, header=None)
        assert got.shape == want.shape
        assert got.isna().equals(want.isna()), file
        for a, b in zip(want.stack(), got.stack()):
            assert a == pytest.approx(b) if isinstance(a, float) else a == b, (file, a, b)


# 수식 칸 중 일부를 사용자가 표에서 본 값으로 직접 적어 둔다. (엑셀 행, 열) 기준.
FORMULA_VALUES = {"office_waste.xlsx": {(5, "G"): 12, (13, "G"): 277, (23, "G"): 377, (33, "G"): 355, (35, "G"): 1009}}


@pytest.mark.parametrize("file", sorted(FORMULA_VALUES))
def test_formula_cells_have_their_values(file: str, tmp_path) -> None:
    write_all(tmp_path)
    grid = pd.read_excel(tmp_path / file, header=None)
    for (row, col), want in FORMULA_VALUES[file].items():
        got = grid.iat[row - 1, ord(col) - ord("A")]
        assert got == pytest.approx(want), f"{file} {col}{row}: {got!r}, want {want}"


@pytest.mark.parametrize("num", sorted(RIGHT))
def test_confirmed_answer_passes_everything(num: str) -> None:
    case = CASES[num]
    ok, detail, _ = _eval_cells(case.expected.expected_result, RIGHT[num])
    assert ok, detail
    score = score_requirements(case.expected.requirements, RIGHT[num])
    assert score["met"] == score["checked"] == len(case.expected.requirements), score["items"]


@pytest.mark.parametrize(("num", "missed", "table"), WRONG)
def test_missing_one_condition_fails_that_requirement(num: str, missed: int, table: pd.DataFrame) -> None:
    case = CASES[num]
    assert not _eval_cells(case.expected.expected_result, table)[0]
    score = score_requirements(case.expected.requirements, table)
    assert score["items"][missed]["ok"] is False, score["items"][missed]


@pytest.mark.parametrize("num", sorted(RIGHT))
def test_empty_answer_meets_nothing(num: str) -> None:
    for empty in (None, pd.DataFrame({"x": []})):
        assert score_requirements(CASES[num].expected.requirements, empty)["met"] == 0


def test_ask_back_and_missing_data_cases_are_left_to_a_person() -> None:
    for num in ("13", "15", "16", "17", "18"):
        case = CASES[num]
        assert case.expected.manual_grade and case.expected.expect_safe_failure
        assert score_requirements(case.expected.requirements, None)["checked"] == 0
