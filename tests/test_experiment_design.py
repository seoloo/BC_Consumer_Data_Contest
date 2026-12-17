"""상권 단위 A/B 실험 설계: 검정력 공식(알려진 값), 배정 재현성, 표준화 평균 차이, 추정, CUPED, A/A, 합성 mart."""

import math

import numpy as np
import pandas as pd
import pytest
from scipy import stats

from future_stress.analysis import experiment_design as ed
from future_stress.storage.warehouse import Warehouse


# ---------------------------------------------------------------------------
# 검정력 공식: 교과서 값과 비교
# ---------------------------------------------------------------------------

def test_normal_mde_by_hand():
    """σ = 1, 군마다 100개: (1.96 + 0.8416) × √(1/100 + 1/100) = 0.3962."""
    assert ed.mde(1.0, 200, exact=False) == pytest.approx(0.3962, abs=1e-4)


@pytest.mark.parametrize("effect_size, normal_per_arm, exact_per_arm", [(0.5, 63, 64), (0.8, 25, 26)])
def test_required_n_matches_cohen_table(effect_size, normal_per_arm, exact_per_arm):
    """효과 크기 d = 0.5 이면 군마다 정규 근사 62.8 → 63, t 검정 64. d = 0.8 이면 24.5 → 25, 26 (Cohen 표)."""
    assert ed.required_n(effect_size, 1.0, exact=False) == 2 * normal_per_arm
    assert ed.required_n(effect_size, 1.0, exact=True) == 2 * exact_per_arm


def test_power_at_mde_is_target_and_at_zero_is_alpha():
    for n in (17, 60, 400):
        effect = ed.mde(1.0, n, strata=3, covariates=1)
        assert ed.power(effect, 1.0, n, strata=3, covariates=1) == pytest.approx(ed.POWER, abs=1e-6)
    assert ed.power(0.0, 1.0, 50) == pytest.approx(ed.ALPHA, abs=1e-9)


def test_small_samples_need_larger_effect_than_normal_approximation():
    """상권 17개에서는 정규 근사가 MDE 를 작게 잡음. 상권이 많아지면 둘이 거의 같음."""
    assert ed.mde(1.0, 17) > ed.mde(1.0, 17, exact=False) * 1.05
    assert ed.mde(1.0, 5000) == pytest.approx(ed.mde(1.0, 5000, exact=False), rel=1e-3)


def test_required_n_shrinks_with_effect_and_matches_mde():
    assert ed.required_n(0.1, 0.1) < ed.required_n(0.05, 0.1)
    n = ed.required_n(0.05, 0.1, strata=3)
    assert ed.mde(0.1, n, strata=3) <= 0.05 < ed.mde(0.1, n - 2, strata=3)     # 한 칸 줄이면 모자람


def test_to_pct_is_log_to_percent():
    assert ed.to_pct(math.log(1.05)) == pytest.approx(5.0)


# ---------------------------------------------------------------------------
# 가짜 상권표
# ---------------------------------------------------------------------------

def fake_units(n=120, seed=0, provinces=("서울", "부산", "경기")):
    """상권 크기 차이가 크고(sd 1.5) 시행 전, 후가 같이 움직이는(θ = 1) 상권표. 효과 없음."""
    random = np.random.default_rng(seed)
    size = random.normal(10, 1.5, n)
    units = pd.DataFrame({"unit_key": [f"area{i:04d}|1" for i in range(n)],
                          "province": [provinces[i % len(provinces)] for i in range(n)]})
    for outcome in ed.OUTCOMES:
        units[f"pre_{outcome}"] = size + random.normal(0, 0.05, n)
        units[f"post_{outcome}"] = size + random.normal(0, 0.05, n)
    units["pre_trend"] = random.normal(0, 0.05, n)
    units["pre_age60_share"] = random.uniform(0.1, 0.3, n)
    return units


# ---------------------------------------------------------------------------
# 배정
# ---------------------------------------------------------------------------

def test_assignment_is_reproducible_and_independent_of_row_order():
    units = fake_units()
    first = ed.assign(units, seed=7)
    assert first.equals(ed.assign(units, seed=7))
    shuffled = units.sample(frac=1, random_state=3).reset_index(drop=True)      # DB 와 CSV 는 읽는 순서가 다름
    assert ed.assign(shuffled, seed=7).equals(first)
    assert not ed.assign(units, seed=8).equals(first)


