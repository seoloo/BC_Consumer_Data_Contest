{#
  [Mart · 정답지] 월 × 시도 KPI · docs/metrics.md의 결제 지표를 SQL로 미리 계산한 것

  Tableau 계산 필드가 같은 범위(달 · 시도)에서 이 표와 같은 숫자를 내야 합니다.
  화면 계산이 정의서와 어긋났는지 확인하는 기준이라, 정의서의 계산식을 그대로 옮겼습니다.
    건당 이용금액 = Σ 이용금액 ÷ Σ 이용건수 (칸별 건당 금액의 평균이 아님)
    전월 대비 증감률 = (이번 달 ÷ 지난달 − 1) × 100. '지난달'은 달력상 바로 전 달이라, 빠진 달이 있으면 비움
    60대 이상 비중 = 60대이상 이용금액 ÷ 전체 이용금액 × 100
#}
with monthly as (
    select
        spending.base_month,
        region.province,
        sum(spending.amount)                                                     as amount,
        sum(spending.payment_count)                                              as payment_count,
        sum(spending.amount) filter (where age.is_future_customer)               as age_60_plus_amount
    from {{ ref('fct_card_spending_monthly') }} as spending
    join {{ ref('dim_region') }} as region using (region_key)
    join {{ ref('dim_age_group') }} as age using (age_group)
    group by 1, 2
),

with_previous as (
    select current_month.*,
           previous_month.amount as prev_month_amount
    from monthly as current_month
    left join monthly as previous_month
        on previous_month.province = current_month.province
       and previous_month.base_month
           = to_char(to_date(current_month.base_month::text, 'YYYYMM') - interval '1 month', 'YYYYMM')::integer
)

select
    base_month,
    province,
    amount,
    payment_count,
    amount::double precision / nullif(payment_count, 0)                              as amount_per_payment,
    prev_month_amount,
    (amount::double precision / nullif(prev_month_amount, 0) - 1) * 100              as amount_change_vs_prev_month,
    coalesce(age_60_plus_amount, 0)::double precision / nullif(amount, 0) * 100      as age_60_plus_amount_share
from with_previous
