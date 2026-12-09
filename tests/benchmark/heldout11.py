"""Eleventh held-out benchmark: tables and questions prepared by the user (saved and first opened 2026-12-03).

Three office tables (exhibition operations, parcel shipments, content reviews)
and twenty-two questions about understanding a table and drawing charts:
summary 3, rows with a blank cell 3, data quality 3, structure 3, column meaning 3,
chart 7. All are graded by reading the answer; the user's criteria are the
`requirements` in cases/heldout11.yaml and the user's expected values are in `notes`.

The tables have a title area, the header on sheet row 4, details on rows 5-16 and
a note on row 18. All identifiers, names, dates and numbers are synthetic.

  python -m tests.benchmark.heldout11    # rewrite the three xlsx files
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import openpyxl

from tests.benchmark import DATASETS_DIR

SOURCE = Path(__file__).resolve().parent / "sources" / "heldout11_office_tables.xlsx"

SHEETS = {
    "표_전시관운영": "office_exhibitions.xlsx",
    "표_소포발송": "office_parcels.xlsx",
    "표_콘텐츠검수": "office_content_reviews.xlsx",
}


def _writer(sheet: str) -> Callable[[Path], None]:
    def write(path: Path) -> None:
        # 질문 시트와 다른 표를 지우고 이 표만 남긴다. 셀 값은 사용자가 본 그대로 둔다.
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
