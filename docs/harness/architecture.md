# 아키텍처 설계 (G3 — 승인 대기)

- 상태: **v0 / G3 승인 대기**
- 입력: `docs/harness/requirements.md`(G1 승인본, D1~D21), `docs/harness/stack_candidates.md`(G2 승인, 하단 "G2 확정 결과"), `worldcup-memory-project.md`(WMP), `CLAUDE.md`
- 범위: 모듈 경계·데이터 흐름·프로세스·스키마 개요·API 목록·실패 모드까지 다룬다. 함수 시그니처·프롬프트 본문·필드 세부 타입은 Phase 4(스펙)에서 정한다.
- 표기: `미확인` = 실측·문서 확인 필요. `[Dn]`/`FR-nn`/`NFR-nn` = requirements.md ID. `[신규 Dxx]` = 이번 G2/G3 단계에서 생긴 결정(requirements.md 반영 필요, 12장).

---

## 1. 확정 기술스택 (버전)

버전 근거: 2026-11-28 PyPI/npm 메타데이터 + `pip install --dry-run --python-version 3.12 --only-binary=:all:` 해석 성공. **GPU 런타임 동작은 미확인(U-2)**.

### 1.1 시스템·런타임
| 구분 | 선택 | 비고 |
|---|---|---|
| OS | WSL2 Ubuntu 22.04.5, glibc 2.35 | 실측 |
| GPU | RTX 4060 8GB (sm_89), 드라이버 621.01 / CUDA UMD 13.5 | 실측 |
| Python | **3.12.x (deadsnakes PPA, apt `python3.12 python3.12-venv python3.12-dev`)** — 2026-10-26 기준 jammy용 `3.12.16-1+jammy1` 게시 | [신규 D13 변경] 사용자가 sudo로 설치. venv는 `python3.12 -m venv .venv`. 기존 `/usr/local/bin/python3.11`·`/usr/bin/python3` alternatives는 건드리지 않음. deadsnakes 빌드의 `_sqlite3`/`_lzma`/`_bz2` 포함 여부는 설치 후 확인(미확인) |
| 시스템 패키지 | `graphviz` (README 그림) | 사용자 apt 설치 |
| Node.js | 24 LTS via nvm v0.41.0, `.nvmrc`로 고정 | 설치 후 `which node npm`이 `~/.nvm/...`인지 확인(Windows npm 혼선 방지) |

### 1.2 Python 패키지 (requirements.txt에 `==` 고정, NFR-03)
| 영역 | 패키지 |
|---|---|
| 학습/추론 | torch 2.14.1(PyPI 기본, CUDA 13.0 번들; smoke 실패 시 cu126 인덱스로 전환), torchvision 0.29.2, triton 3.8.0, unsloth 2026.11.12, unsloth_zoo 2026.11.12, transformers 5.17.0, trl 1.15.0, peft 0.22.0, bitsandbytes 0.50.2, accelerate 1.16.0, datasets 4.8.5, xformers 0.0.36, torchao 0.18.0, cut-cross-entropy 25.1.1 |
| 로깅 | tensorboard 2.21.0 |
| 웹/DB | fastapi 0.165.0, uvicorn 0.54.0, sqlalchemy 2.1.9, alembic 1.20.1, httpx 0.29.0, argon2-cffi 25.1.0 |
| LLM | openai 3.60.0, tiktoken 0.14.0 |
| 데이터/매칭 | pandas 3.1.1, pyyaml 6.0.4, **rapidfuzz 3.14.6** [신규 D22] |
| 테스트/문서 | pytest 9.2.0, diagrams 0.25.1 |

### 1.3 프론트엔드 (`web/package.json`에 고정)
Next.js 16.4.x (App Router, TypeScript, React 19), Tailwind CSS 4.3.x, shadcn/ui(필요 컴포넌트만 복사), Recharts 3.11.x. 데이터 패칭은 `fetch` + 학습 현황 페이지 폴링 훅. 테스트 = `next build` + `tsc --noEmit` + ESLint.

---

## 2. 모듈 구성

Python 패키지 `footmemo`(src 레이아웃, `pip install -e .`)로 묶는다. 모듈 경계 = 의존 방향 규칙.

