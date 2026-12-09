# Benchmark

범용성을 **주장하지 않고 측정**하기 위한 harness입니다. 문항은 앱·CLI와 같은 입구
(`core.answer.ask`)로 돌립니다.

## Layout

```text
tests/benchmark/
  cases/                 # YAML 문항 (표 + 질문 + 기대 결과). multi.yaml은 여러 파일 문항
  datasets/              # 합성 xlsx (generate_datasets.py, heldout*.py로 다시 만들 수 있음)
  sources/               # held-out 묶음의 원본 표 (합성)
  heldout*.py            # held-out 묶음별 표 생성 스크립트와 설명
  schema.py              # 문항 형식
  evaluate.py            # 결과 표·답 문장 채점
  metrics.py             # 결과 분류·요약
  runner.py              # 실행
  test_suite.py          # 문항·표가 읽히는지 (CI)
  test_runner_inputs.py  # 표 여러 개·변환 문항이 앱과 같은 입구로 가는지, 가짜 모델로 (CI)
benchmark_results/       # 실행 결과 (저장소에 넣지 않음): latest.json, runs/<날짜>/<시각>.json
```

## 문항 형식

```yaml
id: sales_group_sum_001
dataset: sales_basic.xlsx          # 표 하나
# inputs:                          # 또는 표 여러 개 (시트 이름 / 파일 이름으로 엔진에 전달)
#   - {file: a.xlsx, sheet: 1월}
#   - {file: a.xlsx, sheet: 2월}
# operation: transform             # 변환 문항: 새 시트로 붙인 표를 채점
question: "상품별 매출 합계를 알려줘"
expected:
  expected_result:
    상품A: 225000
  expect_safe_failure: true        # 되묻기·거절이 맞는 답인 문항
  requirements: [...]              # 답을 읽어서 채점하는 기준
  manual_grade: true
```

## 결과 분류

`correct` / `honest_failure` / `flagged_wrong` / `silent_wrong` / `crash`.
틀린 답을 맞는 것처럼 내는 `silent_wrong`이 가장 나쁜 결과입니다.

## Commands

```bash
# 합성 표 다시 만들기
python -m tests.benchmark.generate_datasets

# 실제 모델로 실행 (Ollama 필요, 기본 pytest에 없음)
python -m tests.benchmark.runner --live --model qwen2.5-coder:32b
# 결과를 원하는 폴더에 (A/B 비교 등): --results-dir benchmark_results/<이름>/after
BENCHMARK_LIVE=1 pytest -m benchmark_live

# 두 결과 비교
python -m tests.benchmark.runner --compare benchmark_results/runs/<날짜>/<older>.json
```

계획 엔진에 정해 둔 계획을 넣어 돌리던 결정적 모드(`--deterministic`, `fixed_plan`)는 그 엔진과 함께
없어졌습니다. 문항 YAML에 남은 `fixed_plan`, `route`, `required_operations` 같은 항목은 지금 채점에 쓰이지 않습니다.

## Policy

측정 실패는 찾아낸 사실입니다. 점수를 올리려고 문항별 규칙을 넣지 않습니다.
held-out 묶음은 고치는 동안 열어 보지 않고, 고친 뒤 일반화를 확인할 때만 돌립니다.
