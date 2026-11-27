<p align="center">
  <img src="docs/assets/banner.svg" alt="FootMemo — World Cup Memory AI" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/PyTorch-2.14-EE4C2C?logo=pytorch&logoColor=white" alt="PyTorch">
  <img src="https://img.shields.io/badge/CUDA-13.0-76B900?logo=nvidia&logoColor=white" alt="CUDA">
  <img src="https://img.shields.io/badge/Unsloth-QLoRA%204bit-1F6FEB" alt="Unsloth QLoRA">
  <img src="https://img.shields.io/badge/Qwen2.5-1.5B--Instruct-615CED?logo=huggingface&logoColor=white" alt="Qwen2.5-1.5B">
  <img src="https://img.shields.io/badge/OpenAI-gpt--4o--mini-412991?logo=openai&logoColor=white" alt="OpenAI gpt-4o-mini">
  <br>
  <img src="https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white" alt="Next.js">
  <img src="https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white" alt="TypeScript">
  <img src="https://img.shields.io/badge/Tailwind_CSS-4-06B6D4?logo=tailwindcss&logoColor=white" alt="Tailwind CSS">
  <img src="https://img.shields.io/badge/SQLite-SQLAlchemy%202-003B57?logo=sqlite&logoColor=white" alt="SQLite">
  <img src="https://img.shields.io/badge/status-설계%20완료%20·%20구현%20전-lightgrey" alt="status">
</p>

# FootMemo — World Cup Memory AI

> **MeMo (Memory as a Model)** 방식으로 FIFA 남자 월드컵(2002–2022) 지식을 소형 LLM의 **파라미터에 기억**시키고,
> 범용 LLM(Executive)이 그 모델을 지식 저장소처럼 **되물어 가며** 답하게 하는 프로젝트입니다.

- **Memory Model**: Qwen2.5-1.5B-Instruct를 Reflection QA로 4bit QLoRA 파인튜닝 (RTX 4060 8GB, 로컬)
- **Executive**: OpenAI gpt-4o-mini — 질문 분석 → Memory에 하위 질의(최대 3회) → 한국어 답변 종합
- **웹**: 누구나 질문하는 채팅 화면 + 관리자 페이지(통계 · AI 1차 검증 결과 최종 검수 · 실험 결과 · 학습 현황)
- **연구 질문**: 같은 월드컵 지식을 모델 파라미터에 저장했을 때, 정확도 · 비용 · 다단계 추론에서 어떤 특성을 보이는가?

> 현재 상태: **요구사항 · 아키텍처 설계 완료, 구현 전**입니다. 아래 수치·명령은 설계 기준이며 실측 결과가 아닙니다.

---

