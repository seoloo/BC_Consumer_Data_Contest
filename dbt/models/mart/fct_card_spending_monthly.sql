{#
  [Mart · 사실 표] 월 × 지역 × 업종 × 연령대 × 성별 결제 · Power BI의 중심 표

  Silver와 같은 행이지만 지역을 region_key 하나로 묶어 기준 표들과 잇습니다.
  분석 기간만이 아니라 Silver에 쌓인 모든 달을 담습니다 (추이를 봐야 하므로).
  비율(건당 이용금액, 비중)은 여기 넣지 않습니다. 미리 나눈 값은 더하면 틀리므로 화면이 합계를 먼저 구해 나눕니다.
#}
select
    base_month,
    province || ' ' || district as region_key,
    industry_code,
    age_group,
    sex,
    sum(amount)                 as amount,
    sum(payment_count)          as payment_count
from {{ ref('silver_card_spending') }}
group by 1, 2, 3, 4, 5
