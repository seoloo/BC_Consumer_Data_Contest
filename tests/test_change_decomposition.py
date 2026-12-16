"""변화 분해: 손계산 예제, 분해 합 = 전체 변화, 빠진 달과 한쪽 달에만 있는 연령대, 실제 합성 mart."""

import numpy as np
import pandas as pd
import pytest

from future_stress.analysis import change_decomposition as cd
from future_stress.analysis import change_examples
from future_stress.storage.warehouse import Warehouse


def spending(rows):
    """(달, 시군구, 업종, 연령대, 금액, 건수) 목록 → 분해 입력 표. 시도는 서울 하나."""
    frame = pd.DataFrame(rows, columns=["base_month", "district", "industry_name", "age_group",
                                        "amount", "payment_count"])
    return frame.assign(province="서울특별시")


def test_count_and_price_effects_by_hand():
    """100건 × 10,000원 → 120건 × 9,000원. 건수 +19만, 건당 −11만, 합 +8만."""
    result = cd.volume_price(spending([(202601, "종로구", "한식", "30대", 1_000_000, 100),
                                       (202602, "종로구", "한식", "30대", 1_080_000, 120)]))
    row = result.iloc[0]
    assert len(result) == 1
    assert row["count_effect"] == pytest.approx(190_000)      # 20건 × (10,000 + 9,000)/2
    assert row["price_effect"] == pytest.approx(-110_000)     # −1,000원 × (100 + 120)/2
    assert row["change"] == pytest.approx(80_000)


def test_age_mix_by_hand():
    """20대 1,000원, 60대 3,000원. 건당 금액은 그대로인데 60대 비중이 50% → 75%면 변화는 전부 구성 효과."""
    result = cd.age_mix(spending([(202601, "종로구", "한식", "20대", 10_000, 10),
                                  (202601, "종로구", "한식", "60대이상", 30_000, 10),
                                  (202602, "종로구", "한식", "20대", 5_000, 5),
                                  (202602, "종로구", "한식", "60대이상", 45_000, 15)])).iloc[0]
    assert result["within_effect"] == pytest.approx(0)
    assert result["mix_effect"] == pytest.approx(500)         # 2,000원 → 2,500원
    assert result["price_change"] == pytest.approx(500)


@pytest.mark.parametrize("only_month", [202601, 202602])
def test_age_group_present_in_one_month(only_month):
    """한 달에만 있는 연령대(건수 0인 달)도 합이 정확해야 함. 그 몫은 구성 효과."""
    rows = [(202601, "종로구", "한식", "30대", 10_000, 10),
            (202602, "종로구", "한식", "30대", 12_000, 10),
            (only_month, "종로구", "한식", "60대이상", 9_000, 3)]
    result = cd.age_mix(spending(rows)).iloc[0]
    assert result["within_effect"] + result["mix_effect"] == pytest.approx(result["price_change"])
    expected_within = 200 * (1 + 10 / 13) / 2                 # 30대만: 평균 비중 × 건당 금액 변화
    assert result["within_effect"] == pytest.approx(expected_within)


def random_spending(seed=1):
    """칸이 여기저기 빠진 3개월 자료."""
    random = np.random.default_rng(seed)
    rows = [(month, district, industry, age, int(random.integers(1, 1000)) * 1000, int(random.integers(11, 200)))
            for month in (202512, 202601, 202602)
            for district in ("종로구", "중구", "용산구")
            for industry in ("한식", "편의점")
            for age in ("20대", "40대", "60대이상")
            if random.random() > 0.3]
    return spending(rows)


@pytest.mark.parametrize("keys", list(cd.LEVELS.values()))
def test_sums_equal_total_change_at_every_level(keys):
    data = random_spending()
    first = cd.volume_price(data, keys)
    assert np.allclose(first["count_effect"] + first["price_effect"], first["change"], rtol=0, atol=1e-6)

    second = cd.age_mix(data, keys)
    assert np.allclose(second["within_effect"] + second["mix_effect"], second["price_change"], rtol=0, atol=1e-6)
    both = first.merge(second, on=["base_month", *keys])
    assert np.allclose(both["within_effect_amount"] + both["mix_effect_amount"], both["price_effect"],
                       rtol=0, atol=1e-6)


@pytest.mark.parametrize("column", list(cd.CONTRIBUTION_DIMENSIONS.values()))
def test_contributions_add_up(column):
    data = random_spending()
    total = cd.volume_price(data).set_index("base_month")["change"]
    detail = cd.contribution(data, column)
    summary = cd.contribution_summary(detail).set_index("base_month")
    assert np.allclose(detail.groupby("base_month")["change"].sum(), total)
    assert np.allclose(detail.groupby("base_month")["contribution_pct"].sum(), 100)
    assert np.allclose(summary["increase"] + summary["decrease"], total)
    assert (summary["increase"] >= 0).all() and (summary["decrease"] <= 0).all()


