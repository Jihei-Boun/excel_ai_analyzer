# Multi-file benchmark cases

여러 파일을 함께 묻는 문항(`cases/*.yaml`)과 합성 표(`datasets/`, `generate_datasets.py`)입니다.
`evaluate.py`·`semantic_compare.py`는 결과 표를 기대 결과와 비교합니다 (`test_evaluator.py`).

이 문항을 돌리던 통합 파이프라인 runner는 그 파이프라인과 함께 없어졌습니다. 지금은 표 여러 개도
단계 엔진이 답하므로, 이 문항들은 `tests/benchmark`의 `inputs` 형식으로 옮겨 같은 runner로 돌리는 것이
다음 작업입니다.

```bash
python -m tests.benchmark_multi.generate_datasets
pytest tests/benchmark_multi/
```
