"""상권 단위 A/B 실험 설계: 배정, 균형 확인, 검정력(MDE), CUPED, A/A 테스트. (기록: docs/notes/25_experiment_design.md)

가정하는 실험: 착시성장형 상권에 지원 전략(예: 카드사 제휴 할인)을 시행하면 이용금액이 늘어나는가.
개인 단위 기록이 없어서 실험 단위는 상권(시도 × 시군구 × 업종, 진단표의 analysis_area_key × industry_code)입니다.
실제로 시행하지 않았으므로, 아무 처치도 없던 2026년 1 ~ 6월 자료에 가짜 효과를 넣어 설계가 쓸 만한지 점검합니다.

주 지표 (이유는 설계 기록 25)
    기간 평균 '하루 평균 이용금액'의 로그. 시행 전 = 1 ~ 3월, 시행 후 = 4 ~ 6월.
    - 하루 평균이라 달 길이(28 ~ 31일) 효과가 빠집니다.
    - 로그라서 군 간 차이 exp(효과) - 1 이 곧 '이용금액이 몇 % 늘었나'입니다.
    - 전월 대비 변화율은 사슬로 이어져 한 달의 충격이 두 번 들어가고, 여러 달 평균을 내기 어려워 고르지 않았습니다.
    가드레일: 하루 평균 이용건수, 건당 이용금액 (둘 다 로그, 합계끼리 나눔). 로그 이용금액 = 로그 건수 + 로그 건당 금액이라
    주 지표의 효과는 두 가드레일 효과의 합입니다.

추정량 세 가지 (결과에 늘 나란히 둡니다)
    a. 시행 후 수준만       y = 시행 후
    b. 이중차분             y = 시행 후 - 시행 전          (θ = 1 로 고정)
    c. CUPED                y = 시행 후, 공변량 = 시행 전   (θ 를 자료로 추정)
    상권 크기 차이(로그 수준의 표준편차가 변화량의 10배쯤)는 b 만으로도 거의 다 빠집니다. 그래서 CUPED 의 몫은
    '시행 후 수준 대비'가 아니라 'b 대비 추가 감소'로 말해야 합니다.
    세 추정량 모두 층(시도) 고정효과를 넣은 회귀입니다. 층화 배정을 하고 분석에서 층을 무시하면 A/A 거짓 양성이 α보다 낮아집니다.

실행 (저장소 루트에서)
    .venv\\Scripts\\python -m future_stress.analysis.experiment_design --dataset 합성 --source csv
    .venv\\Scripts\\python -m future_stress.analysis.experiment_design --dataset 원본 --source csv
"""

import argparse
import calendar
import math

import numpy as np
import pandas as pd
import psycopg
from scipy import optimize, stats

from ..io_utils import read_env_value
from ..ops import tableau_export
from ..storage.warehouse import Warehouse

SOURCE_TABLES = ["fct_card_spending_monthly", "dim_region", "fct_market_diagnosis"]

PRE_MONTHS = (202601, 202602, 202603)       # 시행 전 90일
POST_MONTHS = (202604, 202605, 202606)      # 시행 후 91일

ALPHA = 0.05
POWER = 0.80
SHARE = 0.5          # 대상군 비율
SEED = 2026
REPS = 2000

OLDER_AGE = "60대이상"

# 지표 이름 → 설명. 열 이름은 pre_<이름>, post_<이름> (모두 로그)
OUTCOMES = {"daily_amount": "하루 평균 이용금액 (주 지표)",
            "daily_count": "하루 평균 이용건수 (가드레일)",
            "amount_per_payment": "건당 이용금액 (가드레일)"}
PRIMARY = "daily_amount"

ESTIMATORS = {"post_only": "시행 후 수준만", "did": "이중차분", "cuped": "CUPED"}

# 모집단. σ 는 '분석 대상'에서 재고(상권이 충분히 많아 안정적), 나머지는 민감도로 봅니다.
POOLS = ["착시성장형", "분석 대상", "전체 상권"]
REFERENCE_POOL = "분석 대상"
ILLUSION_TYPE = "착시성장형"

BALANCE_COLUMNS = {"pre_daily_amount": "시행 전 하루 평균 이용금액(로그)",
                   "pre_daily_count": "시행 전 하루 평균 이용건수(로그)",
                   "pre_amount_per_payment": "시행 전 건당 이용금액(로그)",
                   "pre_trend": "시행 전 추세(마지막 달 - 첫 달, 로그)",
                   "pre_age60_share": "시행 전 60대 이상 비중"}