def test_contribution_is_empty_when_total_does_not_move():
    detail = cd.contribution(spending([(202601, "종로구", "한식", "30대", 100, 1),
                                       (202601, "중구", "한식", "30대", 100, 1),
                                       (202602, "종로구", "한식", "30대", 150, 1),
                                       (202602, "중구", "한식", "30대", 50, 1)]), "district")
    assert detail["contribution_pct"].isna().all()
    assert sorted(detail["change"]) == [-50, 50]


def test_previous_month_is_calendar_month():
    """해가 바뀌면 12월과 비교. 2월이 빠지면 3월은 비교하지 않음 (1월과 비교하지 않음)."""
    data = spending([(month, "종로구", "한식", "30대", 1000, 10) for month in (202512, 202601, 202603)])
    assert list(cd.volume_price(data)["base_month"]) == [202601]


def test_daily_change_uses_month_length():
    """12월(31일) → 1월(31일) → 2월(28일) → 3월(31일). 하루 100원씩 똑같이 쓰면 하루 평균 변화는 0."""
    data = spending([(month, "종로구", "한식", "30대", days * 100, days)
                     for month, days in ((202512, 31), (202601, 31), (202602, 28), (202603, 31))])
    result = cd.volume_price(data).set_index("base_month")
    assert list(result["days"]) == [31, 28, 31]
    assert list(result["prev_days"]) == [31, 31, 28]
    assert np.allclose(result["daily_change_pct"], 0)
    assert result.loc[202602, "change"] == -300                # 합계로는 줄어 보임


def test_waterfall_runs_from_last_month_to_this_month():
    data = random_spending()
    steps = cd.waterfall(data)
    for _, one in steps.groupby("base_month"):
        assert list(one["step_label"]) == cd.WATERFALL_STEPS
        effects = one.iloc[1:4]
        assert effects["bar_start"].iloc[0] == pytest.approx(one["value"].iloc[0])
        assert effects["bar_end"].iloc[-1] == pytest.approx(one["value"].iloc[-1])


def test_example_figure_reads_synthetic_only_and_stacks_effects():
    assert change_examples.DATA_DIR.name == "synthetic"
    svg = change_examples.waterfall_svg([("건수 효과", 2.0), ("건당: 연령대 안", -0.5)], "예시")
    assert "전체 변화" in svg and "+1.50" in svg and "-0.50" in svg


def test_answer_key_mismatch_is_reported():
    data = spending([(202601, "종로구", "한식", "30대", 1000, 10), (202602, "종로구", "한식", "30대", 1500, 10)])
    answer = pd.DataFrame({"base_month": [202601, 202602], "province": ["서울특별시"] * 2,
                           "amount": [1000, 1500], "prev_month_amount": [None, 1000]})
    assert cd.compare_with_answer_key(cd.volume_price(data), answer) == []
    assert cd.compare_with_answer_key(cd.volume_price(data), answer.assign(amount=[1000, 1600]))


def test_spending_table_joins_names_and_merges_sex():
    frames = {
        "fct_card_spending_monthly": pd.DataFrame([
            {"base_month": 202601, "region_key": "k", "industry_code": 1, "age_group": "20대", "sex": sex,
             "amount": 100, "payment_count": 2} for sex in ("남성", "여성")]),
        "dim_region": pd.DataFrame([{"region_key": "k", "province": "서울특별시", "district": "종로구"}]),
        "dim_industry": pd.DataFrame([{"industry_code": 1, "industry_name": "한식"}]),
    }
    table = cd.spending_table(frames)
    assert table.to_dict("records") == [{"base_month": 202601, "province": "서울특별시", "district": "종로구",
                                         "industry_name": "한식", "age_group": "20대",
                                         "amount": 200.0, "payment_count": 4.0}]


@pytest.mark.integration
def test_synthetic_mart_adds_up_for_every_month_and_province():
    """실제 synthetic_mart로 모든 월 × 시도에서 분해 합 = 정답지의 전월 대비 변화 (DB가 없으면 건너뜀)."""
    try:
        warehouse = Warehouse.from_environment()
        with warehouse.connect() as connection:
            if connection.execute("SELECT to_regclass('synthetic_mart.mart_kpi_monthly')").fetchone()[0] is None:
                pytest.skip("synthetic_mart가 없음 (합성 dbt build 전)")
    except Exception as error:  # noqa: BLE001
        pytest.skip(f"PostgreSQL에 연결할 수 없음: {type(error).__name__}")

    frames = cd.tableau_export.read_mart(warehouse.connect, "synthetic_mart", tables=cd.SOURCE_TABLES)
    results = cd.decompose(frames)            # 정답지와 다르면 ValueError

    volume = results["change_volume_price"]
    assert np.allclose(volume["count_effect"] + volume["price_effect"], volume["change"], rtol=0, atol=0.01)
    mix = results["change_age_mix"]
    assert np.allclose(mix["within_effect"] + mix["mix_effect"], mix["price_change"], rtol=0, atol=1e-6)
    summary = results["change_contribution_summary"]
    expected = frames["mart_kpi_monthly"].dropna(subset=["prev_month_amount"])
    assert len(summary) == len(expected) * len(cd.CONTRIBUTION_DIMENSIONS)
    assert np.allclose(summary["increase"] + summary["decrease"], summary["total_change"], rtol=0, atol=0.01)