| 모듈 | 책임 | 주요 FR/NFR | GPU | 외부 API |
|---|---|---|---|---|
| `common` | 설정 로딩(env + YAML), 경로, 원자적 파일 쓰기(tmp→rename), seed, GPU 락 | NFR-03, NFR-09, NFR-02 | — | — |
| `ingestion` | Fjelstul 원본 취득·버전/라이선스 기록 | FR-01 | — | — |
| `preprocessing` | 2002~2022 필터·정규화 → `canonical.sqlite` 생성, 엔티티 이름 목록 export | FR-02, FR-03 | — | — |
| `canonical` | Canonical SQLite **읽기 전용** 접근(`mode=ro`), 사실 조회 SQL | FR-04 | — | — |
| `wiki` | Markdown 지식 문서 + 메타데이터 생성 | FR-05~07 | — | — |
| `synthesis` | 테스트 질문 선정의·격리, SQL QA 생성, Generator(gpt-4o-mini) 다양화·관계형 QA, SQL 자동 검증, 중복 제거, 그룹 분할, 학습 JSONL | FR-08~14, NFR-11 | — | ① qa_gen |
| `training` | Unsloth QLoRA SFT, metrics JSONL/CSV + TensorBoard 기록 | FR-15~17 | 소유 | — |
| `memory` | 모델 로드(베이스 4bit + 선택적 LoRA 어댑터)·생성 함수, Memory FastAPI 앱(8011) | FR-19 | 소유 | — |
| `llm` | **OpenAI 공통 래퍼**: 비용 하드캡 예약/확정, usage 기록, timeout/재시도 | NFR-07, D2 | — | 전부 경유 |
| `entities` | 엔티티 이름 목록 로드 + rapidfuzz 스냅 | [신규 D22] | — | — |
| `executive` | 엔티티 식별(JSON) → 스냅 → 하위 질의·Memory 호출 루프(≤3회, 60초) → 한국어 답변 종합. Memory는 인터페이스(`MemoryClient`)로 주입: HTTP 클라이언트(웹) / in-process(평가) | FR-20, FR-21, D15 | — | ④ executive |
| `retrieval` | AI 검증 근거 검색: 엔티티 → 지식 문서 + Canonical 사실 | FR-27, D8 | — | — |
| `verification` | AI 1차 검증(라벨 4종 D19), 미검증 재실행 | FR-27, NFR-10 | — | ② verify |
| `evaluation` | 실험군 A/Qwen 원본/Qwen 학습본/E/F/H 실행, 지표·리포트, 자동 채점 | FR-18, FR-31~33, FR-36 | 소유(Qwen 계열) | ③ eval |
| `db` | SQLAlchemy 모델·세션, Alembic 마이그레이션(`migrations/`) | FR-37, NFR-15 | — | — |
| `api` | 메인 FastAPI 앱(8000): 공개 채팅·피드백, 관리자 인증·조회·검수 | FR-22~30, FR-34, FR-35 | **금지** | (executive/verification 경유) |
| `cli` | 단일 진입점 `footmemo <subcommand>` | D9, D20 | 명령별 | 명령별 |

의존 규칙 (테스트로 강제 가능한 수준만):
1. `api`, `executive`, `verification`, `retrieval`는 `torch`/`transformers`를 import하지 않는다 → 메인 API는 GPU를 잡지 않음(NFR-02).
2. `executive`·`memory`는 `canonical`을 import하지 않는다(FR-04). `entities`는 Canonical이 아니라 ETL이 export한 **이름 목록 파일**만 읽는다(사실·관계 없음 — 12장 FR-04 개정 필요).
3. OpenAI 호출은 `llm` 래퍼만 한다(다른 모듈의 `openai` 직접 import 금지) → 하드캡 우회 불가.

---

## 3. 데이터 흐름

### 3.1 오프라인 학습 파이프라인 (CLI)
```mermaid
flowchart LR
  R[Fjelstul raw CSV<br/>data/raw/ + SOURCE.json] --> P[preprocessing]
  P --> C[(canonical.sqlite)]
  P --> EN[entity_names.json<br/>이름·타입·ID만]
  C --> W[wiki<br/>data/documents/*.md]
  C --> T[테스트 질문 선정의·격리<br/>data/splits/test_*.jsonl]
  C --> S1[SQL 사실 QA]
  S1 --> G[Generator gpt-4o-mini<br/>표현 다양화·관계형 QA]
  W --> G
  G --> V[SQL 자동 검증·중복 제거]
  V --> SP[그룹 단위 분할<br/>test 교집합 0 검사]
  T --> SP
  SP --> J[train/val JSONL messages]
  J --> TR[training Unsloth QLoRA]
  TR --> M[models/memory/run_id/adapter]
  TR --> X[experiments/run_id/<br/>metrics.jsonl · tb/]
  M --> EV[evaluation CLI]
  T --> EV
  C --> EV
  EV --> RP[reports/eval/run_id/*.json,csv]
```
- 테스트 질문은 학습 QA 생성 **이전에** 확정·격리(FR-13). 분할 단계가 교집합 0을 검사하고 위반 시 학습 파일을 쓰지 않는다(NFR-11).
- 고유명사(선수·팀·국가·감독)는 학습 QA에서 **영문 canonical 표기**, 본문은 한국어(예: "Brazil의 2002년 성적은?") [신규 D22].
- 규모: smoke(train 200~500) E2E → 중간 승인 게이트 → 5,000/500/500 (D11). 규모는 `configs/qa_generation.yaml` 값.
- 데이터셋 통계는 분할 단계가 `reports/dataset_stats.json`으로 씀(FR-26).

