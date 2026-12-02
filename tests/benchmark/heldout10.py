"""Tenth held-out benchmark: tables and questions prepared by the user (saved and first opened 2026-12-02).

The user provided four office tables (equipment bookings, purchase requests,
research progress, visitor passes) and twenty questions: eleven simple, four with
a trap, two that should be asked back, and three whose data is not in the table. For each question the user wrote the method as numbered steps; those
steps are the `requirements` in cases/heldout10.yaml, each with one cell check, so
an answer can be scored by how many requirements it meets.

The expected values were confirmed by the user and recomputed independently.
tests/test_heldout10_cases.py checks that the confirmed answers pass and that
answers missing one condition fail that requirement.

The engine was frozen (main ea423a8) before this file was first opened. Run it
once for the final judgment; do not tune the app or the step engine to it.

  python -m tests.benchmark.heldout10    # rewrite the four xlsx files
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import openpyxl

from tests.benchmark import DATASETS_DIR

SOURCE = Path(__file__).resolve().parent / "sources" / "heldout10_office_tables.xlsx"

SHEETS = {
    "표_장비예약": "office_equipment_bookings.xlsx",
    "표_구매요청": "office_purchase_requests.xlsx",
    "표_연구진척": "office_research_progress.xlsx",
    "표_출입증발급": "office_visitor_passes.xlsx",
}


def _writer(sheet: str) -> Callable[[Path], None]:
    def write(path: Path) -> None:
        # data_only: 상반기 완료 칸은 수식이다. 수식을 그대로 다시 저장하면 계산값이 사라져
        # 엑셀로 열기 전에는 빈 칸으로 읽힌다. 사용자가 본 값을 그대로 남긴다.
        wb = openpyxl.load_workbook(SOURCE, data_only=True)
        for name in list(wb.sheetnames):
            if name != sheet:
                del wb[name]
        wb.active = 0
        wb.worksheets[0].title = sheet.removeprefix("표_")
        wb.save(path)

    return write


WRITERS: dict[str, Callable[[Path], None]] = {file: _writer(sheet) for sheet, file in SHEETS.items()}


def write_all(datasets_dir: Path | None = None) -> None:
    root = datasets_dir or DATASETS_DIR
    root.mkdir(parents=True, exist_ok=True)
    for name, writer in WRITERS.items():
        writer(root / name)


if __name__ == "__main__":
    write_all()
    print(f"wrote {len(WRITERS)} datasets")
