"""변화 분해: 이용금액이 지난달보다 왜 움직였는지 원인별 몫으로 나눕니다. (기록: docs/notes/24_change_decomposition.md)

세 가지를 봅니다. 모두 '달력상 바로 전 달'과 비교합니다.

1. 건수 효과 + 건당 금액 효과      많이 샀나, 비싸게 샀나        이용금액 A = 건수 N × 건당 금액 P
2. 연령 안 효과 + 연령 구성 효과    건당 금액은 왜 바뀌었나        같은 연령대가 더 썼나, 비싸게 쓰는 연령대의 비중이 늘었나
3. 기여도                         어디에서 늘고 줄었나           시군구, 업종, 연령대별 몫

왜 (P₀ + P₁)/2 처럼 두 달의 가운데 값을 곱하나요?
    '지난달 가격 × 건수 변화 + 지난달 건수 × 가격 변화'로 나누면 둘이 함께 바뀐 몫(ΔN × ΔP)이 남습니다.
    그 몫을 두 효과에 반씩 나눠 주면 두 효과의 합이 전체 변화와 정확히 같고, 어느 쪽을 먼저 바꿨다고
    보느냐(순서)에 따라 답이 달라지지 않습니다. 원인이 둘일 때의 샤플리 값과 같습니다.

주의: 분해는 계산한 단위마다 따로입니다. 시군구별 건수 효과를 모두 더해도 시도의 건수 효과가 되지 않습니다
(비싼 시군구로 결제가 옮겨 간 몫이 시도에서는 건당 금액 효과로 잡힘). 그래서 결과에 level 열을 남깁니다.

실행 (저장소 루트에서)
    .venv\\Scripts\\python -m future_stress.analysis.change_decomposition --dataset 합성
    .venv\\Scripts\\python -m future_stress.analysis.change_decomposition --dataset 원본 --source csv
"""

import argparse
import calendar

import numpy as np
import pandas as pd
import psycopg

from ..io_utils import read_env_value
from ..ops import tableau_export
from ..storage.warehouse import Warehouse

# 분해에 필요한 mart 표. 정답지(mart_kpi_monthly)는 결과를 맞춰 보는 데 씁니다.
SOURCE_TABLES = ["fct_card_spending_monthly", "dim_region", "dim_industry", "mart_kpi_monthly"]

MEASURES = ["amount", "payment_count"]

# 분해를 계산하는 단위. 이름은 결과의 level 열에 그대로 적힙니다.
LEVELS = {
    "시도": ["province"],
    "시군구": ["province", "district"],
    "업종": ["province", "industry_name"],
}

# 기여도를 나눠 보는 갈래 (이름 → 열)
CONTRIBUTION_DIMENSIONS = {"시군구": "district", "업종": "industry_name", "연령대": "age_group"}

# 정답지와 비교할 때 허용하는 차이 (지난달 이용금액 대비). 소수 계산 오차만 넘깁니다.
TOLERANCE = 1e-9


# ===========================================================================
# 입력
# ===========================================================================

def spending_table(frames):
    """mart 표들을 분해에 쓰는 한 표로: 달, 시도, 시군구, 업종, 연령대별 이용금액과 건수."""
    spending = (frames["fct_card_spending_monthly"]
                .merge(frames["dim_region"][["region_key", "province", "district"]],
                       on="region_key", how="left", validate="many_to_one")
                .merge(frames["dim_industry"][["industry_code", "industry_name"]],
                       on="industry_code", how="left", validate="many_to_one"))
    keys = ["base_month", "province", "district", "industry_name", "age_group"]
    spending = spending.astype({measure: float for measure in MEASURES})
    return spending.groupby(keys, as_index=False)[MEASURES].sum()      # 성별은 여기서 합침


def read_csv_frames(folder):
    """DB 없이: tableau_export가 만든 CSV를 읽습니다."""
    return {table: pd.read_csv(folder / f"{table}.csv", encoding="utf-8") for table in SOURCE_TABLES}


def previous_month(base_month):
    """202601 → 202512. 숫자에서 1을 빼면 해가 바뀔 때 틀립니다."""
    year, month = divmod(int(base_month), 100)
    return (year - 1) * 100 + 12 if month == 1 else base_month - 1


def days_in_month(base_month):
    return calendar.monthrange(*divmod(int(base_month), 100))[1]