### 3.2 온라인 채팅 + 검증
```mermaid
sequenceDiagram
  participant B as Browser
  participant N as Next.js :3000
  participant A as Main API :8000
  participant L as llm 래퍼(OpenAI)
  participant M as Memory :8011
  participant D as app.db
  B->>N: POST /api/v1/chat {question}
  N->>A: rewrites 프록시
  A->>L: 엔티티 식별 + 하위 질의 (JSON, 영문 canonical 이름)
  A->>A: rapidfuzz 스냅 (미매칭 → 그대로 + trace "엔티티 미매칭")
  loop 최대 3회, 전체 60초
    A->>M: POST /api/v1/memory/query
    M-->>A: {answer, model_version}
    A->>L: 추가 질의 필요 판단
  end
  A->>L: 한국어 최종 답변 종합 (불확실성 표시)
  A->>D: chat_logs + trace_steps 저장
  A-->>B: {chat_id, status, answer, trace}
  A-)A: BackgroundTasks: 검증
  A->>A: retrieval(엔티티→지식 문서 + Canonical 사실)
  A->>L: AI 검증 (정답/오답/근거없음/부분정답)
  A->>D: verifications 갱신
  B->>N: POST /api/v1/chat/{id}/feedback
```
- 응답 `status`: `answered` | `uncertain`(사유: `memory_unavailable`, `timeout`, `iteration_limit`, `cost_cap`, `openai_error`, `executive_parse_error`) — FR-21. 불확실은 검증 라벨과 별개(D19).
- Memory 하위 질의도 영문 canonical 고유명사 + 한국어 본문으로 생성(학습 분포와 일치) [신규 D22].
- 라운드당 하위 질의 수 상한은 `configs/executive.yaml`, 평가 리포트에 반복 예산 공개(FR-33).

### 3.3 관리자
```mermaid
flowchart LR
  AB[Browser /admin] --> AN[Next.js] --> AA[Main API /api/v1/admin/*]
  AA -->|세션 쿠키 확인| S[(admin_sessions)]
  AA --> DB[(app.db: chat_logs, trace, verifications, feedback, api_usage)]
  AA --> F1[reports/dataset_stats.json]
  AA --> F2[reports/eval/*]
  AA --> F3[experiments/*/metrics.jsonl]
  AB -.링크.-> TB[TensorBoard :6006]
```
- 관리자 API는 조회·검수만. 학습·평가 실행 엔드포인트 없음(D9).
- 파일 기반 데이터(리포트·metrics)는 쓰는 쪽이 원자적 쓰기(tmp→rename), metrics.jsonl은 append + 읽는 쪽이 깨진 마지막 줄 무시.

---

## 4. 프로세스 구성과 GPU 소유 규칙

| 프로세스 | 기동 | 포트(env로 변경 가능) | 바인드 | GPU |
|---|---|---|---|---|
| Next.js | `scripts/run_web.sh` (`next dev`/`next start`) | 3000 | 127.0.0.1 | — |
| 메인 API | `scripts/run_api.sh` (uvicorn `footmemo.api.main:app`) | 8000 | 127.0.0.1 | 사용 안 함 |
| Memory 서버 | `scripts/run_memory.sh` (uvicorn `footmemo.memory.server:app`) | 8011 | 127.0.0.1 | **소유** |
| TensorBoard | `scripts/run_tensorboard.sh` (`--logdir experiments`) | 6006 | 127.0.0.1 | — |
| 학습 CLI | `footmemo train` | — | — | **소유** |
| 평가 CLI | `footmemo eval` | — | — | **소유**(Qwen 계열, in-process 로드) |

GPU 소유 규칙 (NFR-02):
- GPU 소유 프로세스는 동시에 하나. Memory 서버·학습·평가는 시작 시 `run/gpu.lock`에 `fcntl.flock` 배타 락을 잡고, 실패하면 "GPU 사용 중: <소유 프로세스/PID>" 메시지로 즉시 종료한다. 프로세스 종료 시 OS가 락을 해제하므로 stale 락이 남지 않는다.
- 학습/평가 절차: Memory 서버 중지 → CLI 실행 → 완료 후 Memory 서버 재기동. 그동안 메인 API·Next.js·관리자 페이지는 계속 동작하며 채팅은 `uncertain(memory_unavailable)`로 응답.
- 평가 CLI의 E/F는 in-process `MemoryClient`를 쓴다(서버와 동일한 `memory` 생성 함수). Latency는 웹(HTTP 경유)과 평가(in-process)가 다르므로 리포트에 측정 모드를 기록.

