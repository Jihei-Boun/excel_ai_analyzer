# Multi-file benchmark tables

`generate_datasets.py`는 여러 파일 문항에 쓰는 합성 표를 만듭니다. 문항은
`tests/benchmark/cases/multi.yaml`로 옮겨, 다른 문항과 같은 runner(`tests/benchmark/runner.py --live`)로
돌립니다. 표는 `tests/benchmark/generate_datasets.py`가 함께 만듭니다.
