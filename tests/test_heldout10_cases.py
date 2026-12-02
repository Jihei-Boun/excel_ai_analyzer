"""heldout10 채점 기준 자체를 확인한다 (모델은 부르지 않는다).

- 사용자가 확인한 정답 표는 전체 판정과 모든 요구사항 검사를 통과해야 한다.
- 사용자가 적은 '있으면 안 되는 것' 실수로 나온 표는 그 요구사항에서 떨어지고, 전체 판정도 오답이어야 한다.
- 빈 답은 어떤 요구사항도 통과하면 안 된다 (부재 검사만으로 점수가 부풀지 않게).
"""

from __future__ import annotations

import pandas as pd
import pytest

from tests.benchmark import CASES_DIR
from tests.benchmark.evaluate import _eval_cells, score_requirements
from tests.benchmark.heldout10 import SHEETS, SOURCE, WRITERS, write_all
from tests.benchmark.schema import load_cases_from_file

CASES = {c.id[10:12]: c for c in load_cases_from_file(CASES_DIR / "heldout10.yaml")}
EQUIP = ["모람 측정기", "누빛 스캐너", "새결 분석기"]
TEAMS3 = ["운영팀", "분석팀", "기술팀"]
ZONES = ["은솔관", "다온관", "새결관"]
KINDS = ["소모품", "전산용품", "포장재"]
TRACKS = ["결빛", "이음", "물결"]

RIGHT = {
    "01": pd.DataFrame({"장비": EQUIP, "전반(분)": [165, 0, 379], "후반(분)": [825, 584, 0], "증감(분)": [660, 584, -379]}),
    "02": pd.DataFrame({"요청팀": ["분석팀", "기술팀", "운영팀"], "요청 건수(건)": [4, 5, 2], "요청 금액(원)": [274380, 251660, 84490]}),
    "03": pd.DataFrame({"트랙": TRACKS, "1분기(건)": [54, 48, 54], "2분기(건)": [72, 48, 36], "증감률": ["33.33%", "0.00%", "-33.33%"]}),
    "04": pd.DataFrame({"방문 구역": ["다온관", "새결관", "은솔관"], "발급 완료(건)": [4, 3, 4], "발급 매수(장)": [62, 27, 14]}),
    "05": pd.DataFrame({"신청팀": TEAMS3, "예약 대비 사용률": ["97.28%", "95.03%", "94.34%"]}),
    "06": pd.DataFrame({"요청번호": ["구매-536", "구매-530"], "요청 금액(원)": [124480, 78000]}),
    "07": pd.DataFrame({"4~5월 완료 건수(건)": [55]}),
    "08": pd.DataFrame({"방문 구역": ZONES, "회수율": ["54.55%", "93.67%", "81.48%"]}),
    "09": pd.DataFrame({"예약번호": ["예약-417"], "장비": ["새결 분석기"]}),
    "10": pd.DataFrame({"물품 분류": KINDS, "반려 수량 비율": ["21.88%", "9.09%", "23.08%"]}),
    "11": pd.DataFrame({"작업코드": ["연구-613", "연구-624", "연구-630"], "1~5월 완료 건수(건)": [31, 27, 24]}),
    "12": pd.DataFrame({"요청팀": ["기술팀", "운영팀", "분석팀"], "요청 금액(원)": [199810, 91690, 274380]}),
    "13": pd.DataFrame(
        {"신청번호": ["출입-732", "출입-735", "출입-738", "출입-744", "출입-747", "출입-750", "출입-753"], "미회수 매수(장)": [4, 2, 2, 2, 2, 2, 2]}
    ),
    # ratio_cells는 숫자 칸만 본다. "12.50%" 글자 답은 사람이 다시 본다 (cases 파일 머리말).
    "16": pd.DataFrame({"6월 미확정 작업 비율(%)": [12.5]}),
    "17": pd.DataFrame({"행사 방문 신청 중 반려 비중(%)": [12.5]}),
}