---

## 5. 외부 의존

| 의존 | 용도 | 접근 | 비고 |
|---|---|---|---|
| OpenAI API (gpt-4o-mini) | ①qa_gen ②verify ③eval ④executive | `llm` 래퍼만 | `OPENAI_API_KEY`는 사용자가 `.env`에 기입(NFR-04). 단가는 `configs/pricing.yaml`(U-1). 누적 $20 하드캡 |
| Hugging Face Hub | Qwen2.5-1.5B-Instruct(Unsloth 4bit) 가중치 다운로드 | 최초 1회 | 토큰 불필요(선택) |
| Fjelstul World Cup Database (GitHub) | 원본 데이터 | 최초 1회 취득, 커밋 해시 기록 | 라이선스 기록(NFR-06) |
| PyPI / npm / download.pytorch.org | 설치 | 설치 시 | 버전 고정 |
| deadsnakes PPA, apt(graphviz) | Python 3.12, Graphviz | 사용자 sudo | — |

---

## 6. 앱 DB 스키마 개요 (`data/app/app.db`, SQLAlchemy + Alembic)

SQLite 전용 문법 미사용, JSON은 SQLAlchemy `JSON` 타입(MariaDB 호환), 시간은 UTC(NFR-15).

| 테이블 | 핵심 컬럼 | 비고 |
|---|---|---|
| `chat_logs` | id, created_at, question, answer, status, uncertain_reason, latency_ms, memory_calls, iterations, memory_model_version, executive_model, prompt_version, input_tokens, output_tokens, cost_usd | FR-25 |
| `chat_trace_steps` | id, chat_log_id(FK), step_no, kind(`entity_plan`/`entity_snap`/`sub_query`/`memory_answer`/`judge`/`final`/`error`), payload(JSON), latency_ms | FR-23. 엔티티 미매칭은 `entity_snap` payload에 기록 |
| `verifications` | id, chat_log_id(FK, unique), status(`pending`/`done`/`failed`), ai_label, ai_rationale, evidence(JSON: document_id·사실 쿼리 결과), ai_prompt_version, ai_verified_at, admin_label, admin_note, admin_user_id, reviewed_at, error | FR-27. AI 라벨은 보존, 관리자 라벨을 별도 컬럼에(최종 = admin_label 우선) |
| `feedback` | id, chat_log_id(FK, unique), rating(`up`/`down`), comment, created_at, updated_at | FR-34. 같은 답변 재제출 시 갱신 |
| `api_usage` | id, created_at, purpose(`qa_gen`/`verify`/`eval`/`executive`), model, status(`reserved`/`committed`/`failed`), estimated_cost_usd, input_tokens, output_tokens, cost_usd, ref_type, ref_id | NFR-07. 하드캡 판정 = committed 합 + reserved 합 |
| `admin_users` | id, username(unique), password_hash(argon2id), created_at, last_login_at | D20 |
| `admin_sessions` | id, token_hash(unique), admin_user_id(FK), created_at, expires_at, revoked_at | D6, NFR-18 |

데이터셋 통계·실험 결과·학습 metrics는 DB가 아니라 파일(3.3).

비용 하드캡 동작: 호출 전 트랜잭션 안에서 `committed + reserved + 이번 추정치 > cap`이면 `CostCapExceeded`, 아니면 `reserved` 행 삽입 → 호출 → `response.usage`로 `committed` 갱신(실패 시 `failed`, 비용 0). 추정치 = tiktoken `o200k_base` 입력 토큰 + `max_tokens`. 웹과 CLI가 같은 `app.db`를 쓰므로 캡이 전 사용처 공통(D2).

---

## 7. API 엔드포인트

### 7.1 공개 (메인 API 8000, Next rewrites로 `/api/*` 프록시)
| 메서드 | 경로 | 요청 → 응답 | FR |
|---|---|---|---|
| POST | `/api/v1/chat` | `{question}` → `{chat_id, status, uncertain_reason?, answer, trace[], latency_ms, memory_calls}` | FR-20~25 |
| POST | `/api/v1/chat/{chat_id}/feedback` | `{rating, comment?}` → `{ok}` | FR-34 |
| GET | `/api/v1/health` | → `{status, memory_reachable}` | NFR-10 |

