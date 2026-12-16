# Tableau 화면

dbt `mart` 스키마를 Tableau로 보는 곳입니다. 지표 정의는 [KPI 정의서](../docs/metrics.md), 표, 열 설명은 [데이터 사전](../docs/warehouse/README.md), 이렇게 만든 이유는 [설계 기록 23](../docs/notes/23_tableau.md)에 있습니다.

## 1. CSV 내보내기

무료 Tableau Public은 PostgreSQL에 바로 붙지 못해서, mart 표를 CSV로 내보내 씁니다. 저장소 루트에서 한 줄씩 실행합니다.

```powershell
docker compose up -d
```

```powershell
.venv\Scripts\python -m future_stress.storage.bi_reader
```

```powershell
.venv\Scripts\python -m future_stress.ops.tableau_export --dataset 합성
```

- `tableau/data/synthetic/`에 표마다 CSV 한 개(8개)가 생깁니다. 원본은 `--dataset 원본` → `tableau/data/original/`.
- 내보내기 전에 아래 계산 필드와 같은 식을 파이썬으로 계산해 KPI 정답지(`mart_kpi_monthly`)와 맞춰 봅니다. 다르면 CSV를 쓰지 않고 다른 칸을 보여 줍니다.
- `tableau/data/`는 git에 올리지 않습니다.

> **Tableau Public에는 합성만 올립니다.** Public에 올린 통합 문서는 누구나 데이터까지 내려받을 수 있습니다. 원본 카드 결제 집계는 이 PC에서만 봅니다.

## 2. 데이터 연결 (관계)

Tableau Public → 연결 → 텍스트 파일 → `fct_card_spending_monthly.csv`를 열고, 같은 폴더의 나머지 CSV를 캔버스로 끌어와 아래처럼 잇습니다.

```text
fct_card_spending_monthly ─┬─ dim_month        base_month = base_month
  (결제 사실 표, 가운데)      ├─ dim_region       region_key = region_key ─── dim_analysis_area   analysis_area_key
                            ├─ dim_industry     industry_code = industry_code
                            └─ dim_age_group    age_group = age_group

fct_market_diagnosis ─┬─ dim_analysis_area  analysis_area_key = analysis_area_key
  (상권 진단 사실 표)     └─ dim_industry       industry_code = industry_code

mart_kpi_monthly        따로 둔 정답지. 화면 숫자를 맞춰 볼 때만 씀
```

- 사실 표 두 개는 단위가 달라(월 × 연령 × 성별 / 상권) 서로 직접 잇지 않습니다. 같은 기준 표(지역, 업종)를 함께 써서 같이 걸러지게 합니다.
- `base_month`는 숫자(예 202601)로 읽힙니다. 시간 축에는 `dim_month.month_start_date`(날짜)를 쓰고, 이름이 필요하면 `month_label`을 `month_order` 순서로 정렬합니다.

## 3. 계산 필드

[KPI 정의서](../docs/metrics.md)의 지표를 그대로 옮긴 것입니다. **비율은 늘 합계를 먼저 구하고 나눕니다** (칸별 비율을 평균 내지 않음).

| 이름 | 식 | 서식 | 메모 |
|---|---|---|---|
| 이용금액 | `SUM([amount])` | 숫자 `#,##0` | 개인 결제만 |
| 이용건수 | `SUM([payment_count])` | 숫자 `#,##0` | 사람 수가 아님 |
| 건당 이용금액 | `SUM([amount]) / SUM([payment_count])` | 숫자 `#,##0` | 객단가라고 부르지 않음 |
| 지난달 이용금액 | `LOOKUP(SUM([amount]), -1)` | 숫자 `#,##0` | 표 계산. 다음 방향: `month_start_date`, 시도 등은 구분 기준 |
| 전월 대비 증감률 | `SUM([amount]) / [지난달 이용금액] - 1` | 백분율 소수 2자리 | 첫 달은 비어 있음 |
| 60대 이상 비중 | `SUM(IF [is_future_customer] THEN [amount] END) / SUM([amount])` | 백분율 소수 2자리 | 미래 고객 = 60대 이상 |
| 연령대 비중 | `SUM([amount]) / TOTAL(SUM([amount]))` | 백분율 소수 1자리 | 표 계산. 다음 방향: `age_group` |
| 묶음 Future Stress | `SUM([stress_2040] * [industry_total_amount]) / SUM([industry_total_amount])` | 숫자 소수 2자리 | 큰 상권이 더 무겁게. 그냥 평균 내지 않음 |
| 분석 대상 수 | `SUM(IF [is_analysis_target] THEN 1 ELSE 0 END)` | 숫자 | 진단 표는 상권 한 줄씩. 원본 기준 176건 |
| 착시성장 비율 | `SUM(IF [market_type] = '착시성장형' THEN 1 ELSE 0 END) / SUM(IF [is_growing] THEN 1 ELSE 0 END)` | 백분율 소수 1자리 | 원본 기준 17 ÷ 26 = 65.4% |