SMD_LIMIT = 0.1      # 표준화 평균 차이가 이보다 크면 '균형이 안 맞음'으로 보는 관례


# ===========================================================================
# 입력: mart 표 → 상권별 한 줄
# ===========================================================================

def days_in_month(base_month):
    return calendar.monthrange(*divmod(int(base_month), 100))[1]


def market_table(frames):
    """mart 표들을 한 표로: 달 × 상권(analysis_area_key × industry_code)별 이용금액, 건수, 60대 이상 금액.

    왜 region_key 가 아니라 analysis_area_key 인가: 진단표(fct_market_diagnosis)의 상권이 이 키라서
    착시성장형 상권과 그대로 맞고, 경기는 구가 시로 묶입니다.
    """
    spending = frames["fct_card_spending_monthly"].merge(
        frames["dim_region"][["region_key", "province", "analysis_area_key"]],
        on="region_key", how="left", validate="many_to_one")
    spending = spending.astype({"amount": float, "payment_count": float})
    spending["amount_60"] = spending["amount"].where(spending["age_group"] == OLDER_AGE, 0.0)   # 성별은 합침
    keys = ["base_month", "province", "analysis_area_key", "industry_code"]
    return spending.groupby(keys, as_index=False)[["amount", "payment_count", "amount_60"]].sum()


def _window(market, months, keys):
    """기간 합계. 하루 평균은 합계 ÷ 일수 (달 길이 효과를 뺌)."""
    total = market[market["base_month"].isin(months)].groupby(keys)[["amount", "payment_count", "amount_60"]].sum()
    days = sum(days_in_month(month) for month in months)
    return pd.DataFrame({"daily_amount": np.log(total["amount"] / days),
                         "daily_count": np.log(total["payment_count"] / days),
                         "amount_per_payment": np.log(total["amount"] / total["payment_count"]),
                         "age60_share": total["amount_60"] / total["amount"]})


def unit_table(frames, pre=PRE_MONTHS, post=POST_MONTHS):
    """실험 후보 상권표. 한 줄 = 한 상권, 키 순서로 정렬 (배정 재현성).

    - 시행 전, 후 모든 달에 결제가 있는 상권만 둡니다. 원본이 10건 이하 칸을 빼고 줘서 작은 상권은 달이 빠지는데,
      그런 상권은 로그를 못 구하고 실험에서도 지표가 불안정합니다. (선택 편향은 설계 기록 25에 적음)
    - 진단표의 market_type, is_analysis_target 을 붙입니다 (없는 상권은 빈 값, False).
    """
    market, months = market_table(frames), [*pre, *post]
    keys = ["province", "analysis_area_key", "industry_code"]
    market = market[market["base_month"].isin(months) & (market["amount"] > 0) & (market["payment_count"] > 0)]
    complete = market.groupby(keys).size() == len(months)

    before, after = _window(market, pre, keys), _window(market, post, keys)
    units = before.add_prefix("pre_").join(after.add_prefix("post_"))
    first, last = (market[market["base_month"] == month].set_index(keys) for month in (pre[0], pre[-1]))
    units["pre_trend"] = (np.log(last["amount"] / days_in_month(pre[-1]))
                          - np.log(first["amount"] / days_in_month(pre[0])))
    units = units[complete.reindex(units.index).fillna(False)].reset_index()

    diagnosis = frames["fct_market_diagnosis"][["analysis_area_key", "industry_code", "market_type",
                                                "is_analysis_target"]]
    units = units.merge(diagnosis, on=["analysis_area_key", "industry_code"], how="left", validate="one_to_one")
    units["is_analysis_target"] = units["is_analysis_target"].fillna(False).astype(bool)
    units["unit_key"] = units["analysis_area_key"] + "|" + units["industry_code"].astype(str)
    return units.sort_values("unit_key", ignore_index=True)


def pool_units(units, pool):
    """모집단 이름 → 그 상권들 (이미 키 순서)."""
    if pool == "착시성장형":
        return units[units["market_type"] == ILLUSION_TYPE].reset_index(drop=True)
    if pool == "분석 대상":
        return units[units["is_analysis_target"]].reset_index(drop=True)
    if pool == "전체 상권":
        return units
    raise ValueError(f"모르는 모집단: {pool}")