### 7.2 관리자 (세션 쿠키 필수, 없으면 401)
| 메서드 | 경로 | 용도 | FR |
|---|---|---|---|
| POST | `/api/v1/admin/login` / `/logout` | 로그인(쿠키 발급) / 세션 폐기 | FR-30 |
| GET | `/api/v1/admin/me` | 세션 확인 | FR-30 |
| GET | `/api/v1/admin/stats/usage?from&to` | 질문 수, 평균/P95 지연, Memory 호출 수, 토큰·비용(사용처별), 👍/👎 비율, 검증 라벨 분포 | FR-26 |
| GET | `/api/v1/admin/stats/dataset` | `reports/dataset_stats.json` | FR-26 |
| GET | `/api/v1/admin/chats?label&status&verify_status&from&to&page` | 채팅 목록·필터 | FR-27 |
| GET | `/api/v1/admin/chats/{id}` | trace + 검증 + 피드백 | FR-27, FR-35 |
| PUT | `/api/v1/admin/chats/{id}/verification` | `{label, note}` 관리자 최종 라벨 | FR-27 |
| GET | `/api/v1/admin/feedback?rating&from&to&page` | 피드백 목록 | FR-35 |
| GET | `/api/v1/admin/experiments` / `/{run_id}` | 평가 리포트 목록/상세 | FR-28, FR-36 |
| GET | `/api/v1/admin/training/runs` / `/{run_id}/metrics?since_step` | 학습 런 목록 / metrics 증분 | FR-29 |

### 7.3 Memory (8011, 127.0.0.1 전용, 메인 API만 호출)
| 메서드 | 경로 | 요청 → 응답 | FR |
|---|---|---|---|
| POST | `/api/v1/memory/query` | `{question}` → `{answer, model_version}` | FR-19 |
| GET | `/api/v1/memory/health` | → `{status, model_version}` | NFR-10 |

### 7.4 웹 페이지 (Next.js)
`/` 채팅(답변·trace·👍/👎) · `/admin/login` · `/admin` 통계 · `/admin/chats` 검증 목록/상세 · `/admin/feedback` · `/admin/experiments` · `/admin/training`(폴링 + TensorBoard 링크). 관리자 페이지 접근 제어는 `/admin/me` 401 시 로그인으로 이동(UI 편의), 실제 강제는 API(NFR-18).

### 7.5 CLI (`footmemo <cmd>`)
`fetch-data` · `build-canonical` · `build-docs` · `define-tests` · `gen-qa` · `split` · `train` · `eval --groups A,QWEN_BASE,QWEN_FT,E,F,H` · `verify --pending` · `admin create <username>` · `cost report`. 각 명령은 `configs/*.yaml`을 읽고 실행 메타(데이터·프롬프트·설정·라이브러리 버전, seed 42)를 출력물 옆에 기록(NFR-03).

---

## 8. 디렉터리 구조 (WMP:313-345 기반 확장)

```text
FootMemo/
├── README.md                      # G3 직후 작성 (D21, 11장)
├── pyproject.toml                 # 패키지 정의(footmemo), 의존 버전은 requirements.txt
├── requirements.txt               # == 고정
├── alembic.ini
├── .env.example  .gitignore  .nvmrc
├── configs/
│   ├── training.yaml  evaluation.yaml  qa_generation.yaml
│   ├── executive.yaml  pricing.yaml   # 단가·하드캡 $20
│   └── prompts/{generator,executive,verifier,judge}/vN.md   # 버전 관리 프롬프트
├── data/                          # Git 제외(NFR-05)
│   ├── raw/                       # Fjelstul 원본 + SOURCE.json
│   ├── processed/                 # canonical.sqlite, entity_names.json
│   ├── documents/                 # 지식 문서 *.md
│   ├── reflection_qa/             # 검증용 QA + 학습 JSONL
│   ├── splits/                    # train/val/test, 그룹 ID
│   └── app/app.db                 # 앱 DB
├── src/footmemo/
│   ├── common/ ingestion/ preprocessing/ canonical/ wiki/ synthesis/
│   ├── training/ memory/ llm/ entities/ executive/ retrieval/
│   ├── verification/ evaluation/ db/ api/ cli.py
├── migrations/                    # Alembic
├── web/                           # Next.js (app/, components/, lib/api.ts, next.config.ts)
├── scripts/                       # run_api.sh run_memory.sh run_web.sh run_tensorboard.sh
├── tests/                         # pytest (gpu 마커 기본 제외)
├── models/                        # 어댑터·체크포인트, Git 제외
├── experiments/                   # run_id/metrics.jsonl, metrics.csv, tb/, run_meta.json
├── reports/                       # dataset_stats.json, eval/run_id/*
├── run/                           # gpu.lock, Git 제외
└── docs/
    ├── harness/                   # 요구사항·스택·아키텍처
    ├── assets/                    # banner.svg, architecture.png, icons/
    └── diagrams/architecture.py   # diagrams 스크립트
```
WMP 대비 변경: `api/`를 `src/footmemo/api/`로 이동(패키지 import 일관성), `retrieval/`은 Graph RAG가 아닌 AI 검증 근거 검색 용도(D4), `llm/ entities/ verification/ canonical/ db/` 추가, `web/ migrations/ scripts/ run/` 추가.