def pair_months(spending, keys):
    """keys 단위마다 이번 달(amount, payment_count)과 지난달(prev_…)을 한 줄에 놓습니다.

    - 지난달이 데이터에 없는 달(첫 달, 빠진 달의 다음 달)은 만들지 않습니다. 두 달 전과 비교하지 않기 위해서입니다.
    - 한 달에만 있는 단위(새로 생겼거나 사라진 칸)는 없는 쪽을 0으로 둡니다.
    """
    totals = spending.groupby(["base_month", *keys], as_index=False)[MEASURES].sum()
    months = set(totals["base_month"])
    next_of = {previous_month(month): month for month in months if previous_month(month) in months}

    current = totals[totals["base_month"].isin(next_of.values())]
    before = totals[totals["base_month"].isin(next_of)].copy()
    before["base_month"] = before["base_month"].map(next_of)
    before = before.rename(columns={measure: f"prev_{measure}" for measure in MEASURES})

    paired = current.merge(before, on=["base_month", *keys], how="outer")
    columns = [*MEASURES, *(f"prev_{measure}" for measure in MEASURES)]
    paired[columns] = paired[columns].fillna(0.0)
    return paired.sort_values(["base_month", *keys], ignore_index=True)


def _unit_prices(paired):
    """지난달, 이번 달 건당 금액. 건수가 0인 달은 다른 달의 값을 빌려 씁니다.

    빌려 쓰면 '건당 금액은 그대로였다'가 되어, 새로 생기거나 사라진 몫이 모두 건수(구성) 쪽으로 갑니다.
    건수가 0이면 이용금액도 0이라 합은 그대로 정확합니다.
    """
    p0 = paired["prev_amount"] / paired["prev_payment_count"].replace(0, np.nan)
    p1 = paired["amount"] / paired["payment_count"].replace(0, np.nan)
    return p0.fillna(p1), p1.fillna(p0)


# ===========================================================================
# 1. 건수 효과 + 건당 금액 효과
# ===========================================================================

def volume_price(spending, keys=("province",)):
    """이용금액 변화 = 건수 효과 + 건당 금액 효과 (정확히).

    daily_change_pct는 하루 평균 이용금액의 전월 대비 %입니다. 2월은 28일이라 합계만 비교하면
    2월은 급락, 3월은 급등처럼 보여서 함께 둡니다. (분해에는 들어가지 않는 참고 값)
    """
    result = pair_months(spending, list(keys))
    p0, p1 = _unit_prices(result)
    n0, n1 = result["prev_payment_count"], result["payment_count"]
    result["prev_amount_per_payment"] = p0
    result["amount_per_payment"] = p1
    result["change"] = result["amount"] - result["prev_amount"]
    result["count_effect"] = (n1 - n0) * (p0 + p1) / 2
    result["price_effect"] = (p1 - p0) * (n0 + n1) / 2
    result["days"] = result["base_month"].map(days_in_month)
    result["prev_days"] = result["base_month"].map(lambda month: days_in_month(previous_month(month)))
    daily_before = result["prev_amount"].replace(0, np.nan) / result["prev_days"]
    result["daily_change_pct"] = (result["amount"] / result["days"] / daily_before - 1) * 100
    return result


# ===========================================================================
# 2. 연령 안 효과 + 연령 구성 효과 (믹스 효과)
# ===========================================================================

def age_mix(spending, keys=("province",)):
    """건당 이용금액 변화 = 연령대 안 효과 + 구성 효과 (정확히).

    within_effect, mix_effect는 원/건입니다. 평균 건수 (N₀ + N₁)/2를 곱한 *_amount(원)는
    더하면 volume_price의 price_effect와 같아서, 폭포 차트 한 줄로 이어집니다.
    한쪽 달에 결제가 아예 없는 단위는 건당 금액 변화가 정해지지 않아 결과에서 빠집니다.
    """
    keys = list(keys)
    unit = ["base_month", *keys]
    groups = pair_months(spending, [*keys, "age_group"])
    totals = groups.groupby(unit)[["payment_count", "prev_payment_count"]].transform("sum")
    groups = groups[(totals > 0).all(axis=1)].copy()
    totals = totals.loc[groups.index]

    p0, p1 = _unit_prices(groups)
    s0 = groups["prev_payment_count"] / totals["prev_payment_count"]
    s1 = groups["payment_count"] / totals["payment_count"]
    groups["within_effect"] = (s0 + s1) / 2 * (p1 - p0)
    groups["mix_effect"] = (s1 - s0) * (p0 + p1) / 2

    result = groups.groupby(unit, as_index=False)[
        ["within_effect", "mix_effect", "amount", "payment_count", "prev_amount", "prev_payment_count"]].sum()
    result["price_change"] = (result["amount"] / result["payment_count"]
                              - result["prev_amount"] / result["prev_payment_count"])
    mean_count = (result["payment_count"] + result["prev_payment_count"]) / 2
    result["within_effect_amount"] = result["within_effect"] * mean_count
    result["mix_effect_amount"] = result["mix_effect"] * mean_count
    return result[[*unit, "price_change", "within_effect", "mix_effect",
                   "within_effect_amount", "mix_effect_amount"]]