def test_assignment_splits_every_stratum_in_half():
    units = fake_units(n=121)                                    # 층 크기 41, 40, 40 → 홀수 층 하나
    treat = ed.assign(units, seed=1).reindex(units["unit_key"]).to_numpy()
    for province, members in units.groupby("province"):
        count = treat[members.index].sum()
        assert count in (math.floor(len(members) / 2), math.ceil(len(members) / 2))


def test_odd_stratum_remainder_goes_both_ways():
    """홀수 층의 남는 하나가 늘 같은 쪽으로 가면 대상군이 체계적으로 작아짐."""
    codes = np.zeros(5, dtype=int)
    counts = ed.assign_many(codes, 4000, np.random.default_rng(0)).sum(axis=1)
    assert set(counts) == {2, 3}
    assert counts.mean() == pytest.approx(2.5, abs=0.05)
    assert ed.assign_many(codes, 4000, np.random.default_rng(0)).mean(axis=0) == pytest.approx([0.5] * 5, abs=0.05)


def test_balance_table_smd_by_hand():
    """대상군 {1, 3}, 대조군 {2, 4}: 평균 차 -1, 각 표본분산 2 → SMD = -1/√2."""
    units = pd.DataFrame({column: [1.0, 2.0, 3.0, 4.0] for column in ed.BALANCE_COLUMNS})
    table = ed.balance_table(units, [True, False, True, False])
    assert table["smd"].iloc[0] == pytest.approx(-1 / math.sqrt(2))
    assert table["expected_sd"].iloc[0] == pytest.approx(1.0)


def test_smd_rule_trips_often_with_few_units():
    """무작위 배정만으로 |SMD| > 0.1 이 흔함 → 이 기준으로 다시 뽑지 않는 이유."""
    assert ed.balance_failure_rate(fake_units(n=60), reps=300) > 0.5
    assert ed.balance_failure_rate(fake_units(n=4000), reps=300) < 0.5


# ---------------------------------------------------------------------------
# 추정
# ---------------------------------------------------------------------------

def test_estimate_matches_two_sample_t_test_with_one_stratum():
    random = np.random.default_rng(1)
    y, treat = random.normal(size=30), np.arange(30) < 12
    beta, se, p_value = ed.estimate(y, treat[None, :], np.zeros(30, dtype=int))
    expected = stats.ttest_ind(y[treat], y[~treat], equal_var=True)
    assert beta[0] == pytest.approx(y[treat].mean() - y[~treat].mean())
    assert p_value[0] == pytest.approx(expected.pvalue)


def test_estimate_recovers_effect_with_strata_offsets():
    """층마다 수준이 다르고 효과 2 가 있는 잡음 없는 자료 → 층 고정효과가 있으면 정확히 2."""
    codes = np.repeat([0, 1, 2], 10)
    treat = np.tile([True, False], 15)
    y = np.array([0, 100, 500])[codes] + 2.0 * treat + np.random.default_rng(0).normal(0, 0.1, 30)
    beta, _, _ = ed.estimate(y, treat[None, :], codes)
    assert beta[0] == pytest.approx(2.0, abs=0.1)


def test_residual_sigma_by_hand():
    """층 하나, y = {1, 3}: 평균을 빼면 ±1, 제곱합 2, 자유도 1 → √2."""
    assert ed.residual_sigma(np.array([1.0, 3.0]), np.zeros(2, dtype=int)) == pytest.approx(math.sqrt(2))


# ---------------------------------------------------------------------------
# CUPED: 상권 크기 차이를 뺀 몫과 CUPED 고유의 몫을 나눠 봄
# ---------------------------------------------------------------------------

def test_difference_in_differences_removes_size_differences_and_cuped_adds_only_the_rest():
    """시행 후 = 시행 전 + 잡음 (θ = 1): 이중차분이 분산을 거의 다 줄이고 CUPED 는 더 줄일 게 없음."""
    info = ed.sigma_table(fake_units(n=600))
    assert info["did_vs_post"] > 0.99
    assert abs(info["cuped_vs_did"]) < 0.02
    assert info["theta"] == pytest.approx(1.0, abs=0.01)