---

## 9. 실패 모드와 복구

원칙: 기능 플래그·kill-switch는 두지 않는다(CLAUDE.md §5 개정, 사용자 지시). 대신 각 실패가 어떻게 드러나고 어떻게 되돌리는지 정한다. 공통 장치: (a) 사용자 응답 경로는 예외 대신 `uncertain` + 사유(NFR-10), (b) 파일 산출물은 원자적 쓰기, (c) 모델·리포트는 run_id 디렉터리 단위로 새로 만들고 덮어쓰지 않음.

| 구성요소 | 실패 | 감지 | 사용자에게 보이는 동작 | 복구/롤백 |
|---|---|---|---|---|
| OpenAI (웹) | 장애·timeout·429 | SDK 예외, 재시도 한도(설정값) 초과 | `uncertain(openai_error)` + 지금까지 trace | 자동 복구 없음. 다음 요청부터 정상. `api_usage`는 `failed`(비용 0) |
| OpenAI (QA 생성 CLI) | 장애 중단 | 예외 | CLI 비정상 종료 | 결과를 배치 단위로 append → 재실행 시 완료 ID 건너뜀 |
| 비용 하드캡 | 누적+예약+추정 > $20 | 래퍼 사전 검사 | 웹: `uncertain(cost_cap)`, CLI: 메시지와 함께 종료 | 캡 상향은 사용자 결정(D2 변경). `footmemo cost report`로 사용처별 확인 |
| Executive | 60초 초과 | 시간 예산 | `uncertain(timeout)` + 부분 trace | — |
| Executive | 3회 반복 후에도 불충분 | 루프 카운터 | `uncertain(iteration_limit)` + 그 시점 답변·불확실성 표시 | — |
| Executive | JSON 파싱 실패 | 스키마 검증 | 1회 재요청 후 실패 시 `uncertain(executive_parse_error)` | 프롬프트 버전 수정 |
| 엔티티 스냅 | 이름 미매칭 | rapidfuzz 점수 < 임계값(설정값) | 원래 이름 그대로 질의, trace에 "엔티티 미매칭" | 검증은 대개 `근거없음`. 임계값은 config |
| Memory 서버 | 다운/미기동/학습 중 | httpx 연결 실패·timeout | `uncertain(memory_unavailable)`, `/health`에 `memory_reachable=false` | `scripts/run_memory.sh` 재기동 |
| Memory 서버 | 추론 중 CUDA OOM | 500 응답 | `uncertain(memory_unavailable)` | 서버 재기동, `max_new_tokens` 축소 |
| Memory 서버 | 어댑터 로드 실패 | 기동 시 예외 → 프로세스 종료 | 위와 동일 | `MEMORY_ADAPTER_PATH`를 이전 run 어댑터로 되돌림(이전 run 디렉터리는 보존됨) |
| AI 검증 | OpenAI 실패·근거 검색 예외 | 백그라운드 예외 | 채팅 응답 영향 없음. 검증 `failed`/`pending` | `footmemo verify --pending` |
| AI 검증 | 서버 재시작으로 작업 유실 | `pending` 잔존 | 관리자 화면 "미검증" | 위 CLI |
| 학습 | CUDA OOM | 예외 | CLI 종료, run 디렉터리에 실패 기록 | FR-16 절차: max_seq_len 1024→512, 필요 시 rank 16→8로 config 수정 후 새 run. 서빙 중이던 어댑터는 그대로 |
| 학습 | 중단(Ctrl+C·WSL 종료) | — | metrics 마지막 줄까지 유효 | 체크포인트에서 재개 또는 새 run |
| GPU 락 | 다른 프로세스가 GPU 소유 | flock 실패 | 시작 즉시 종료 + 소유 프로세스 표시 | 소유 프로세스 종료 후 재실행 |
| ETL | Fjelstul 컬럼 불일치 | 스키마 검사 | CLI 종료 + 누락 컬럼 목록 | `canonical.sqlite`는 임시 파일로 생성 후 rename → 이전 파일 유지 |
| 분할 | test 교집합 > 0 | 검사 | CLI 종료, 학습 파일 미생성 | QA/테스트 정의 수정 후 재실행 |
| 평가 | 중간 실패 | 예외 | 관리자 화면에 해당 run 미표시 | 리포트는 완료 시에만 원자적 기록. 재실행 |
| DB 마이그레이션 | `alembic upgrade` 실패 | 명령 오류 | API 기동 전 발견 | 실행 전 `app.db`를 `data/app/backups/app.<ts>.db`로 파일 복사 → 실패 시 복사본 복원. 마이그레이션 실행은 매번 사용자 승인(CLAUDE.md §5) |
| Next 프록시 | 60초 요청이 프록시 타임아웃에 걸림 | 브라우저 오류(500/504) | 채팅 실패 표시 | 프록시 타임아웃을 Executive 상한보다 길게 설정(설정 방법·기본값 미확인 U-7) |
| 관리자 세션 | 만료·폐기 | 401 | 로그인 화면 이동 | 재로그인. 비밀번호 분실 시 CLI로 재설정(Phase 4에서 `admin set-password` 포함 여부 결정) |