def read_csv_frames(folder):
    """DB 없이: tableau_export 가 만든 CSV 를 읽습니다."""
    return {table: pd.read_csv(folder / f"{table}.csv", encoding="utf-8") for table in SOURCE_TABLES}


# ===========================================================================
# 1. 배정: 시도별 층화 군집(상권) 무작위
# ===========================================================================

def assign_many(strata, reps, rng, share=SHARE):
    """층(정수 코드)마다 정확히 share 만큼을 대상군으로. 반복 × 상권의 True/False 행렬.

    왜 층화인가: 시도마다 수준과 추세가 달라서, 우연히 한쪽 군에 서울이 몰리면 효과처럼 보입니다.
    층 안에서 비율을 고정하면 그 차이가 설계 단계에서 사라집니다. 업종까지 나누면 17개짜리 풀에서 1 ~ 2개 층이 생겨 시도만 씁니다.
    층 크기 × share 가 정수가 아니면(홀수 층) 남는 하나는 반복마다 무작위로 한쪽에 보냅니다 (한쪽으로 치우치지 않게).
    """
    strata = np.asarray(strata)
    treat = np.zeros((reps, len(strata)), dtype=bool)
    for stratum in np.unique(strata):
        members = np.flatnonzero(strata == stratum)
        exact = len(members) * share
        base = math.floor(exact)
        count = base + (rng.random(reps) < exact - base)                     # 반복마다 대상군 수
        ranks = rng.random((reps, len(members))).argsort(axis=1).argsort(axis=1)
        treat[:, members] = ranks < count[:, None]
    return treat


def strata_codes(units):
    """시도 → 정수 층 코드 (이름 순)."""
    return pd.factorize(units["province"], sort=True)[0]


def assign(units, seed=SEED, share=SHARE):
    """한 번의 배정. 상권 키 → 대상군 여부.

    섞기 전에 키로 정렬하므로 입력 행 순서(DB 와 CSV 는 읽는 순서가 다름)가 달라도 같은 시드면 같은 배정입니다.
    """
    ordered = units.sort_values("unit_key", ignore_index=True)
    treat = assign_many(strata_codes(ordered), 1, np.random.default_rng(seed), share)[0]
    return pd.Series(treat, index=ordered["unit_key"], name="treated")


def balance_table(units, treat):
    """대상군과 대조군의 시행 전 지표 차이를 표준화 평균 차이(SMD)로. |SMD| < 0.1 이면 균형으로 봅니다.

    SMD = (대상군 평균 - 대조군 평균) ÷ √((대상군 분산 + 대조군 분산)/2). 단위가 달라도 비교할 수 있습니다.
    expected_sd 는 무작위 배정만으로 생기는 SMD 의 표준편차 √(1/대상군 수 + 1/대조군 수)입니다. 상권이 적으면 이 값이
    0.1보다 커서, 0.1 기준은 우연한 차이도 자주 넘습니다 (그래서 이 기준만으로 다시 뽑지 않음).
    """
    treat = np.asarray(treat, dtype=bool)
    rows = []
    for column, label in BALANCE_COLUMNS.items():
        values = units[column].to_numpy(float)
        a, b = values[treat], values[~treat]
        spread = math.sqrt((a.var(ddof=1) + b.var(ddof=1)) / 2) if len(a) > 1 and len(b) > 1 else float("nan")
        rows.append({"column": column, "label": label, "treated_mean": a.mean(), "control_mean": b.mean(),
                     "smd": (a.mean() - b.mean()) / spread if spread else float("nan"),
                     "expected_sd": math.sqrt(1 / len(a) + 1 / len(b)) if len(a) and len(b) else float("nan")})
    return pd.DataFrame(rows)