**'지난달'의 함정.** `LOOKUP(…, -1)`은 달력상 전 달이 아니라 **화면에서 바로 앞 칸**을 봅니다. 어떤 달이 빠져 있으면 두 달 전과 비교하게 됩니다. 정답지(SQL)는 달력상 전 달이 없으면 비웁니다. 내보내기 단계에서 이 둘이 다르면 멈추므로, 내보내기가 통과했다면 지금 데이터에는 빠진 달이 없습니다.

## 4. 화면 구성 (지표 트리 순서)

| 페이지 | 질문 | 보여 줄 것 |
|---|---|---|
| 1. 개요 | 이번 달 숫자는? | KPI 카드(이용금액, 건당 이용금액, 전월 대비, 60대 이상 비중), 월별 추이 |
| 2. 왜 움직였나 | 많이 샀나, 비싸게 샀나, 누가 샀나 | 이용건수 × 건당 이용금액, 연령대 비중 변화, 시도 → 시군구 → 업종으로 내려가기 |
| 3. 미래 소비기반 | 지금 고객이 2040년에도 있나 | 4유형 건수, Stress × 성장률 산점도, 착시성장 비율 |
| 4. 상권 상세 | 이 상권은 왜 이 유형인가 | 선택한 상권의 연령대 구성, Stress, 전략 방향 |

### '2. 왜 움직였나' 폭포 차트

전월 대비 변화를 원인별로 나눈 CSV를 만듭니다. CSV 내보내기(1번)를 먼저 한 뒤 저장소 루트에서 실행합니다. DB를 띄우지 않았으면 끝에 `--source csv`를 붙입니다. ([설계 기록 24](../docs/notes/24_change_decomposition.md))

```powershell
.venv\Scripts\python -m future_stress.analysis.change_decomposition --dataset 합성
```

| 파일 (`tableau/data/synthetic/`) | 내용 | 쓰는 곳 |
|---|---|---|
| `change_waterfall.csv` | 월 × 시도마다 다섯 줄: 지난달, 건수 효과, 연령대 안, 연령 구성, 이번 달 | 폭포 차트 |
| `change_volume_price.csv` | 건수 효과, 건당 금액 효과, 하루 평균 전월 대비(`daily_change_pct`) (`level`: 시도, 시군구, 업종) | 시군구, 업종으로 내려가기 |
| `change_age_mix.csv` | 연령대 안 효과, 구성 효과 (`level` 같음) | 건당 이용금액 설명 |
| `change_contribution.csv` | `dimension`(시군구, 업종, 연령대)별 `member`의 변화와 기여율 | 어디에서 늘고 줄었나 |
| `change_contribution_summary.csv` | 늘린 곳 합계, 줄인 곳 합계, 곳 수 | 위 차트의 제목 숫자 |

폭포 차트 만들기 (`change_waterfall.csv`를 새 데이터 원본으로 연결):

1. 필터에 `base_month`, `province`를 두고 **하나씩만** 고릅니다.
2. 열에 `step_label` (정렬: `step_order`의 최솟값 오름차순), 행에 `SUM([bar_start])`.
3. 마크를 **Gantt 막대**로 바꾸고 크기에 `SUM([value])`, 색에 `SUM([value]) > 0`을 둡니다. 레이블은 `SUM([value])`.
4. 지난달, 이번 달 막대는 효과보다 수십 배 커서 효과가 작게 보입니다. 원인만 볼 때는 `step_order` 2 ~ 4로 거릅니다.

`change_volume_price`, `change_age_mix`를 쓸 때는 `level`을 하나만 고릅니다. 섞으면 두 번 더해집니다. 합성 데이터의 분해 결과는 화면 확인용이며 해석하지 않습니다.

## 5. 맞춰 보기

화면을 고친 뒤에는 한 번씩 확인합니다.

1. 달 하나, 시도 하나를 고르고 이용금액, 건당 이용금액, 전월 대비 증감률, 60대 이상 비중을 적습니다.
2. `mart_kpi_monthly.csv`에서 같은 달, 같은 시도 줄과 비교합니다. 증감률, 비중은 정답지에서 이미 × 100이 되어 있습니다.
3. 다르면 계산 필드가 틀린 것입니다 (SQL 쪽은 dbt 대사로 Silver와 맞춰 둠).

## 6. 파일 저장

- 통합 문서는 **`.twb`(텍스트, 데이터 없음)** 로 `tableau/`에 저장해 git에 올립니다. 변경 내역을 diff로 볼 수 있습니다.
- `.twbx`(데이터를 묶은 패키지)는 git에 올리지 않습니다. Tableau Public에 올릴 때만 씁니다.