---

## 10. 주요 설계 결정과 근거

| # | 결정 | 근거 |
|---|---|---|
| A1 | Memory를 별도 프로세스(8011)로 분리, 메인 API는 GPU·torch 미사용 | NFR-02, FR-29(학습 중 관리자 조회), FR-21/NFR-10 |
| A2 | GPU 단일 소유를 flock 락으로 강제 | NFR-02, NFR-01(8GB) |
| A3 | OpenAI 호출은 `llm` 래퍼 단일 경로 + DB 원장 예약/확정 | D2, NFR-07, FR-09, FR-25 |
| A4 | 고유명사는 영문 canonical(학습 QA·하위 질의), 엔티티 식별은 Executive 1회 호출 안에서 JSON, rapidfuzz 스냅, 미매칭은 통과+기록 | [신규 D22], D12, FR-20 |
| A5 | 추론 경로는 Canonical DB 대신 이름 목록 파일만 사용 | FR-04 (단 개정 필요 — 12장) |
| A6 | AI 검증은 BackgroundTasks + CLI 재실행, 근거 검색은 엔티티 매칭 | D8, D19, NFR-10, FR-27 |
| A7 | 관리자 인증 = DB 세션 + HttpOnly 쿠키 + argon2id, 계정은 CLI | D6, D20, NFR-18, NFR-04 |
| A8 | Next.js는 표시 전용, 로직·인증은 FastAPI, rewrites 프록시로 동일 출처 | D5, NFR-18 |
| A9 | 앱 DB는 SQLAlchemy 2 + Alembic, Canonical은 읽기 전용 sqlite3 | D18, FR-37, NFR-15, FR-04 |
| A10 | 파일 산출물(리포트·metrics)은 run_id 단위·원자적 쓰기, 관리자는 읽기만 | FR-17, FR-29, FR-36, D9 |
| A11 | 평가 E/F는 in-process MemoryClient, 측정 모드 기록 | FR-31, FR-33, NFR-02, NFR-13 |
| A12 | kill-switch 없음, 9장 실패 모드로 대체 | CLAUDE.md §5(개정), 사용자 지시 |
| A13 | Python 3.12(deadsnakes) | 사용자 결정(G2), 기존 인터프리터 sqlite3 누락(E-1) |

과설계 배제: 작업 큐·Redis 없음, 스트리밍 응답 없음(단일 요청-응답), 비동기 DB 없음, 임베딩 검색 없음, 사용자 계정·rate limit 없음(D7 메모만).

---

## 11. README 다이어그램 계획 (D21 — 작성은 G3 직후)

| 요소 | 산출물 | 내용 |
|---|---|---|
| 배너 | `docs/assets/banner.svg` (직접 작성 SVG) | 프로젝트명 FootMemo + 한 줄 설명 |
| 배지 | shields.io 정적 배지 | Python 3.12, PyTorch 2.14, CUDA 13.0, Unsloth, Qwen2.5-1.5B, FastAPI, Next.js 16, SQLite, OpenAI gpt-4o-mini, License(CC BY-NC-SA 4.0 데이터 조건 — NFR-06 검토 후 확정) |
| 메인 아키텍처 | `docs/diagrams/architecture.py` → `docs/assets/architecture.png` (`diagrams` + Graphviz) | 4장 프로세스 + 5장 외부 의존 |
| 흐름도 | README 내 Mermaid | 3.1 학습 파이프라인, 3.2 채팅 시퀀스 |
| 출처(필수) | README "References" | MeMo 논문 https://arxiv.org/pdf/2605.15156v2 , MeMo 공식 코드 https://github.com/arunv3rma/MeMo , Fjelstul World Cup Database |