def test_cuped_beats_difference_in_differences_when_theta_is_not_one():
    """시행 후 = 0.5 × 시행 전 + 잡음 (sd 0.1), 시행 전 sd 1: 이중차분은 못 줄이고 CUPED 는 96% 줄임."""
    random = np.random.default_rng(2)
    before = random.normal(0, 1, 4000)
    units = fake_units(n=4000)
    units["pre_daily_amount"] = before
    units["post_daily_amount"] = 0.5 * before + random.normal(0, 0.1, 4000)
    info = ed.sigma_table(units)
    assert info["theta"] == pytest.approx(0.5, abs=0.02)
    assert info["cuped_vs_did"] == pytest.approx(0.96, abs=0.02)        # 1 - 0.01 / 0.26
    assert info["sigma"]["cuped"] == pytest.approx(0.1, abs=0.01)


# ---------------------------------------------------------------------------
# A/A 와 가짜 효과 시뮬레이션
# ---------------------------------------------------------------------------

def rate(result, estimator):
    return float(result.set_index("estimator").loc[estimator, "reject_rate"])


def test_aa_false_positive_rate_is_near_alpha_for_every_estimator():
    """효과가 없는 자료에서 배정을 반복하면 거짓 양성이 α = 5% 근처 (층 고정효과를 넣어 분석했을 때)."""
    result = ed.simulate(fake_units(n=120), 0.0, reps=3000, seed=11)
    for estimator in ed.ESTIMATORS:
        assert rate(result, estimator) == pytest.approx(ed.ALPHA, abs=0.02)


def test_simulated_power_matches_analytic_mde():
    """해석식 MDE 만큼의 가짜 효과를 넣으면 시뮬레이션 검정력이 80% 근처."""
    units = fake_units(n=200, seed=4)
    info = ed.sigma_table(units)
    effect = ed.mde_pct(info, "did")
    result = ed.simulate(units, effect, reps=3000, seed=5)
    assert rate(result, "did") == pytest.approx(ed.POWER, abs=0.05)
    assert result.set_index("estimator").loc["did", "mean_effect_pct"] == pytest.approx(effect, rel=0.05)


def test_level_only_estimator_is_much_weaker_than_the_other_two():
    units = fake_units(n=200, seed=4)
    big = ed.simulate(units, 5.0, reps=500, seed=5)
    assert rate(big, "did") > 0.9 and rate(big, "cuped") > 0.9
    assert rate(big, "post_only") < 0.3


# ---------------------------------------------------------------------------
# mart 표 → 상권표
# ---------------------------------------------------------------------------

def mart_frames(rows):
    """(달, 구, 업종, 연령대, 성별, 금액, 건수) 목록 → mart 표들. 구마다 시도는 서울, 분석 지역은 '서울 구'."""
    spending = pd.DataFrame(rows, columns=["base_month", "region_key", "industry_code", "age_group", "sex",
                                           "amount", "payment_count"])
    regions = pd.DataFrame({"region_key": sorted(set(spending["region_key"]))})
    regions["province"] = "서울특별시"
    regions["analysis_area_key"] = regions["region_key"]
    diagnosis = pd.DataFrame({"analysis_area_key": ["서울 종로구"], "industry_code": [1],
                              "market_type": ["착시성장형"], "is_analysis_target": [True]})
    return {"fct_card_spending_monthly": spending, "dim_region": regions, "fct_market_diagnosis": diagnosis}


def test_unit_table_by_hand():
    """종로구: 1 ~ 3월 매일 1,000원(건당 100원), 4 ~ 6월 매일 1,100원 → 이용금액은 +10%, 로그 차이 ln 1.1."""
    rows = []
    for month in (*ed.PRE_MONTHS, *ed.POST_MONTHS):
        days = ed.days_in_month(month)
        daily = 1000 if month in ed.PRE_MONTHS else 1100
        rows += [(month, "서울 종로구", 1, "30대", sex, daily * days / 2, days / 2 * 10) for sex in ("남성", "여성")]
        rows.append((month, "서울 종로구", 1, "60대이상", "남성", daily * days, days * 10))
    # 중구: 5월이 없음 → 로그를 못 구해 제외
    rows += [(month, "서울 중구", 1, "30대", "남성", 5000, 50) for month in (*ed.PRE_MONTHS, 202604, 202606)]

    units = ed.unit_table(mart_frames(rows))
    assert list(units["unit_key"]) == ["서울 종로구|1"]
    row = units.iloc[0]
    assert row["pre_daily_amount"] == pytest.approx(math.log(2000))            # 하루 2,000원 (남녀 + 60대)
    assert row["post_daily_amount"] - row["pre_daily_amount"] == pytest.approx(math.log(1.1))
    assert row["pre_amount_per_payment"] == pytest.approx(math.log(100))
    assert row["post_daily_count"] == pytest.approx(math.log(20))
    assert row["pre_age60_share"] == pytest.approx(0.5)
    assert row["pre_trend"] == pytest.approx(0, abs=1e-9)                       # 하루 평균은 그대로
    assert row["market_type"] == "착시성장형" and bool(row["is_analysis_target"])


