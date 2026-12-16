{#
  [Mart · 기준 표] 지역 · 결제가 있는 시도 × 시군구마다 한 줄

  region_key: 사실 표와 잇는 열쇠 (시도 + 시군구). 열 하나면 Tableau에서 관계를 걸 때 열 한 쌍만 고르면 됩니다.
  analysis_area: 분석 지역 (경기는 시, 나머지는 시군구) · 진단 표와 이을 때 씀
  has_future_stress: 장래인구를 붙여 Future Stress를 계산하는 시도(서울 · 부산 · 경기)인지
#}
with regions as (
    select distinct province, district from {{ ref('silver_card_spending') }}
),

with_area as (
    select province, district,
           case when province = '경기도' then {{ to_parent_city('district') }} else district end as analysis_area
    from regions
)

select
    province || ' ' || district                                as region_key,
    province,
    district,
    analysis_area,
    province || ' ' || analysis_area                           as analysis_area_key,
    province in ('서울특별시', '부산광역시', '경기도')          as has_future_stress
from with_area
