{#
  [Mart · 기준 표] 연령대 6개 · ref.age_groups에 KPI용 표시를 더한 것

  is_future_customer: 60대이상. 서울 · 부산 · 경기 모두 2040년까지 인구가 늘어나는 연령대가 이것뿐이라
  미래 고객으로 봅니다 (docs/metrics.md '60대 이상 비중').
#}
select
    age_group,
    sort_order,
    age_group = '60대이상' as is_future_customer
from {{ ref('age_groups') }}