`diagrams` 0.25.1 내장 아이콘(휠 내부 확인): FastAPI(`programming/framework/fastapi`), Next.js(`programming/framework/nextjs`), React, Python, Node.js, TypeScript, Ubuntu(`generic/os/ubuntu`), MariaDB(향후 표기용), GPU(`gcp/compute/gpu` — 범용 표기).
**커스텀 로고 필요(`docs/assets/icons/`, `diagrams.custom.Custom`)**: SQLite, PyTorch, TensorBoard, OpenAI, Hugging Face(Qwen 가중치), Qwen, Unsloth, NVIDIA(RTX 4060), Fjelstul 데이터(GitHub 아이콘 `onprem/vcs/github` 사용 가능 여부 미확인). 각 로고의 사용 조건은 공식 배포처 기준으로 사용자 확인(비상업 README 용도).

---

## 12. requirements.md 반영 필요 항목 (에이전트는 수정하지 않음)

| 대상 | 현재 | 변경 필요 |
|---|---|---|
| D13, NFR-16 | Python 3.11.9 | Python 3.12.x(deadsnakes PPA, apt) + venv + pip |
| 1.2 현재 상태 | Python 3.11.9 | 기존 3.11.9에 `_sqlite3`/`_bz2`/`_lzma`/`_uuid` 누락 발견 기록 |
| FR-07, NFR-14, D12 | 인명만 영문 원표기 | **고유명사 전체(선수·팀·국가·감독) 영문 canonical 표기**, 본문 한국어, 최종 사용자 답변은 자연스러운 한국어 [신규 D22] |
| FR-20 | 엔티티 식별 단계 | 엔티티 식별을 구조화 JSON(영문 canonical)으로 같은 호출에서 출력 → rapidfuzz 스냅 → 미매칭 시 통과 + trace 기록 |
| FR-04 | Canonical SQLite를 추론 경로에 제공 안 함 | **확인 필요**: 엔티티 이름 목록(이름·타입·ID, 사실·관계 없음)을 추론 경로(스냅용)에서 사용 허용으로 명시 |
| FR-23 | trace 항목 | "엔티티 미매칭" 기록 포함 |
| CLAUDE.md §5 참조(NFR-10 근거 등) | kill-switch 관련 해석 | 개정된 §5("실패 방식·롤백 계획 명시")로 근거 갱신, kill-switch 없음 |
| D21 | README | 11장 다이어그램 계획 반영(이미 D21 존재, 세부만) |

---

## 13. 사용자 확인이 필요한 결정

1. **FR-04 개정(A5)**: 스냅용 이름 목록(사실·관계 없이 이름·타입·ID만)을 추론 경로에서 써도 되는가. 실험 공정성 측면에서 A(gpt-4o-mini 단독)는 이 목록을 쓰지 않고 E/F만 쓴다. 리포트에 "엔티티 표기 정규화 사용"을 명시하는 것으로 충분한지.
2. **평가 측정 모드(A11)**: 평가 E/F는 in-process Memory를 쓰므로 Latency가 웹(HTTP)보다 약간 낮게 나온다. 이를 리포트에 표기하는 것으로 충분한지(대안: 평가도 Memory 서버 HTTP 호출).

---

## 14. 미확인 항목

| # | 항목 | 확인 시점 |
|---|---|---|
| U-1 | gpt-4o-mini 공식 단가 | 구현 시 설정값, 사용자 수용 |
| U-2 | GPU 런타임 전체(torch 2.14.1 CUDA 13.0 + bnb 0.50.2 + xformers 0.0.36(py3-none-any) + Unsloth, sm_89/WSL, Python 3.12) — 의존성 해석만 확인 | 환경 구성 smoke |
| U-7 | Next.js 16 rewrites 프록시 기본 타임아웃과 설정 방법 | 환경 구성 |
| U-8 | deadsnakes python3.12에 `_sqlite3`·`_lzma`·`_bz2` 포함, triton JIT에 필요한 컴파일러(build-essential) 필요 여부 | Python 설치 직후 |
| U-9 | openai 3.x SDK의 Chat Completions·구조화 출력 인터페이스 | 구현 시 |
| U-10 | Qwen2.5-1.5B가 "영문 고유명사 + 한국어 본문" QA를 학습·응답하는 품질 | smoke 학습 후(NFR-13: 실측 전 판단 금지) |
| U-11 | rapidfuzz 스냅 임계값 적정값, 동명이인(선수 이름 중복) 처리 | ETL 후 이름 목록 실측 |
| U-12 | 커스텀 로고 이용 조건, Node 24 LTS 종료일 | README 작성 시 / 참고 |
