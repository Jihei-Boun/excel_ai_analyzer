"""heldout8 채점 기준 자체를 확인한다 (모델은 부르지 않는다).

- 사용자가 확인한 정답 표는 전체 판정과 모든 요구사항 검사를 통과해야 한다.
- 조건 하나를 빠뜨린 오답 표는 그 요구사항에서 떨어지고, 전체 판정도 오답이어야 한다.
- 빈 답은 어떤 요구사항도 통과하면 안 된다 (부재 검사만으로 점수가 부풀지 않게).
"""

from __future__ import annotations

import pandas as pd
import pytest

from tests.benchmark import CASES_DIR
from tests.benchmark.evaluate import _eval_cells, score_requirements
from tests.benchmark.heldout8 import SHEETS, SOURCE, WRITERS, write_all
from tests.benchmark.schema import load_cases_from_file

CASES = {c.id[9:11]: c for c in load_cases_from_file(CASES_DIR / "heldout8.yaml")}

RIGHT = {
    "01": pd.DataFrame({"처리 중 건수(건)": [3]}),
    "02": pd.DataFrame({"운행 번호": ["운행-424", "운행-414", "운행-404"], "운행 거리(km)": [135, 134, 133]}),
    "03": pd.DataFrame({"동": ["새온동"], "2월 전력 사용량(kWh)": [1602]}),
    "04": pd.DataFrame({"교육 접수번호": ["교육-905", "교육-917"]}),
    "05": pd.DataFrame(
        {
            "정산 번호": [f"출장-{n}" for n in (801, 804, 807, 810, 813, 816, 819, 822)],
            "출장지": ["원주", "청주", "창원", "전주", "원주", "청주", "창원", "전주"],
        }
    ),
    "06": pd.DataFrame({"주유 확인 건수(건)": [13]}),
    "07": pd.DataFrame({"계량 지점 수(곳)": [4]}),
    "08": pd.DataFrame({"90점 이상 기록(건)": [5]}),
    "09": pd.DataFrame({"조직": ["사업운영", "현장지원", "기술기획"], "건수(건)": [3, 2, 1], "청구 금액(천원)": [508, 424, 229]}),
    "10": pd.DataFrame({"차량 코드": ["공용-52", "공용-51", "공용-53"], "운행 건수(건)": [2, 2, 2], "총 운행 거리(km)": [256, 206, 156]}),
    "11": pd.DataFrame(
        {
            "동": ["새온동", "다솔동", "라온동"],
            "1분기(kWh)": [2002, 3045, 2754],
            "2분기(kWh)": [2643, 2427, 2000],
            "차이(kWh)": [641, -618, -754],
            "증감률": ["32.02%", "-20.30%", "-27.38%"],
        }
    ),
    "12": pd.DataFrame({"교육 과정": ["연구윤리", "정보보호", "작업안전"], "이수 기록(건)": [7, 2, 1], "이수 인원(명)": [4, 1, 1]}),
}

# (문항, 빠뜨린 요구사항 번호(0부터), 그 실수로 나오는 표). 값은 원본 표에서 계산한 것.
WRONG = [
    ("01", 1, pd.DataFrame({"건수": [24]})),  # 상태 조건 없음
    ("02", 0, pd.DataFrame({"운행 번호": ["운행-424", "운행-421", "운행-418"], "복귀(km)": [29825, 29544, 29386]})),  # 누적 거리로 순위
    ("03", 0, pd.DataFrame({"2월": [5634]})),  # 전체 합계 행
    ("04", 0, pd.DataFrame({"교육 접수번호": ["교육-905", "교육-911", "교육-917", "교육-923"]})),  # 과정 조건 없음
    ("06", 0, pd.DataFrame({"건수": [19]})),  # 주유량 0 포함
    ("06", 1, pd.DataFrame({"건수": [18]})),  # 빈칸 포함
    ("07", 0, pd.DataFrame({"곳": [5]})),  # 전체 합계 행 포함
    ("09", 0, pd.DataFrame({"조직": ["사업운영", "현장지원", "기술기획"], "건수": [6, 4, 3], "금액": [1209, 857, 565]})),  # 4월 포함
    ("09", 2, pd.DataFrame({"조직": ["사업운영", "현장지원", "기술기획"], "건수": [4, 3, 3], "금액": [571, 559, 385]})),  # 숙박 0 포함
    ("09", 4, pd.DataFrame({"조직": ["사업운영", "현장지원", "기술기획"], "건수": [3, 2, 1], "숙박비": [271, 247, 103]})),  # 숙박비만 합
    ("10", 1, pd.DataFrame({"차량": ["공용-51", "공용-52", "공용-53"], "건수": [5, 3, 3], "거리": [485, 366, 216]})),  # 목적 조건 없음
    ("10", 3, pd.DataFrame({"차량": ["공용-53", "공용-52", "공용-51"], "건수": [2, 2, 2], "거리": [57666, 48786, 38396]})),  # 누적값 합
    ("11", 0, pd.DataFrame({"동": ["다솔동", "새온동", "라온동"], "1분기": [6131, 6078, 5965], "2분기": [7014, 6370, 5602]})),  # 용도 조건 없음
    ("12", 0, pd.DataFrame({"과정": ["연구윤리", "작업안전", "정보보호"], "건수": [8, 2, 2], "인원": [4, 1, 1]})),  # 날짜 조건 없음
    ("12", 1, pd.DataFrame({"과정": ["연구윤리", "정보보호", "작업안전"], "건수": [7, 5, 1], "인원": [4, 3, 1]})),  # 온라인 조건 없음
    ("12", 4, pd.DataFrame({"과정": ["연구윤리", "정보보호", "작업안전"], "건수": [7, 2, 1], "인원": [7, 2, 1]})),  # 중복 제거 안 함
]


def test_case_file_loads_and_every_dataset_has_a_writer() -> None:
    assert len(CASES) == 15
    for case in CASES.values():
        assert case.dataset in WRITERS
        assert case.expected.requirements


def test_written_tables_keep_the_values_the_user_saw(tmp_path) -> None:
    """합계·운행 거리 칸은 수식이다. 다시 저장해도 계산값이 남아 있어야 한다."""
    write_all(tmp_path)
    for sheet, file in SHEETS.items():
        want = pd.read_excel(SOURCE, sheet_name=sheet, header=None)
        got = pd.read_excel(tmp_path / file, header=None)
        assert got.shape == want.shape
        assert got.isna().equals(want.isna()), file
        for a, b in zip(want.stack(), got.stack()):
            assert a == pytest.approx(b) if isinstance(a, float) else a == b, (file, a, b)


# 수식 칸 중 일부를 사용자가 표에서 본 값으로 직접 적어 둔다. (엑셀 행, 열) 기준.
FORMULA_VALUES = {
    "office_trips.xlsx": {(6, "I"): 42, (18, "I"): 2029, (31, "I"): 4179},
    "office_vehicles.xlsx": {(5, "G"): 22, (28, "G"): 135},
    "office_power.xlsx": {(6, "J"): 885, (30, "E"): 5634, (30, "J"): 37160},
}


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
    for num in ("13", "14", "15"):
        case = CASES[num]
        assert case.expected.manual_grade
        assert score_requirements(case.expected.requirements, None)["checked"] == 0