def balance_failure_rate(units, reps=REPS, seed=SEED, share=SHARE):
    """무작위로 배정했을 때 |SMD| > 0.1 인 지표가 하나라도 있는 배정의 비율.

    크면 '균형이 안 맞으면 다시 뽑기'가 자주 발동합니다. 다시 뽑기는 배정을 무작위로 두지 않게 되어
    검정의 p 값을 그대로 쓸 수 없어서(무작위화 검정으로 따로 계산해야 함) 이 설계는 쓰지 않고, 비율만 기록합니다.
    """
    treat = assign_many(strata_codes(units), reps, np.random.default_rng(seed), share).astype(float)
    n_treat = treat.sum(axis=1)
    n_control = len(units) - n_treat
    failed = np.zeros(reps, dtype=bool)
    for column in BALANCE_COLUMNS:
        values = units[column].to_numpy(float)
        mean_t = treat @ values / n_treat
        mean_c = (values.sum() - treat @ values) / n_control
        var_t = (treat @ values ** 2 / n_treat - mean_t ** 2) * n_treat / np.maximum(n_treat - 1, 1)
        var_c = ((values ** 2).sum() - treat @ values ** 2) / n_control - mean_c ** 2
        var_c = var_c * n_control / np.maximum(n_control - 1, 1)
        failed |= np.abs(mean_t - mean_c) / np.sqrt((var_t + var_c) / 2) > SMD_LIMIT
    return float(failed.mean())


# ===========================================================================
# 2. 추정: 층 고정효과 회귀 (세 추정량)
# ===========================================================================

def outcome_arrays(units, outcome):
    """추정량 이름 → (y, 공변량). y 는 효과가 들어가는 쪽(시행 후)을 기준으로 만듭니다."""
    pre, post = units[f"pre_{outcome}"].to_numpy(float), units[f"post_{outcome}"].to_numpy(float)
    return {"post_only": (post, None), "did": (post - pre, None), "cuped": (post, pre)}


def _demeaner(codes):
    """층 평균을 빼는 함수. 층 고정효과를 회귀에 넣는 것과 같습니다(Frisch-Waugh)."""
    onehot = np.eye(codes.max() + 1)[codes]
    counts = onehot.sum(axis=0)
    return lambda values: values - (values @ onehot / counts) @ onehot.T


def estimate(y, treat, codes, x=None):
    """y(상권, 또는 반복 × 상권) ~ 처치 + 층 [+ 공변량] 의 처치 계수.

    반환: 효과, 표준오차, p 값 (반복마다). 자유도 = 상권 수 - 층 수 - 1 [- 1].
    공변량을 쓰는 경우 θ 를 같은 자료에서 추정하므로 자유도를 하나 더 잃습니다.
    """
    demean = _demeaner(codes)
    t = demean(np.atleast_2d(treat).astype(float))
    y = demean(np.broadcast_to(y, t.shape).astype(float) if np.ndim(y) == 1 else np.asarray(y, float))
    n_strata = codes.max() + 1
    df = t.shape[1] - n_strata - 1 - (x is not None)
    stt, sty, syy = (t * t).sum(1), (t * y).sum(1), (y * y).sum(1)
    if x is None:
        beta = sty / stt
        ssr = syy - beta * sty
        variance = ssr / df / stt
    else:
        xx = demean(np.asarray(x, float)[None, :])
        sxx, stx, sxy = (xx * xx).sum(1), (t * xx).sum(1), (xx * y).sum(1)
        det = stt * sxx - stx ** 2
        beta = (sxx * sty - stx * sxy) / det
        gamma = (stt * sxy - stx * sty) / det
        ssr = syy - beta * sty - gamma * sxy
        variance = ssr / df * sxx / det
    se = np.sqrt(variance)
    return beta, se, 2 * stats.t.sf(np.abs(beta / se), df)


def residual_sigma(y, codes, x=None):
    """처치 효과가 없을 때 y 에 남는 상권 간 표준편차 (층 평균과, x 가 있으면 θ x 를 뺀 뒤).

    검정력 식의 σ 입니다. x 가 있으면 θ = Cov(y, x) ÷ Var(x) (층 안에서) 로 최소제곱 추정합니다.
    """
    demean = _demeaner(codes)
    y = demean(np.asarray(y, float)[None, :])[0]
    df = len(y) - (codes.max() + 1)
    if x is not None:
        x = demean(np.asarray(x, float)[None, :])[0]
        y = y - (y @ x) / (x @ x) * x
        df -= 1
    return float(math.sqrt((y @ y) / df))


def cuped_theta(units, outcome=PRIMARY):
    """CUPED 의 θ = Cov(시행 후, 시행 전) ÷ Var(시행 전). 층 안에서 두 군을 합쳐 추정합니다 (처치 전 자료만 쓰이므로 편향 없음)."""
    codes = strata_codes(units)
    demean = _demeaner(codes)
    y = demean(units[f"post_{outcome}"].to_numpy(float)[None, :])[0]
    x = demean(units[f"pre_{outcome}"].to_numpy(float)[None, :])[0]
    return float(y @ x / (x @ x))


