# Excel AI Analyzer

> 엑셀 파일을 올리고 자연어로 질문하면, 표로 된 분석 결과를 돌려주는 웹 앱입니다.

## 프로젝트 소개

엑셀 분석은 대부분 같은 작업의 반복입니다. 필요한 행을 고르고, 합계·평균을 내고, 비율을 계산하고, 보기 좋게 행과 열을 바꿉니다.
Excel AI Analyzer는 이 작업을 **질문 한 줄**로 대신하는 것을 목표로 합니다.

- **질문은 자연어로:** "연구활동비 항목들의 실행예산 합계 평균을 구해줘"
- **숫자는 코드로:** LLM은 표를 보며 pandas 코드를 한 단계씩 쓰고, 숫자는 그 코드를 실행해서 얻습니다. 답 표는 LLM이 타이핑한 값이 아니라 실행 결과입니다.
- **결과는 바로 쓸 수 있게:** 결과 표 아래 버튼으로 엑셀(xlsx)을 내려받을 수 있습니다.
- **데이터는 밖으로 나가지 않게:** 오픈 모델(기본 `gemma4:31b`)을 직접 운영하는 장비에서 [Ollama](https://ollama.com/)로 실행합니다. 외부 API를 쓰지 않습니다.

특정 업무나 표 모양에 맞춘 규칙을 두지 않습니다. 어떤 행이 머리글·소계·메모인지, 질문을 어떻게 풀지는 LLM이 판단하고, 코드는 그 판단이 사실과 맞는지만 확인합니다.

## Preview

### 🏠 메인 화면
![Main Screen](./docs/images/preview-main.png)

### 📂 파일 업로드
![File Upload](./docs/images/preview-upload.png)

### 👀 데이터 미리보기
![Data Preview](./docs/images/preview-preview.png)

### 🤖 AI 분석 결과
![AI Analysis Result](./docs/images/preview-result.png)

## 무엇을 할 수 있나요

- 조건으로 행 고르기, 합계·평균·비율, 그룹별 집계, 정렬·상위 N개, 행과 열 바꾸기
- 여러 시트·여러 파일을 함께 보고 비교하거나 합치기
- 질문에 차트를 요청하면 막대·선·원 그래프로 그리기
- 질문이 애매하거나 필요한 자료가 표에 없으면 답을 지어내지 않고 되묻기
- 결과 표를 엑셀(xlsx)로 내려받기, 화면 없이 CLI로 호출하기(분석·변환)

## 동작 방식

```mermaid
flowchart TD
    A[엑셀 업로드] --> B[표 구조 읽기<br/>LLM이 머리글·데이터 범위·소계 행 판단<br/>코드는 합이 맞는지만 확인]
    B --> C[질문]
    C --> D[LLM: 다음 행동 하나<br/>look · python · answer · ask]
    D -->|python| E[격리된 프로세스에서 pandas 코드 실행<br/>결과 표 또는 오류를 LLM에 보여줌]
    E --> D
    D -->|look| F[표의 일부를 더 보여줌]
    F --> D
    D -->|answer| G[답 표 + 설명 · 차트]
    D -->|ask| H[사용자에게 되묻기]
```

1. **표 구조 읽기:** xlsx를 열 때 LLM이 머리글 행, 데이터 범위, 소계·총계 행을 판단합니다. 코드는 표 밖에 숫자가 남지 않았는지, 소계·총계가 실제 합과 맞는지만 확인합니다. 확인을 통과하지 못하면 원래 셀 그대로 읽고 경고를 붙입니다.
2. **단계별 엔진** (`core/analysis/step_engine.py`): LLM은 한 번에 행동 하나를 JSON으로 고릅니다. `python` 행동의 코드는 운영체제 한도가 걸린 별도 프로세스(`core/analysis/sandbox.py`)에서 실행되고, LLM은 그 결과 표나 오류를 보고 다음 행동을 정합니다. 최대 24단계입니다.
3. **답:** `answer`는 지금까지 만든 표 하나를 답으로 고릅니다. 차트를 붙이면 코드는 열이 실제로 있고 숫자인지만 확인하며, 그릴 수 없으면 차트만 빼고 이유를 알립니다.
4. **입구 하나:** 웹 화면과 CLI가 모두 `core/answer.py`의 `ask()`를 거칩니다. 표 하나든 여러 개든 같은 엔진이 답합니다.

## 현재 한계

- **정확도:** 처음 보는 문항 묶음에서 아직 절반 안팎만 맞힙니다. 측정은 `tests/benchmark`(`runner.py --live`)로 하고, 결과는 `correct` / `honest_failure` / `flagged_wrong` / `silent_wrong` / `crash`로 나눠 봅니다.
- **되묻기:** 기본 `gemma4:31b`는 뜻이 여러 가지인 질문에도 되묻지 않고 한 가지 해석으로 답할 때가 많습니다.
- **표 구조 읽기:** LLM에는 위 40행·아래 15행만 보내므로 큰 표 중간의 소계는 놓칠 수 있습니다. 시트마다 보통 3~9초가 더 들며 `EXCEL_ANALYZER_STRUCTURE=off`로 끌 수 있습니다.
- **검증:** 엔진의 답은 사람이 정한 계획 검증을 거치지 않습니다. CLI 응답의 `validation_status`는 `not_run`입니다.

## Tech Stack

- **UI:** Streamlit
- **Backend:** Python 3.12, pandas, openpyxl / xlrd, PyYAML
- **LLM:** Ollama + 오픈 모델 `gemma4:31b` (질문에 답하기와 표 구조 읽기)
- **시각화:** matplotlib
- **Test / CI:** pytest, GitHub Actions

## Project Structure

```text
excel_ai_analyzer/
├── app.py                 # Streamlit 앱 진입점
├── core/
│   ├── answer.py          # 앱·CLI가 같이 쓰는 입구 (표 하나 또는 여러 개 → 답)
│   ├── analysis/          # 단계 엔진: 모델이 표를 보고 코드를 한 단계씩 실행해 답한다
│   ├── schema/            # 업로드 미리보기용 품질 진단
│   ├── io/                # 로딩·표 구조 읽기·export
│   ├── display/           # 차트 그리기
│   └── application/       # 화면 없이 호출하는 CLI (analyze · transform)
├── hermes/excel-analyzer/ # Hermes Agent skill (지침·연결 스크립트·설치 스크립트)
├── ui/                    # 업로드·미리보기·채팅·사이드바 화면
├── tests/                 # pytest 테스트
├── docs/                  # 문서·이미지
├── scripts/
├── .streamlit/config.toml
├── requirements.txt
└── run.sh
```

## Quick Start

**요구사항:** Python 3.12, Ollama 실행 중

```bash
# 1) 모델 받기
ollama pull gemma4:31b           # 질문에 답하고 표 구조도 읽는 모델

# 2) 설치
git clone https://github.com/Jihei-Boun/excel_ai_analyzer.git
cd excel_ai_analyzer
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3) 실행
./run.sh                       # 기본 포트 8502
STREAMLIT_PORT=8503 ./run.sh   # 다른 포트로 실행
```

### 환경 변수

분석에 쓸 모델(기본 `gemma4:31b`)과 Ollama 주소(기본 `http://localhost:11434`)는 환경 변수가 아니라 화면 왼쪽 사이드바에서 고릅니다. 기본값은 `core/constants.py`에 있습니다.

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `STREAMLIT_PORT` | `8502` | `run.sh` 실행 포트 |
| `EXCEL_ANALYZER_STRUCTURE` | (켜짐) | `off`이면 표 구조를 LLM으로 판단하지 않고 셀 그대로 읽음 |
| `EXCEL_ANALYZER_STRUCTURE_MODEL` | `gemma4:31b` | 표 구조를 판단할 모델 |
| `EXCEL_ANALYZER_OLLAMA_URL` | `http://localhost:11434` | 표 구조 판단에 쓸 Ollama 주소 |

### 화면 없이 호출하기

웹 화면 없이도 같은 엔진을 쓸 수 있습니다. JSON 요청(계약 1.0)을 표준 입력으로 넘깁니다.

- `operation: "analyze"` — 질문에 답한 표·설명·차트를 돌려줍니다.
- `operation: "transform"` — 질문대로 원본의 사본을 만듭니다. 원본 파일은 바꾸지 않습니다.
  - 값·수식, 행·열 넣기와 지우기(수식 참조와 병합이 엑셀처럼 따라감), 병합, 시트를 고칠 수 있고, 질문대로 만든 표를 새 시트로 붙일 수도 있습니다.
  - 차트, 그림, 조건부 서식, 데이터 유효성, 매크로, 서식(글꼴·채우기·테두리)은 바꾸거나 넣지 않습니다.
  - 사본을 고쳤으면 응답 `data.changes`에 무엇이 바뀌었는지 나옵니다. 모델의 말이 아니라 코드가 원본과 사본을 비교한 결과입니다: 바뀐 칸(`cells`), 따라 바뀐 수식 값(`followed`), 넣거나 지운 행·열, 병합, 시트, 새 수식 오류. 칸은 200개까지 나옵니다.
  - 수식 값을 다시 계산하는 데 LibreOffice를 씁니다. 없으면 `recalc_unavailable` 경고가 붙습니다.
  - 사본의 수식 칸에는 저장된 값이 없습니다. 엑셀은 파일을 열 때 다시 계산하지만, 저장된 값만 읽는 도구는 빈칸으로 봅니다(`formula_values_not_stored` 경고).

```bash
python -m core.application.cli < request.json
```

### 다른 에이전트에서 쓰기 (Hermes Agent)

[Hermes Agent](https://hermes-agent.nousresearch.com/docs)의 skill로 이 분석기를 부를 수 있습니다. 에이전트는 무엇을 물을지만 정하고, 계산은 이 분석기가 합니다.

- 구조와 요청·응답 형식: [`docs/development/hermes.md`](docs/development/hermes.md)
- 설치와 실행: [`hermes/excel-analyzer/README.md`](hermes/excel-analyzer/README.md)

### 테스트

```bash
pytest
```

## Roadmap

- [ ] 처음 보는 문항에서의 정확도 높이기 (측정 결과로 판단)
- [ ] CLI `timeout_seconds`를 실제 실행 시간 한도로 쓰기
- [ ] 더 큰 모델과 정확도·속도 비교
- [ ] Hermes skill 연결 정리

---

저장소: [Jihei-Boun/excel_ai_analyzer](https://github.com/Jihei-Boun/excel_ai_analyzer)
