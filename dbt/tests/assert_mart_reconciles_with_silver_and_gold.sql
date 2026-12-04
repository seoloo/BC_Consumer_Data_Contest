{#
  대사: Mart가 Silver · Gold와 같은 숫자를 담고 있나

  1. 결제 사실 표의 이용금액 · 건수 합계 = Silver 전체 합계 (지역 열쇠로 묶으면서 행이 새거나 겹치지 않았나)
  2. KPI 정답지의 이용금액 · 건수 합계 = 결제 사실 표 합계 (기준 표와 join하며 빠진 행이 없나)
  3. 진단 사실 표의 분석 대상 수 · 유형별 수 = gold_market_type (4유형을 붙이며 빠지거나 늘지 않았나)
  한 줄이라도 나오면 실패입니다.
#}
with silver as (
    select sum(amount) as amount, sum(payment_count) as payment_count from {{ ref('silver_card_spending') }}
),

fact as (
    select sum(amount) as amount, sum(payment_count) as payment_count from {{ ref('fct_card_spending_monthly') }}
),

kpi as (
    select sum(amount) as amount, sum(payment_count) as payment_count from {{ ref('mart_kpi_monthly') }}
),

diagnosis_types as (
    select market_type, count(*) as cases from {{ ref('fct_market_diagnosis') }}
    where is_analysis_target group by 1
),

gold_types as (
    select market_type, count(*) as cases from {{ ref('gold_market_type') }} group by 1
)

select '결제 사실 표 ≠ Silver' as problem from silver, fact
where silver.amount <> fact.amount or silver.payment_count <> fact.payment_count
union all
select 'KPI 정답지 ≠ 결제 사실 표' from fact, kpi
where fact.amount <> kpi.amount or fact.payment_count <> kpi.payment_count
union all
select '진단 사실 표 4유형 ≠ gold_market_type (' || coalesce(gold_types.market_type, diagnosis_types.market_type) || ')'
from gold_types
full join diagnosis_types using (market_type)
where gold_types.cases is distinct from diagnosis_types.cases