def sigma_table(units, outcome=PRIMARY):
    """세 추정량의 σ 와 분산 감소율.

    분산 감소율(%) = 1 - σ²(그 추정량) ÷ σ²(비교 기준). 두 가지를 둡니다.
      did_vs_post   이중차분이 시행 후 수준만 쓸 때보다 줄인 몫  (대부분 상권 크기 차이를 뺀 몫)
      cuped_vs_did  CUPED 가 이중차분보다 더 줄인 몫             (CUPED 고유의 몫, 헤드라인 숫자)
    """
    codes = strata_codes(units)
    sigma = {name: residual_sigma(y, codes, x) for name, (y, x) in outcome_arrays(units, outcome).items()}
    return {"sigma": sigma,
            "did_vs_post": 1 - sigma["did"] ** 2 / sigma["post_only"] ** 2,
            "cuped_vs_did": 1 - sigma["cuped"] ** 2 / sigma["did"] ** 2,
            "theta": cuped_theta(units, outcome),
            "n": len(units), "n_strata": int(codes.max() + 1)}


# ===========================================================================
# 3. 검정력: 해석식 (정규 근사, 비중심 t)
# ===========================================================================

def _standard_error(sigma, n, share):
    return sigma * math.sqrt(1 / (n * share) + 1 / (n * (1 - share)))


def power(effect, sigma, n, share=SHARE, alpha=ALPHA, strata=1, covariates=0, exact=True):
    """실제 효과가 effect 일 때 양측 검정이 그것을 찾아낼 확률. n 은 두 군 합계.

    exact=True 는 비중심 t 분포, False 는 정규 근사입니다. 상권이 17개처럼 적으면 정규 근사가 검정력을 부풀립니다.
    자유도 = n - 층 수 - 1 - 공변량 수 (층이 하나, 공변량이 없으면 두 표본 t 검정의 n - 2).
    """
    shift = abs(effect) / _standard_error(sigma, n, share)
    if not exact:
        z = stats.norm.ppf(1 - alpha / 2)
        return float(stats.norm.sf(z - shift) + stats.norm.cdf(-z - shift))
    df = n - strata - 1 - covariates
    critical = stats.t.ppf(1 - alpha / 2, df)
    value = stats.nct.sf(critical, df, shift) + stats.nct.cdf(-critical, df, shift)
    return 1.0 if np.isnan(value) else float(value)           # 효과가 아주 크면 scipy 가 NaN 을 내는데, 검정력은 1


def mde(sigma, n, share=SHARE, alpha=ALPHA, power_target=POWER, strata=1, covariates=0, exact=True):
    """최소 검출 효과: 이 크기 이상의 진짜 효과를 power_target 의 확률로 찾아내는 가장 작은 효과 (로그 단위).

    정규 근사: (z(1-α/2) + z(검정력)) × SE. 정확: 위 power 가 power_target 이 되는 효과를 찾음.
    """
    normal = (stats.norm.ppf(1 - alpha / 2) + stats.norm.ppf(power_target)) * _standard_error(sigma, n, share)
    if not exact:
        return float(normal)
    search = lambda effect: power(effect, sigma, n, share, alpha, strata, covariates) - power_target   # noqa: E731
    return float(optimize.brentq(search, normal * 0.5, normal * 10))


def required_n(effect, sigma, share=SHARE, alpha=ALPHA, power_target=POWER, strata=1, covariates=0, exact=True):
    """effect(로그 단위)를 power_target 의 확률로 찾아내는 데 필요한 상권 수 (두 군 합계)."""
    z = stats.norm.ppf(1 - alpha / 2) + stats.norm.ppf(power_target)
    normal = z ** 2 * sigma ** 2 * (1 / share + 1 / (1 - share)) / effect ** 2
    if not exact:
        return math.ceil(normal)
    enough = lambda n: power(effect, sigma, n, share, alpha, strata, covariates) >= power_target   # noqa: E731
    low, high = max(strata + covariates + 3, 4), math.ceil(normal) + strata + covariates + 10
    while not enough(high):
        high *= 2
    while low < high:                                  # 검정력은 n 에 따라 늘어나므로 이분 탐색
        middle = (low + high) // 2
        low, high = (low, middle) if enough(middle) else (middle + 1, high)
    return low