# ===========================================================================
# 3. 기여도
# ===========================================================================

def contribution(spending, member, keys=("province",)):
    """keys 전체의 변화를 member(시군구, 업종, 연령대)별 몫으로.

    contribution_pct = 그 곳의 변화 ÷ 전체 변화 × 100. 전체가 늘었는데 줄어든 곳은 음수입니다.
    늘어난 곳과 줄어든 곳이 서로 지워 전체 변화가 작으면 100%를 크게 넘을 수 있고, 0이면 비웁니다.
    """
    keys = list(keys)
    unit = ["base_month", *keys]
    result = pair_months(spending, [*keys, member])
    result["change"] = result["amount"] - result["prev_amount"]
    result["total_change"] = result.groupby(unit)["change"].transform("sum")
    result["contribution_pct"] = result["change"] / result["total_change"].replace(0, np.nan) * 100
    return result[[*unit, member, "prev_amount", "amount", "change", "total_change", "contribution_pct"]]


def contribution_summary(contributions, keys=("province",)):
    """늘린 곳의 합, 줄인 곳의 합, 곳 수. 두 합을 더하면 전체 변화입니다."""
    unit = ["base_month", *keys]
    change = contributions["change"]
    parts = contributions.assign(increase=change.clip(lower=0), decrease=change.clip(upper=0),
                                 increase_count=change > 0, decrease_count=change < 0)
    summary = parts.groupby(unit, as_index=False)[
        ["increase", "decrease", "increase_count", "decrease_count", "change"]].sum()
    return summary.rename(columns={"change": "total_change"})


def all_contributions(spending):
    """세 갈래(시군구, 업종, 연령대)를 한 표로. Tableau에서 dimension으로 골라 봅니다."""
    details, summaries = [], []
    for name, column in CONTRIBUTION_DIMENSIONS.items():
        detail = contribution(spending, column)
        summaries.append(contribution_summary(detail).assign(dimension=name))
        details.append(detail.rename(columns={column: "member"}).assign(dimension=name))
    return pd.concat(details, ignore_index=True), pd.concat(summaries, ignore_index=True)


# ===========================================================================
# 폭포 차트
# ===========================================================================

WATERFALL_STEPS = ["지난달 이용금액", "건수 효과", "건당: 연령대 안", "건당: 연령 구성", "이번 달 이용금액"]


def waterfall(spending, keys=("province",)):
    """폭포 차트용 긴 표. 한 단위, 한 달마다 다섯 줄 (WATERFALL_STEPS 순서).

    value는 효과의 크기(부호 있음), bar_start → bar_end는 그 막대가 그려지는 구간입니다.
    """
    keys = list(keys)
    unit = ["base_month", *keys]
    merged = volume_price(spending, keys).merge(age_mix(spending, keys), on=unit, how="left")
    # 한쪽 달에 결제가 없는 단위는 전부 건수 효과라 연령 효과는 0
    merged = merged.fillna({"within_effect_amount": 0.0, "mix_effect_amount": 0.0})
    values = ["prev_amount", "count_effect", "within_effect_amount", "mix_effect_amount", "amount"]

    steps = []
    running = 0.0
    for order, (label, column) in enumerate(zip(WATERFALL_STEPS, values), start=1):
        is_total = column in ("prev_amount", "amount")
        start = 0.0 if is_total else running
        end = merged[column] if is_total else running + merged[column]
        steps.append(merged[unit].assign(step_order=order, step_label=label, value=merged[column],
                                         bar_start=start, bar_end=end))
        running = end
    return pd.concat(steps, ignore_index=True).sort_values([*unit, "step_order"], ignore_index=True)


