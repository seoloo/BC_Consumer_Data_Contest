"""Tableau 내보내기: 계산 필드 식이 정답지와 같은지, 다르면 어디가 다른지 알려 주는지, CSV를 제대로 쓰는지."""

from decimal import Decimal

import pandas as pd
import pytest

from future_stress.ops import tableau_export
from future_stress.ops.tableau_export import (compare_with_answer_key, export, tableau_kpi, tidy_numbers,
                                              write_csvs)
from future_stress.storage.warehouse import Warehouse


def small_mart(months=(202601, 202602)):
    """서울 한 시군구 · 연령대 2개(그중 60대이상 하나) · 달 두 개짜리 mart."""
    rows = []
    for index, month in enumerate(months):
        rows += [{"base_month": month, "region_key": "서울|종로구", "industry_code": 1, "age_group": "20대",
                  "sex": "M", "amount": 1000 * (index + 1), "payment_count": 10},
                 {"base_month": month, "region_key": "서울|종로구", "industry_code": 1, "age_group": "60대이상",
                  "sex": "F", "amount": 500, "payment_count": 5}]
    return {
        "fct_card_spending_monthly": pd.DataFrame(rows),
        "dim_region": pd.DataFrame([{"region_key": "서울|종로구", "province": "서울특별시"}]),
        "dim_age_group": pd.DataFrame([{"age_group": "20대", "is_future_customer": False},
                                       {"age_group": "60대이상", "is_future_customer": True}]),
    }


def answer_key_for(frames, calendar_prev):
    """정답지 SQL과 같은 규칙(지난달 = 달력상 바로 전 달)으로 손으로 만든 정답지."""
    kpi = tableau_kpi(frames).drop(columns=["prev_month_amount", "amount_change_vs_prev_month"])
    kpi["prev_month_amount"] = kpi["base_month"].map(calendar_prev)
    kpi["amount_change_vs_prev_month"] = (kpi["amount"] / kpi["prev_month_amount"] - 1) * 100
    return kpi


def test_kpi_divides_sums_and_uses_previous_month():
    kpi = tableau_kpi(small_mart()).set_index("base_month")
    # 1월: 1000 + 500 = 1500원 / 15건, 2월: 2000 + 500 = 2500원 / 15건
    assert kpi.loc[202601, "amount_per_payment"] == pytest.approx(100)            # 1500 ÷ 15, 칸별 평균(100 · 100)이 아님
    assert kpi.loc[202602, "amount_per_payment"] == pytest.approx(2500 / 15)
    assert pd.isna(kpi.loc[202601, "prev_month_amount"])                        # 첫 달은 비움
    assert kpi.loc[202602, "amount_change_vs_prev_month"] == pytest.approx((2500 / 1500 - 1) * 100)
    assert kpi.loc[202602, "age_60_plus_amount_share"] == pytest.approx(500 / 2500 * 100)


def test_same_numbers_give_no_problems():
    frames = small_mart()
    answer = answer_key_for(frames, {202601: None, 202602: 1500})
    assert compare_with_answer_key(tableau_kpi(frames), answer) == []


def test_missing_month_is_reported():
    """3월이 빠지면 Tableau LOOKUP은 4월의 '지난달'로 2월을 쓰지만, 정답지는 비워 둠 → 알려 줘야 함."""
    frames = small_mart(months=(202602, 202604))
    answer = answer_key_for(frames, {202602: None, 202604: None})
    problems = compare_with_answer_key(tableau_kpi(frames), answer)
    assert problems and all("202604" in problem for problem in problems)
    assert any("prev_month_amount" in problem for problem in problems)


def test_export_stops_before_writing_when_numbers_differ(tmp_path, monkeypatch):
    frames = small_mart()
    wrong = answer_key_for(frames, {202601: None, 202602: 1500}).assign(amount=1)
    monkeypatch.setattr(tableau_export, "read_mart", lambda connect, schema: {**frames, "mart_kpi_monthly": wrong})
    with pytest.raises(ValueError, match="정답지와 다릅니다"):
        export(connect=None, dataset="합성", out_root=tmp_path)
    assert not any(tmp_path.iterdir())


def test_whole_decimals_are_written_without_point(tmp_path):
    frame = tidy_numbers(pd.DataFrame({"amount": [Decimal("1500"), Decimal("20")],
                                       "share": [Decimal("0.5"), Decimal("1.25")]}))
    written = write_csvs({"fct": frame}, tmp_path)
    path, rows = written["fct"]
    assert rows == 2
    assert path.read_text(encoding="utf-8").splitlines() == ["amount,share", "1500,0.5", "20,1.25"]


@pytest.mark.integration
def test_synthetic_mart_matches_answer_key(tmp_path):
    """실제 synthetic_mart를 파이프라인 계정으로 읽어 내보내기까지 (DB가 없으면 건너뜀)."""
    try:
        warehouse = Warehouse.from_environment()
        with warehouse.connect() as connection:
            if connection.execute("SELECT to_regclass('synthetic_mart.mart_kpi_monthly')").fetchone()[0] is None:
                pytest.skip("synthetic_mart가 없음 (합성 dbt build 전)")
    except Exception as error:  # noqa: BLE001
        pytest.skip(f"PostgreSQL에 연결할 수 없음: {type(error).__name__}")
    written = export(warehouse.connect, "합성", out_root=tmp_path)
    assert set(written) == set(tableau_export.MART_TABLES)
    assert all(rows > 0 for _, rows in written.values())