def to_pct(log_effect):
    """로그 효과 → % 증가."""
    return (math.exp(log_effect) - 1) * 100


def mde_pct(sigma_info, estimator, n=None, n_strata=None, exact=True):
    """σ 정보(sigma_table 결과)와 상권 수 → MDE (%)."""
    n = n or sigma_info["n"]
    covariates = int(estimator == "cuped")
    return to_pct(mde(sigma_info["sigma"][estimator], n, strata=n_strata or sigma_info["n_strata"],
                      covariates=covariates, exact=exact))


# ===========================================================================
# 4. 시뮬레이션: 가짜 효과를 넣고 무작위 배정을 반복
# ===========================================================================

def simulate(units, effect_pct=0.0, outcome=PRIMARY, reps=REPS, seed=SEED, alpha=ALPHA, share=SHARE):
    """실제 시행 전, 후 자료에서 대상군의 시행 후 값에 effect_pct % 를 곱해 넣고, 배정을 reps 번 다시 뽑아 검정.

    effect_pct = 0 이면 A/A 테스트입니다 (효과가 없는 자료로 배정을 반복 → 거짓 양성 비율이 α 근처여야 함).
    반복 × 상권 행렬로 한 번에 계산합니다. 반환: 추정량별 기각 비율(= 검정력 또는 거짓 양성), 몬테카를로 오차, 평균 추정 효과(%).
    """
    codes = strata_codes(units)
    treat = assign_many(codes, reps, np.random.default_rng(seed), share)
    shift = math.log1p(effect_pct / 100) * treat
    rows = []
    for name, (y, x) in outcome_arrays(units, outcome).items():
        beta, _, p_value = estimate(y[None, :] + shift, treat, codes, x)
        rate = float((p_value < alpha).mean())
        rows.append({"estimator": name, "reject_rate": rate,
                     "mc_error": math.sqrt(max(rate * (1 - rate), 1e-12) / reps),
                     "mean_effect_pct": float(np.mean(np.expm1(beta)) * 100)})
    return pd.DataFrame(rows)


# ===========================================================================
# 5. 한 번에 보고서
# ===========================================================================

TARGET_EFFECTS_PCT = [1, 2, 3, 5, 10]


def window_sweep(frames, pools=("분석 대상", "착시성장형")):
    """시행 후 기간을 1 ~ 3개월로 줄여 가며(시행 전은 1 ~ 3월) CUPED, 이중차분의 MDE 를 비교. 기간을 늘리면 얼마나 좋아지나."""
    rows = []
    for post_length in (1, 2, 3):
        units = unit_table(frames, post=POST_MONTHS[:post_length])
        info = sigma_table(pool_units(units, REFERENCE_POOL))
        for pool in pools:
            members = pool_units(units, pool)
            n_strata = len(set(members["province"]))
            for estimator in ("did", "cuped"):
                rows.append({"post_months": post_length, "pool": pool, "estimator": estimator, "n": len(members),
                             "mde_pct": mde_pct(info, estimator, len(members), n_strata)})
    return pd.DataFrame(rows)


