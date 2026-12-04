-- [Mart · 기준 표] 업종 · 업종 코드마다 한 줄. 원본에서 코드 하나에 이름이 하나뿐인지는 schema.yml의 unique 테스트가 확인합니다.
select distinct industry_code, industry_name
from {{ ref('silver_card_spending') }}