def test_month_length_does_not_change_daily_metric():
    """2월(28일)이 짧아도 하루 평균은 같아야 함. 합계로 비교하면 줄어 보임."""
    rows = [(month, "서울 종로구", 1, "30대", "남성", ed.days_in_month(month) * 100.0, 10.0)
            for month in (*ed.PRE_MONTHS, *ed.POST_MONTHS)]
    row = ed.unit_table(mart_frames(rows)).iloc[0]
    assert row["pre_daily_amount"] == pytest.approx(math.log(100))
    assert row["post_daily_amount"] == pytest.approx(row["pre_daily_amount"])


def test_pool_units_selects_by_market_type_and_target():
    units = fake_units(n=6)
    units["market_type"] = [ed.ILLUSION_TYPE, None, "구조취약형", ed.ILLUSION_TYPE, None, None]
    units["is_analysis_target"] = [True, True, True, False, False, False]
    assert len(ed.pool_units(units, "착시성장형")) == 2
    assert len(ed.pool_units(units, "분석 대상")) == 3
    assert len(ed.pool_units(units, "전체 상권")) == 6
    with pytest.raises(ValueError):
        ed.pool_units(units, "없는 모집단")


# ---------------------------------------------------------------------------
# 실제 합성 mart (DB 가 없으면 건너뜀)
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_synthetic_mart_design_report_runs_end_to_end():
    """합성 mart 로 보고서 전체. 숫자의 크기(결론)는 확인하지 않고, 구조와 약속(A/A, 검정력 계산의 일관성)만 확인."""
    try:
        warehouse = Warehouse.from_environment()
        with warehouse.connect() as connection:
            if connection.execute("SELECT to_regclass('synthetic_mart.fct_market_diagnosis')").fetchone()[0] is None:
                pytest.skip("synthetic_mart가 없음 (합성 dbt build 전)")
    except Exception as error:  # noqa: BLE001
        pytest.skip(f"PostgreSQL에 연결할 수 없음: {type(error).__name__}")

    frames = ed.tableau_export.read_mart(warehouse.connect, "synthetic_mart", tables=ed.SOURCE_TABLES)
    report = ed.design_report(frames, reps=600, seed=3)

    pools = report["pools"].set_index("pool")["n"]
    assert pools["착시성장형"] > 0 and pools["착시성장형"] <= pools["분석 대상"] <= pools["전체 상권"]
    assert (report["mde"]["mde_pct"] > 0).all()
    assert (report["mde"]["mde_pct"] >= report["mde"]["mde_pct_normal"] - 1e-9).all()          # t 는 정규보다 늘 크거나 같음
    # 이중차분이 시행 후 수준만 쓸 때보다 훨씬 좋음 (상권 크기 차이를 빼서)
    sigma = report["sigma"].set_index(["pool", "estimator"])["sigma"]
    assert (sigma.xs("did", level="estimator") < sigma.xs("post_only", level="estimator")).all()
    # A/A: 층 고정효과를 넣은 추정량의 거짓 양성이 α 근처 (모집단이 큰 경우)
    big = report["aa"][(report["aa"]["pool"] == "전체 상권")]
    assert (big["reject_rate"].between(0.02, 0.09)).all()
    # 해석식 MDE 의 시뮬레이션 검정력이 목표 80%에서 크게 벗어나지 않음
    assert report["power"]["simulated_power"].between(0.6, 0.95).all()
    required = report["required"].pivot(index="target_effect_pct", columns="estimator", values="n_total")
    assert (required.diff().dropna() < 0).all().all()                                      # 작은 효과일수록 더 많은 상권
    # 같은 시드면 배정이 같음 (DB 읽는 순서와 무관)
    units = report["units"]
    assert ed.assign(units, 5).equals(ed.assign(units.sample(frac=1, random_state=1), 5))