## 목차
1. [MeMo 방식 한눈에 보기](#1-memo-방식-한눈에-보기)
2. [아키텍처](#2-아키텍처)
3. [주요 기능](#3-주요-기능)
4. [실험 설계](#4-실험-설계)
5. [개발 환경 · 기술 스택](#5-개발-환경--기술-스택)
6. [디렉터리 구조](#6-디렉터리-구조)
7. [시작하기](#7-시작하기)
8. [데이터 · 라이선스](#8-데이터--라이선스)
9. [References](#9-references)

---

## 1. MeMo 방식 한눈에 보기

| 역할 | 담당 | 하는 일 |
|---|---|---|
| **Generator** | gpt-4o-mini | 원본 사실을 Reflection QA(5단계: 사실 추출 · 통합 · 검증 · 엔티티 역추론 · 문서 간 결합)로 변환 |
| **Memory** | Qwen2.5-1.5B + QLoRA | 월드컵 지식을 가중치에 기억. 하위 질의에 짧게 답함 (원본 문서 없이) |
| **Executive** | gpt-4o-mini | 질문 분석 · 엔티티 식별 → Memory에 반복 질의 → 답변 종합 · 불확실성 표시 |

```mermaid
flowchart LR
  Q["❓ 2018 우승국은 다음 대회에서 어떤 성적?"] --> E1["🧠 Executive<br/>엔티티 식별"]
  E1 -->|"하위 질의 1: 2018 우승국은?"| M1["💾 Memory (Qwen)"]
  M1 -->|"France"| E2["🧠 Executive<br/>추가 질의 판단"]
  E2 -->|"하위 질의 2: France의 2022 성적은?"| M2["💾 Memory (Qwen)"]
  M2 -->|"준우승"| E3["🧠 Executive<br/>답변 종합"]
  E3 --> A["✅ France는 2018년 우승, 2022년 준우승"]
```

---

## 2. 아키텍처

<p align="center">
  <img src="docs/assets/architecture.png" alt="FootMemo architecture" width="100%">
</p>

> 그림은 `docs/diagrams/arch.py`가 좌표를 직접 배치한 SVG(`docs/assets/architecture.svg`)로 그리고, `render_png.py`가 헤드리스 Chrome으로 PNG를 만듭니다. 재생성 방법은 [7. 시작하기](#7-시작하기) 참고.

### 2.1 프로세스 구성

| 프로세스 | 포트 | 역할 | GPU |
|---|---|---|---|
| Next.js | 3000 | 사용자 채팅 · 관리자 UI | — |
| Main API (FastAPI) | 8000 | 채팅 · 관리자 API, Executive, AI 검증, 비용 하드캡 | 사용 안 함 |
| Memory API (FastAPI) | 8011 | Qwen + QLoRA 어댑터 로드, 하위 질의 응답 | **소유** |
| TensorBoard | 6006 | 학습 로그 상세 | — |
| CLI `footmemo` | — | 데이터 · QA 생성 · 학습 · 평가 · 관리자 계정 | 학습/평가 시 **소유** |

- 모두 `127.0.0.1`에만 바인딩 (로컬 단일 사용자).
- **GPU는 한 번에 한 프로세스만** 사용합니다 (`run/gpu.lock`). 학습할 때는 Memory API만 내리면 되고, 그동안 채팅은 "불확실(memory_unavailable)"로 응답합니다.

### 2.2 오프라인 학습 파이프라인

```mermaid
flowchart LR
  R[("📦 Fjelstul raw")] --> P["🐍 ETL · 정규화"]
  P --> C[("🗄️ canonical.sqlite")]
  P --> EN["📇 entity_names.json"]
  C --> W["📝 지식 문서 *.md"]
  C --> T["🔒 테스트 질문 선정의 · 격리"]
  C --> S["🧮 SQL 사실 QA"]
  S --> G["🤖 Generator gpt-4o-mini<br/>표현 다양화 · 관계형 QA"]
  W --> G
  G --> V["✅ SQL 자동 검증 · 중복 제거"]
  V --> SP["✂️ 그룹 단위 분할<br/>test 교집합 0 검사"]
  T --> SP
  SP --> TR["🔥 Unsloth QLoRA SFT"]
  TR --> M["💾 adapter"]
  TR --> X["📈 metrics · TensorBoard"]
  M --> EV["📊 평가 CLI"]
  T --> EV
```

### 2.3 채팅 + AI 검증 흐름

```mermaid
sequenceDiagram
  participant B as 🌐 Browser
  participant N as ▲ Next.js :3000
  participant A as ⚡ Main API :8000
  participant L as 🤖 OpenAI (llm 래퍼)
  participant M as 💾 Memory :8011
  participant D as 🗄️ app.db
  B->>N: 질문
  N->>A: /api 프록시
  A->>L: 엔티티 식별 (영문 canonical 이름 JSON)
  A->>A: rapidfuzz로 이름 스냅
  loop 최대 3회 · 전체 60초
    A->>M: 하위 질의
    M-->>A: 답
    A->>L: 추가 질의 필요?
  end
  A->>L: 한국어 최종 답변 종합
  A->>D: 대화 · trace 저장
  A-->>B: 답변 + trace
  A-)L: (백그라운드) AI 1차 검증
  A->>D: 라벨 저장 (정답/오답/근거없음/부분정답)
  B->>A: 👍/👎 + 코멘트
```

---

## 3. 주요 기능

**사용자 화면 (로그인 없음)**
- 한국어 질문 → 최종 답변 + Executive가 Memory에 던진 하위 질의/응답 과정(trace) 표시
- 답변마다 👍/👎 + 코멘트 피드백

**관리자 페이지 (CLI로 만든 관리자 계정 로그인, 조회 · 검수 전용)**
- **통계**: 데이터셋(QA 유형/분할별 개수, 엔티티 커버리지) + 사용(질문 수, 평균/P95 지연, Memory 호출 수, 토큰 · 비용, 피드백 비율, 검증 라벨 분포)
- **검증**: 모든 채팅 답변을 AI(gpt-4o-mini)가 지식 문서 + Canonical 사실을 근거로 1차 라벨링 → 관리자가 최종 확정/수정
- **실험 결과**: 실험군별 지표 표 · 차트
- **학습 현황**: loss 그래프 · 진행률/ETA · peak VRAM (폴링) + TensorBoard 링크
- **피드백**: 👍/👎 · 기간 필터, 해당 trace · 검증 라벨과 함께 조회

**운영 안전장치**
- 외부 API 누적 비용 **$20 하드캡** — 모든 OpenAI 호출은 공통 래퍼를 거치며 초과 예상 시 호출 차단
- Memory · OpenAI 장애, timeout, 하드캡 도달 시 오류 대신 사유와 함께 "불확실" 응답

---

## 4. 실험 설계

같은 격리된 테스트 질문(최종 목표 500개)을 아래 방식에 똑같이 풀게 해 비교합니다.

| ID | 방식 | 확인하려는 것 |
|---|---|---|
| A | gpt-4o-mini 단독 | 학습 없이 GPT가 아는 수준 (기준점) |
| Qwen 원본 | 파인튜닝 전 Qwen 단독 | 하한 기준 |
| Qwen 학습본 | 파인튜닝 후 Qwen 단독 | 학습 자체의 효과 |
| E | Executive → Memory **1회** 질의 | 반복 질의 효과의 비교군 |
| F | Executive ↔ Memory **최대 3회** 반복 (= 웹 서비스 방식) | **MeMo 방식 검증** |
| H | Executive + 정답 근거 문서 제공 (Oracle) | 이상적 조건의 상한 |

**지표**: Exact Match · Token/Set F1 · Multi-hop Accuracy · Unsupported Claim Rate · Abstention Accuracy · Latency(평균/P95) · API 호출 수 · 토큰 · 비용 · Peak VRAM

**데이터 규모**: smoke(train 200~500 QA)로 전체 흐름 검증 → 중간 승인 → train 5,000 / val 500 / test 500

> 정확도 개선은 미리 보장되지 않습니다. 실측 전 수치는 결과로 보고하지 않습니다.

---

## 5. 개발 환경 · 기술 스택

### 5.1 개발 환경

| 항목 | 값 |
|---|---|
| OS | Windows + WSL2 Ubuntu 22.04 |
| GPU | NVIDIA RTX 4060 8GB (sm_89) |
| Python | 3.12 (deadsnakes) + venv + pip |
| Node.js | 24 LTS (nvm) |
| 컨테이너 | 사용 안 함 |

### 5.2 기술 스택

| 영역 | 기술 |
|---|---|
| 학습 · 추론 | PyTorch 2.14, Unsloth, Transformers 5.17, TRL 1.15, PEFT 0.22, bitsandbytes 0.50 |
| Memory Model | Qwen2.5-1.5B-Instruct · 4bit NF4 QLoRA (r=16, α=32, seq 1024, lr 2e-4, 3 epoch, seed 42 — 초기값) |
| LLM API | OpenAI gpt-4o-mini (Generator · Executive · Verifier · Judge) |
| 백엔드 | FastAPI, Uvicorn, SQLAlchemy 2 + Alembic, argon2 (관리자 비밀번호), httpx |
| 프론트엔드 | Next.js 16 (App Router) · TypeScript · Tailwind CSS 4 · shadcn/ui · Recharts |
| 데이터 | SQLite (Canonical 사실 · 앱 DB — 추후 MariaDB 이전 가능), pandas, rapidfuzz |
| 실험 관리 | 로컬 JSON/CSV + TensorBoard |
| 테스트 | pytest (GPU 테스트는 마커로 분리), `next build` · `tsc` · ESLint |

> 버전은 2026-11-28 PyPI/npm 기준 설계값입니다. GPU 런타임 동작은 환경 구성 단계에서 실측 후 이 표를 갱신합니다.

---

## 6. 디렉터리 구조

```text
FootMemo/
├── configs/            # training · evaluation · qa_generation · executive · pricing YAML, prompts/
├── data/               # (Git 제외) raw · processed · documents · reflection_qa · splits · app/app.db
├── src/footmemo/       # common ingestion preprocessing canonical wiki synthesis training memory
│                       # llm entities executive retrieval verification evaluation db api cli.py
├── migrations/         # Alembic
├── web/                # Next.js
├── scripts/            # run_api.sh · run_memory.sh · run_web.sh · run_tensorboard.sh
├── tests/              # pytest
├── models/             # (Git 제외) 어댑터 · 체크포인트
├── experiments/        # run_id별 metrics · TensorBoard 로그
├── reports/            # 데이터셋 통계 · 평가 리포트
└── docs/
    ├── harness/        # 요구사항 · 기술스택 · 아키텍처 설계 문서
    ├── assets/         # banner.svg · architecture.svg · architecture.png
    └── diagrams/       # arch.py · icons.json · render_png.py
```

---

## 7. 시작하기

> 구현 완료 후 실제 명령으로 갱신합니다. 현재는 설계 기준 절차입니다.

```bash
# 1) 시스템 패키지 (sudo)
sudo add-apt-repository -y ppa:deadsnakes/ppa && sudo apt update
sudo apt install -y python3.12 python3.12-venv python3.12-dev build-essential graphviz

# 2) Python 환경
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .

# 3) OpenAI 키: .env 파일에 직접 기입 (Git 제외)
cp .env.example .env   # OPENAI_API_KEY=...

# 4) 파이프라인 (CLI)
footmemo fetch-data && footmemo build-canonical && footmemo build-docs
footmemo define-tests && footmemo gen-qa && footmemo split
footmemo train && footmemo eval --groups A,QWEN_BASE,QWEN_FT,E,F,H
footmemo admin create <username>

# 5) 서비스
scripts/run_memory.sh & scripts/run_api.sh & scripts/run_web.sh
```

**아키텍처 그림 재생성**
```bash
python docs/diagrams/arch.py docs/assets/architecture.svg            # 표준 라이브러리만 사용
python docs/diagrams/render_png.py docs/assets/architecture.svg docs/assets/architecture.png
# PNG 변환은 Chrome/Edge 헤드리스 필요 (WSL에서는 Windows Chrome과 Windows 글꼴 Noto Sans KR 사용)
```

---

## 8. 데이터 · 라이선스

- 데이터: [Fjelstul World Cup Database](https://github.com/jfjelstul/worldcup) — 고정 커밋 `35a8667`의 README 표기는 CC BY-SA 4.0입니다(기획 문서에는 CC BY-NC-SA 4.0으로 기록되어 있어 상이). 취득 시 README 원문을 `data/raw/SOURCE.json`에 보존합니다.
- 용도: **비상업적 개인 연구**. 데이터셋 · 모델 공개 및 상업화 전 이용 조건을 별도로 검토합니다.
- README 그림의 각 로고 상표권은 해당 소유자에게 있습니다.

---

## 9. References

- **MeMo 논문** — *Memory as a Model*: <https://arxiv.org/pdf/2605.15156v2>
- **MeMo 공식 코드**: <https://github.com/arunv3rma/MeMo>
- Fjelstul World Cup Database: <https://github.com/jfjelstul/worldcup>
- Qwen2.5-1.5B-Instruct: <https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct>
- Unsloth: <https://github.com/unslothai/unsloth>

> 본 프로젝트는 MeMo 방법론을 월드컵 정형 데이터에 적용한 개인 연구 구현이며, SQL 기반 QA 생성과 8GB GPU용 QLoRA는 논문 원본 구현과 다른 변형입니다.
