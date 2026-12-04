{#
  [Mart · 사실 표] 상권 진단 · Future Stress를 계산한 상권(분석 지역 × 업종)마다 한 줄

  gold_future_stress(Stress를 계산한 모든 상권)에 gold_market_type(상위 25% 분석 대상과 4유형)을 붙입니다.
  분석 대상이 아닌 상권도 남겨 두어, 화면에서 '대상 밖 상권과 비교'를 할 수 있게 합니다.
#}
select
    stress.province || ' ' || stress.district   as analysis_area_key,
    stress.industry_code,
    stress.main_age_group,
    stress.main_age_share,
    stress.industry_total_amount,
    stress.age_concentration,
    stress.is_complete_6_months,
    stress.avg_monthly_change,
    stress.change_first_to_last_month,
    stress.rising_months,
    stress.stress_2035,
    stress.stress_2040,
    targets.province is not null                as is_analysis_target,
    targets.is_growing,
    targets.market_type,
    market_types.strategy
from {{ ref('gold_future_stress') }} as stress
left join {{ ref('gold_market_type') }} as targets
    using (province, district, industry_code, industry_name)
left join {{ ref('market_types') }} as market_types
    on targets.market_type = market_types.market_type