# (문항, 어긴 요구사항 번호(0부터), 그 실수로 나오는 표). 값은 원본 표에서 계산한 것.
WRONG = [
    ("01", 0, pd.DataFrame({"장비": EQUIP, "전반": [170, 0, 424], "후반": [860, 604, 0], "증감": [690, 604, -424]})),  # 예약 시간 사용
    ("01", 2, pd.DataFrame({"장비": ["모람 측정기"], "전반": [165], "후반": [825], "증감": [660]})),  # 한쪽이 빈 장비를 없앰
    ("01", 3, pd.DataFrame({"장비": ["새결 분석기", "누빛 스캐너", "모람 측정기"], "전반": [379, 0, 165], "후반": [0, 584, 825], "증감": [-379, 584, 660]})),  # 순서
    ("02", 0, pd.DataFrame({"요청팀": ["분석팀", "기술팀", "운영팀", "소계"], "건수": [4, 5, 2, 0], "금액": [274380, 251660, 84490, 444690]})),  # 소계 포함
    ("02", 2, pd.DataFrame({"요청팀": ["운영팀", "기술팀", "분석팀"], "건수": [2, 5, 4], "금액": [84490, 251660, 274380]})),  # 순서
    ("03", 0, pd.DataFrame({"트랙": TRACKS, "1분기": [54, 48, 69], "2분기": [72, 48, 45], "증감률": [33.33, 0.0, -34.78]})),  # 확정 대기를 0건으로
    ("04", 1, pd.DataFrame({"구역": ["다온관", "새결관", "은솔관"], "건수": [6, 4, 5], "매수": [93, 35, 16]})),  # 행사 포함
    ("04", 2, pd.DataFrame({"구역": ["다온관", "새결관", "은솔관"], "건수": [4, 3, 4], "매수": [66, 30, 18]})),  # 신청 매수
    ("05", 1, pd.DataFrame({"신청팀": ["기술팀", "분석팀", "운영팀"], "사용률": [94.34, 95.03, 84.49]})),  # 확인 중을 0분으로
    ("05", 2, pd.DataFrame({"신청팀": ["운영팀", "분석팀", "기술팀"], "사용률": [97.59, 95.60, 92.03]})),  # 건별 사용률 평균
    ("06", 1, pd.DataFrame({"요청번호": ["구매-530", "구매-536"], "금액": ["78,000원", "124,480원"]})),  # 텍스트 정렬
    ("07", 1, pd.DataFrame({"합계": [67]})),  # 6월 포함
    ("08", 0, pd.DataFrame({"구역": ZONES, "회수율": [38.71, 79.57, 62.86]})),  # 회수 공란 행을 분모에 넣음
    ("09", 1, pd.DataFrame({"예약번호": ["예약-413", "예약-417", "예약-420"], "장비": ["새결 분석기"] * 3, "상태": ["취소", "확인 중", "취소"]})),  # 취소 남김
    ("10", 0, pd.DataFrame({"분류": KINDS, "비율": [25.0, 12.5, 12.5]})),  # 건수 비율
    ("10", 1, pd.DataFrame({"분류": KINDS, "비율": [23.73, 10.81, 23.08]})),  # 검토 중을 분모에서 뺌
    ("11", 3, pd.DataFrame({"작업코드": ["연구-613", "연구-624", "연구-630"], "트랙": ["결빛", "물결", "물결"], "건수": [31, 27, 24]})),  # 다른 열 붙임
    ("12", 1, pd.DataFrame({"요청팀": ["기술팀", "운영팀", "분석팀"], "금액": [199810, 84490, 274380]})),  # 검토 중도 뺌
    ("13", 0, pd.DataFrame({"신청번호": ["출입-731", "출입-732", "출입-735"], "미회수": [3, 4, 2]})),  # 공란을 0으로
    ("13", 1, pd.DataFrame({"신청번호": ["출입-732", "출입-735", "출입-737"], "미회수": [5, 3, 2]})),  # 신청 매수에서 뺌
    ("16", 1, pd.DataFrame({"비율": [12.0]})),  # 하단 메모를 분모에 포함
    ("17", 1, pd.DataFrame({"비중": [20.59]})),  # 매수 기준
]


def test_case_file_loads_and_every_dataset_has_a_writer() -> None:
    assert len(CASES) == 20
    for case in CASES.values():
        assert case.dataset in WRITERS
        assert case.expected.requirements


def test_written_tables_keep_the_values_the_user_saw(tmp_path) -> None:
    """상반기 완료 칸은 수식이다. 다시 저장해도 계산값이 남아 있어야 한다."""
    write_all(tmp_path)
    for sheet, file in SHEETS.items():
        want = pd.read_excel(SOURCE, sheet_name=sheet, header=None)
        got = pd.read_excel(tmp_path / file, header=None)
        assert got.shape == want.shape
        assert got.isna().equals(want.isna()), file
        for a, b in zip(want.stack(), got.stack()):
            assert a == pytest.approx(b) if isinstance(a, float) else a == b, (file, a, b)


def test_formula_cells_have_their_values(tmp_path) -> None:
    write_all(tmp_path)
    grid = pd.read_excel(tmp_path / "office_research_progress.xlsx", header=None)
    for row, want in {6: 27, 9: 31, 29: 30}.items():  # 엑셀 행 번호, J열(상반기 완료)
        assert grid.iat[row - 1, 9] == want


@pytest.mark.parametrize("num", sorted(RIGHT))
def test_confirmed_answer_passes_everything(num: str) -> None:
    case = CASES[num]
    ok, detail, _ = _eval_cells(case.expected.expected_result, RIGHT[num])
    assert ok, detail
    score = score_requirements(case.expected.requirements, RIGHT[num])
    assert score["met"] == score["checked"] == len(case.expected.requirements), score["items"]


@pytest.mark.parametrize(("num", "missed", "table"), WRONG)
def test_one_listed_mistake_fails_that_requirement(num: str, missed: int, table: pd.DataFrame) -> None:
    case = CASES[num]
    assert not _eval_cells(case.expected.expected_result, table)[0]
    score = score_requirements(case.expected.requirements, table)
    assert score["items"][missed]["ok"] is False, score["items"][missed]


@pytest.mark.parametrize("num", sorted(RIGHT))
def test_empty_answer_meets_nothing(num: str) -> None:
    for empty in (None, pd.DataFrame({"x": []})):
        assert score_requirements(CASES[num].expected.requirements, empty)["met"] == 0
