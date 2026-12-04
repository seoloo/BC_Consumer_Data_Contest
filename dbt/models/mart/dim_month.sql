{#
  [Mart · 기준 표] 달 · 결제가 있는 달마다 한 줄

  Power BI가 '2026-01'처럼 읽기 쉬운 이름과 순서, 분석 기간에 드는지를 이 표에서 가져갑니다.
  달 순서(month_order)가 있어야 화면에서 글자 순이 아니라 시간 순으로 정렬됩니다.
#}
{% set months = analysis_months() %}

with months as (
    select distinct base_month from {{ ref('silver_card_spending') }}
)

select
    base_month,
    base_month / 100                                        as year,
    base_month % 100                                        as month,
    to_char(to_date(base_month::text, 'YYYYMM'), 'YYYY-MM') as month_label,
    to_date(base_month::text, 'YYYYMM')                     as month_start_date,
    row_number() over (order by base_month)                 as month_order,
    base_month in ({{ months | join(', ') }})               as is_in_analysis_window
from months
