{#
  [Mart · 기준 표] 분석 지역 · Future Stress를 계산하는 지역 단위마다 한 줄

  결제는 시군구 단위인데 경기는 분석할 때 일반구를 시로 합칩니다('수원시 장안구' → '수원시').
  그래서 결제 쪽 지역(dim_region)과 진단 쪽 지역을 이 표로 이어 줍니다.
    결제 사실 표 → dim_region(시군구) → dim_analysis_area(분석 지역) ← 진단 사실 표
  서울 · 부산은 시군구 그대로, 경기는 시, 나머지 시도는 시군구 그대로(진단은 없음)입니다.
#}
select distinct
    analysis_area_key,
    province,
    analysis_area,
    has_future_stress
from {{ ref('dim_region') }}