def design_report(frames, reps=REPS, seed=SEED):
    """모든 결과를 표로. 키: pools, sigma, mde, required, windows, guardrails, aa, power, balance."""
    units = unit_table(frames)
    pools = {name: pool_units(units, name) for name in POOLS}
    reference = sigma_table(pools[REFERENCE_POOL])

    # 모집단별 크기와, σ 를 '분석 대상'에서 잰 MDE (정확, 정규 근사). 각 모집단 자신의 σ 로 잰 MDE 는 민감도.
    pool_rows, mde_rows = [], []
    for name, members in pools.items():
        own = sigma_table(members) if len(members) > 5 else None
        n_strata = len(set(members["province"]))
        pool_rows.append({"pool": name, "n": len(members), "n_strata": n_strata})
        for estimator in ESTIMATORS:
            mde_rows.append({"pool": name, "estimator": estimator, "n": len(members),
                             "mde_pct": mde_pct(reference, estimator, len(members), n_strata),
                             "mde_pct_normal": mde_pct(reference, estimator, len(members), n_strata, exact=False),
                             "mde_pct_own_sigma": mde_pct(own, estimator, len(members), n_strata) if own else np.nan,
                             "cuped_vs_did": own["cuped_vs_did"] if own else np.nan})
    sigma_rows = [{"pool": name, "estimator": estimator, "sigma": info["sigma"][estimator],
                   "did_vs_post": info["did_vs_post"], "cuped_vs_did": info["cuped_vs_did"], "theta": info["theta"]}
                  for name, members in pools.items() if len(members) > 5
                  for info in [sigma_table(members)] for estimator in ESTIMATORS]

    required = [{"target_effect_pct": target, "estimator": estimator,
                 "n_total": required_n(math.log1p(target / 100), reference["sigma"][estimator],
                                       strata=reference["n_strata"], covariates=int(estimator == "cuped"))}
                for target in TARGET_EFFECTS_PCT for estimator in ESTIMATORS]

    guardrails = []
    for outcome in OUTCOMES:
        info = sigma_table(pools[REFERENCE_POOL], outcome)
        for estimator in ESTIMATORS:
            guardrails.append({"outcome": outcome, "estimator": estimator,
                               "mde_pct": mde_pct(info, estimator), "cuped_vs_did": info["cuped_vs_did"]})

    aa, checks = [], []
    for name, members in pools.items():
        if len(members) < 8:
            continue
        aa.append(simulate(members, 0.0, reps=reps, seed=seed).assign(pool=name))
        own = sigma_table(members)
        n_strata = len(set(members["province"]))
        for estimator in ESTIMATORS:                # 해석식 MDE 에서 시뮬레이션 검정력이 80% 근처인가
            effect = mde_pct(own, estimator, len(members), n_strata)
            result = simulate(members, effect, reps=reps, seed=seed + 1)
            row = result[result["estimator"] == estimator].iloc[0]
            checks.append({"pool": name, "estimator": estimator, "effect_pct": effect,
                           "simulated_power": row["reject_rate"], "mc_error": row["mc_error"]})
    balance = {name: balance_failure_rate(members, reps, seed) for name, members in pools.items() if len(members) > 8}

    return {"units": units, "pools": pd.DataFrame(pool_rows), "sigma": pd.DataFrame(sigma_rows),
            "mde": pd.DataFrame(mde_rows), "required": pd.DataFrame(required), "windows": window_sweep(frames),
            "guardrails": pd.DataFrame(guardrails), "aa": pd.concat(aa, ignore_index=True),
            "power": pd.DataFrame(checks), "balance_failure": balance}


# ===========================================================================
# 실행
# ===========================================================================

def load_frames(dataset, source):
    """db: 읽기 계정으로 mart 를 읽음. csv: tableau_export 가 만든 파일을 읽음."""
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
    parser = argparse.ArgumentParser(description="상권 단위 A/B 실험 설계: MDE, 필요한 상권 수, CUPED, A/A 테스트")
    parser.add_argument("--dataset", choices=list(tableau_export.DATASETS), default="합성")
    parser.add_argument("--source", choices=["db", "csv"], default="db",
                        help="db: PostgreSQL mart (기본), csv: tableau/data의 CSV (DB 없이)")
    parser.add_argument("--reps", type=int, default=REPS, help="시뮬레이션 반복 수")
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()

    report = design_report(load_frames(args.dataset, args.source), args.reps, args.seed)
    pd.options.display.float_format = "{:.3f}".format
    pd.options.display.width = 140
    print(f"{args.dataset} mart 상권 단위 A/B 실험 설계 (시행 전 {PRE_MONTHS[0]}~{PRE_MONTHS[-1]}, "
          f"시행 후 {POST_MONTHS[0]}~{POST_MONTHS[-1]}, α={ALPHA}, 검정력={POWER:.0%}, 반복 {args.reps}회)")
    for title, key in [("모집단", "pools"), ("σ 와 분산 감소율", "sigma"), ("MDE (%)", "mde"),
                       ("필요한 상권 수 (분석 대상의 σ)", "required"), ("시행 후 기간별 MDE (%)", "windows"),
                       ("가드레일 포함 MDE (%)", "guardrails"), ("A/A 거짓 양성 비율", "aa"),
                       ("해석식 MDE 에서 시뮬레이션 검정력", "power")]:
        print(f"\n[{title}]\n{report[key].to_string(index=False)}")
    print("\n[균형 실패 비율: 무작위 배정 중 |SMD| > 0.1 인 지표가 있는 배정]")
    for name, rate in report["balance_failure"].items():
        print(f"  {name}: {rate:.1%}")


if __name__ == "__main__":
    main()
