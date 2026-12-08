"""새 엔진이 고른 차트를 그린다. 어떤 차트를 어떤 열로 그릴지는 모델이 정하고, 여기서는 그대로 그리기만 한다.

차트 항목 모양: {"type": "vertical_bar" | "horizontal_bar" | "line" | "pie" | "scatter",
"labels": "<막대·점·조각의 이름이 든 열>", "values": ["<숫자 열>", ...]}
처음에는 x·y로 적었는데, 가로 막대에서 모델이 숫자 열을 x(가로축)에 넣어 모두 거부됐다. 축이 아니라 역할로 적는다.
check()는 그릴 수 있는지 사실만 확인한다 (열이 답 표에 있는지, values가 숫자인지). 맞는 차트를 대신 고르지 않는다.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pandas as pd

from core.constants import active_charts_dir

CHART_TYPES = ("vertical_bar", "horizontal_bar", "line", "pie", "scatter")


def _y_columns(spec: dict[str, Any]) -> list[Any]:
    y = spec.get("values")
    return list(y) if isinstance(y, (list, tuple)) else [y]


def _numbers(column: pd.Series) -> pd.Series | None:
    """열의 값이 모두 숫자(빈 칸 제외)면 숫자 열로, 아니면 None. 원본 칸에서 온 표는 숫자도 object 열이다."""
    if pd.api.types.is_bool_dtype(column):
        return None
    if pd.api.types.is_numeric_dtype(column):
        return column
    values = column.dropna()
    if values.empty or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
        return None
    return pd.to_numeric(column)


def check(spec: Any, table: pd.DataFrame) -> str | None:
    """그릴 수 없으면 그 이유(사실)를, 그릴 수 있으면 None을 돌려준다."""
    if not isinstance(spec, dict):
        return "chart must be an object like {\"type\": ..., \"labels\": ..., \"values\": [...]}."
    kind = spec.get("type")
    if kind not in CHART_TYPES:
        return f"chart type {kind!r} is not one of {list(CHART_TYPES)}."
    columns = list(table.columns)
    missing = [c for c in [spec.get("labels"), *_y_columns(spec)] if c not in columns]
    if missing:
        return f"chart columns {missing} are not in the answer table. Its columns: {columns}"
    not_numbers = [c for c in _y_columns(spec) if _numbers(table[c]) is None]
    if not_numbers:
        return f"chart values columns {not_numbers} are not numeric in the answer table."
    if kind == "pie":
        if len(_y_columns(spec)) != 1:
            return "a pie chart takes exactly one values column."
        if (_numbers(table[_y_columns(spec)[0]]) < 0).any():
            return "a pie chart cannot show negative values."
    return None


def draw(spec: dict[str, Any], table: pd.DataFrame, title: str = "") -> str | None:
    """check()를 통과한 차트를 PNG로 저장하고 경로를 돌려준다. 그리기에 실패하면 None."""
    try:
        import matplotlib

        matplotlib.use("Agg", force=True)
        import matplotlib.pyplot as plt
        from matplotlib import font_manager
    except ImportError:
        return None
    _configure_korean_font(font_manager, plt)
    kind, x, ys = spec["type"], spec["labels"], _y_columns(spec)
    table = table.copy()
    for y in ys:
        table[y] = _numbers(table[y])
    fig, ax = plt.subplots(figsize=(9, 5.2), facecolor="white")
    try:
        labels = table[x].astype(str) if kind != "scatter" else table[x]
        if kind == "pie":
            ax.pie(table[ys[0]], labels=labels, autopct="%1.1f%%", startangle=90, counterclock=False)
            ax.axis("equal")
        elif kind == "scatter":
            for y in ys:
                ax.scatter(labels, table[y], label=str(y))
        elif kind == "line":
            for y in ys:
                ax.plot(labels, table[y], marker="o", label=str(y))
        else:
            width = 0.8 / len(ys)
            positions = range(len(table))
            for i, y in enumerate(ys):
                shifted = [p + (i - (len(ys) - 1) / 2) * width for p in positions]
                (ax.barh if kind == "horizontal_bar" else ax.bar)(shifted, table[y], width, label=str(y))
            (ax.set_yticks if kind == "horizontal_bar" else ax.set_xticks)(list(positions), labels)
            if kind == "horizontal_bar":
                ax.invert_yaxis()  # 표의 첫 행이 맨 위에 오게 (표를 읽는 순서)
        if kind != "pie":
            ax.set_xlabel(", ".join(str(y) for y in ys) if kind == "horizontal_bar" else str(x))
            ax.set_ylabel(str(x) if kind == "horizontal_bar" else ", ".join(str(y) for y in ys))
            if len(ys) > 1:
                ax.legend()
            ax.spines["top"].set_visible(False)
            ax.spines["right"].set_visible(False)
        if title:
            ax.set_title(title)
        fig.tight_layout()
        out_dir = active_charts_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"chart_{uuid.uuid4().hex[:12]}.png"
        fig.savefig(out, dpi=140, bbox_inches="tight", facecolor="white")
    except Exception:  # noqa: BLE001 — 그리기 실패는 표만 보여 준다
        return None
    finally:
        plt.close(fig)
    return str(out.resolve())


_KOREAN_FONTS = (
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/truetype/nanum/NanumBarunGothic.ttf",
    "/usr/share/fonts/truetype/nanum/NanumSquareR.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
)


def _configure_korean_font(font_manager: Any, plt: Any) -> None:
    """설치된 한글 글꼴 중 처음 찾은 것을 쓴다. 없으면 기본 글꼴 (한글이 네모로 보일 수 있다)."""
    plt.rcParams["axes.unicode_minus"] = False
    for path in _KOREAN_FONTS:
        if not Path(path).is_file():
            continue
        try:
            font_manager.fontManager.addfont(path)
            name = font_manager.FontProperties(fname=path).get_name()
        except Exception:  # noqa: BLE001 — 읽지 못하는 글꼴 파일은 건너뛴다
            continue
        plt.rcParams["font.family"] = name
        plt.rcParams["font.sans-serif"] = [name, "DejaVu Sans"]
        return
