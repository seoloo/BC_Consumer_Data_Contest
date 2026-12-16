"""분석 메모에 싣는 폭포 그림과 시군구, 업종 예시 표를 만듭니다. (기록: docs/notes/24_change_decomposition.md)

왜 합성 데이터만 읽나요?
    공개 문서에는 원본의 시도 단위 비율만 싣고, 그림과 더 자세한 표는 합성으로 만듭니다.
    원본 폴더를 고르는 옵션을 아예 두지 않아서, 잘못 실행해도 원본 수치가 문서에 들어가지 않습니다.

실행 (저장소 루트에서, change_decomposition --dataset 합성 뒤)
    .venv\\Scripts\\python -m future_stress.analysis.change_examples
"""

import pandas as pd

from .. import config
from ..ops import tableau_export

DATA_DIR = tableau_export.TABLEAU_DATA_DIR / tableau_export.DATASETS["합성"][1]
FIGURE_PATH = config.PROJECT_ROOT / "docs" / "insights" / "01_waterfall_synthetic.svg"

EXAMPLE_MONTH = 202605
EXAMPLE_PROVINCE = "서울특별시"

# 늘림 / 줄임 / 합계
UP, DOWN, TOTAL = "#2a78d6", "#e34948", "#8a8984"
TEXT, MUTED, SURFACE = "#1f1f1c", "#6b6a64", "#fcfcfb"


def waterfall_svg(steps, title):
    """(이름, 지난달 대비 %) 효과들 → 0에서 시작해 이어 붙이고 마지막에 합계 막대를 둔 SVG.

    지난달, 이번 달 막대는 효과보다 수십 배 커서 빼고, 변화만 그립니다.
    """
    bars, running = [], 0.0
    for label, value in steps:
        bars.append((label, running, running + value, value, UP if value >= 0 else DOWN))
        running += value
    bars.append(("전체 변화", 0.0, running, running, TOTAL))

    low = min(0.0, *(min(start, end) for _, start, end, _, _ in bars))
    high = max(0.0, *(max(start, end) for _, start, end, _, _ in bars))
    span = (high - low) or 1.0
    width, height, top, bottom, slot = 640, 320, 70, 50, 140

    def y(value):
        return top + (high - value) / span * (height - top - bottom)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" '
             f'height="{height}" font-family="Malgun Gothic, Apple SD Gothic Neo, sans-serif">',
             f'<rect width="{width}" height="{height}" fill="{SURFACE}"/>',
             f'<text x="40" y="28" font-size="15" font-weight="bold" fill="{TEXT}">{title}</text>',
             f'<text x="40" y="48" font-size="12" fill="{MUTED}">합성 데이터, 지난달 이용금액 대비 %p. '
             f'파랑은 늘림, 빨강은 줄임, 회색은 합계</text>',
             f'<line x1="40" x2="{width - 40}" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="#c9c8c1"/>']
    for index, (label, start, end, value, color) in enumerate(bars):
        x = 40 + index * slot + 35
        upper, lower = y(max(start, end)), y(min(start, end))
        parts.append(f'<rect x="{x}" y="{upper:.1f}" width="70" height="{max(lower - upper, 1):.1f}" fill="{color}"/>')
        parts.append(f'<text x="{x + 35}" y="{upper - 6:.1f}" font-size="13" text-anchor="middle" '
                     f'fill="{TEXT}">{value:+.2f}</text>')
        parts.append(f'<text x="{x + 35}" y="{height - 18}" font-size="12" text-anchor="middle" '
                     f'fill="{TEXT}">{label}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def example_waterfall(waterfall):
    one = waterfall[(waterfall["base_month"] == EXAMPLE_MONTH)
                    & (waterfall["province"] == EXAMPLE_PROVINCE)].sort_values("step_order")
    before = one["value"].iloc[0]
    return one, [(row.step_label, row.value / before * 100) for row in one.iloc[1:4].itertuples()]


def extremes_table(contributions, dimension, count=2):
    """서울 예시 달에서 가장 많이 늘린 곳, 줄인 곳 (마크다운 표)."""
    rows = contributions[(contributions["base_month"] == EXAMPLE_MONTH)
                         & (contributions["province"] == EXAMPLE_PROVINCE)
                         & (contributions["dimension"] == dimension)].sort_values("change")
    picked = pd.concat([rows.tail(count).iloc[::-1], rows.head(count)])
    lines = [f"| {dimension} | 변화 (억 원) | 기여율 (%) |", "|---|---:|---:|"]
    lines += [f"| {row.member} | {row.change / 1e8:+,.1f} | {row.contribution_pct:+.1f} |"
              for row in picked.itertuples()]
    return "\n".join(lines)


def main():
    try:
        waterfall = pd.read_csv(DATA_DIR / "change_waterfall.csv")
        contributions = pd.read_csv(DATA_DIR / "change_contribution.csv")
    except FileNotFoundError:
        raise SystemExit("[중단] 합성 분해 CSV가 없습니다. "
                         "'python -m future_stress.analysis.change_decomposition --dataset 합성'을 먼저 실행해 주세요.") from None

    rows, steps = example_waterfall(waterfall)
    FIGURE_PATH.write_text(waterfall_svg(steps, f"서울 {EXAMPLE_MONTH % 100}월 이용금액 변화"),
                           encoding="utf-8", newline="\n")
    print(f"그림: {FIGURE_PATH.relative_to(config.PROJECT_ROOT)}\n")
    print("| step_order | step_label | value (억 원) |\n|---:|---|---:|")
    for row in rows.itertuples():
        print(f"| {row.step_order} | {row.step_label} | {row.value / 1e8:+,.1f} |")
    for dimension in ("시군구", "업종"):
        print()
        print(extremes_table(contributions, dimension))


if __name__ == "__main__":
    main()