# ===========================================================================
# 맞춰 보기, 내보내기
# ===========================================================================

def compare_with_answer_key(province_result, answer_key):
    """시도 분해의 합(건수 효과 + 건당 효과)이 KPI 정답지의 전월 대비 변화와 같은지. 빈 목록이면 같음."""
    keys = ["base_month", "province"]
    expected = answer_key.dropna(subset=["prev_month_amount"])
    expected = expected[keys].assign(expected=expected["amount"].astype(float)
                                     - expected["prev_month_amount"].astype(float),
                                     scale=expected["prev_month_amount"].astype(float))
    merged = province_result.merge(expected, on=keys, how="outer", indicator=True)

    problems = []
    for row in merged.to_dict("records"):
        where = f"{row['base_month']} {row['province']}"
        if row["_merge"] != "both":
            problems.append(f"{where}: {'정답지' if row['_merge'] == 'left_only' else '분해 결과'}에 없는 달")
            continue
        gap = row["count_effect"] + row["price_effect"] - row["expected"]
        if not abs(gap) <= TOLERANCE * abs(row["scale"]):
            problems.append(f"{where}: 분해 합과 전체 변화의 차이 {gap:,.4f}원")
    return problems


def decompose(frames):
    """mart 표 → {파일 이름: 결과 표}. 정답지와 다르면 ValueError."""
    spending = spending_table(frames)

    problems = compare_with_answer_key(volume_price(spending), frames["mart_kpi_monthly"])
    if problems:
        raise ValueError("분해 합이 KPI 정답지와 다릅니다:\n  " + "\n  ".join(problems[:20]))

    by_level = {"change_volume_price": volume_price, "change_age_mix": age_mix}
    results = {name: pd.concat([function(spending, keys).assign(level=level) for level, keys in LEVELS.items()],
                               ignore_index=True)
               for name, function in by_level.items()}
    results["change_waterfall"] = waterfall(spending)
    results["change_contribution"], results["change_contribution_summary"] = all_contributions(spending)
    return results


def load_frames(dataset, source):
    """db: 읽기 계정으로 mart를 읽음. csv: tableau_export가 만든 파일을 읽음."""
    schema, folder = tableau_export.DATASETS[dataset]
    if source == "csv":
        try:
            return read_csv_frames(tableau_export.TABLEAU_DATA_DIR / folder)
        except FileNotFoundError:
            raise SystemExit(f"[중단] CSV가 없습니다. 'python -m future_stress.ops.tableau_export "
                             f"--dataset {dataset}'를 먼저 실행해 주세요.") from None
    try:
        reader, password = read_env_value("BI_READER_USER"), read_env_value("BI_READER_PASSWORD")
    except ValueError:
        raise SystemExit("[중단] .env에 읽기 계정이 없습니다. tableau/README.md의 순서를 먼저 실행해 주세요.") from None
    warehouse = Warehouse.from_environment(user=reader, password=password)
    try:
        return tableau_export.read_mart(warehouse.connect, schema, tables=SOURCE_TABLES)
    except psycopg.OperationalError:
        raise SystemExit("[중단] PostgreSQL에 연결할 수 없습니다. 'docker compose up -d'로 띄운 뒤 다시 실행해 주세요.") from None


def main():
    parser = argparse.ArgumentParser(description="전월 대비 이용금액 변화를 원인별로 분해해 Tableau용 CSV로 내보내기")
    parser.add_argument("--dataset", choices=list(tableau_export.DATASETS), default="합성")
    parser.add_argument("--source", choices=["db", "csv"], default="db",
                        help="db: PostgreSQL mart (기본), csv: tableau/data의 CSV (DB 없이)")
    args = parser.parse_args()
    try:
        results = decompose(load_frames(args.dataset, args.source))
    except ValueError as error:
        raise SystemExit(f"[중단] {error}") from None

    out_dir = tableau_export.TABLEAU_DATA_DIR / tableau_export.DATASETS[args.dataset][1]
    written = tableau_export.write_csvs(results, out_dir)
    print(f"{args.dataset} mart 변화 분해 ({len(written)}개 파일, 분해 합 = 정답지의 전월 대비 변화)")
    for path, rows in written.values():
        print(f"  {rows:>9,}행  {path}")


if __name__ == "__main__":
    main()
