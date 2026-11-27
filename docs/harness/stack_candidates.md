# 기술스택 후보 (G2 — 사용자 선택 대기)

- 상태: **v0 / G2 선택 대기**
- 입력: `docs/harness/requirements.md` (G1 승인본, D1~D20), `worldcup-memory-project.md`(WMP), `CLAUDE.md`
- 이미 확정(재논의 없음): Python 3.11.9 + venv + pip, Docker 미사용, PyTorch, Unsloth 4bit QLoRA(Qwen2.5-1.5B-Instruct), OpenAI gpt-4o-mini, FastAPI + Next.js, Canonical=SQLite, 앱 DB=ORM+SQLite, 로컬 JSON/CSV+TensorBoard, 관리자 CLI 생성+해시+세션, README 그림=`diagrams`+shields.io+Mermaid.
- 근거 표기: `[PyPI]` = 2026-11-28 PyPI JSON API(`requires_dist`) 조회, `[resolve]` = 격리 venv에서 `pip install --dry-run --report` 해석 성공, `[npm]` = npm registry `latest` 조회, `[실측]` = 이 머신에서 명령 실행 결과. **`미확인`** = 런타임 동작 또는 문서 미확인.
- 웹 문서(공식 가이드·릴리스 노트)는 읽지 못했다. 버전 근거는 패키지 메타데이터와 의존성 해석 결과뿐이며, **GPU 런타임 동작은 전부 미확인(U-2)**이다.

---

## 0. 사전 발견 — 환경 블로커 (선택 전에 알아야 함)

| # | 발견 | 근거 [실측] | 영향 | 제안 |
|---|---|---|---|---|
| E-1 | `/usr/local/bin/python3.11`(3.11.9, 소스 빌드)에 **`_sqlite3`, `_bz2`, `_lzma`, `_uuid` 모듈이 없음**. 시스템 `libsqlite3-dev` 미설치. | `python3 -c "import sqlite3"` → `ModuleNotFoundError: No module named '_sqlite3'` | **SQLite 사용 불가**(FR-02, FR-37, D18 전부 차단). `_lzma`/`_bz2` 누락은 datasets/pandas 압축 처리에서 오류 가능(미확인). | 후보 0-A~C 중 선택 (아래 표) |
| E-2 | `python3 -m venv` 실행 시 venv의 `python3`가 `/usr/bin/python3`(alternatives) 심볼릭이 되어 `/usr/lib/python3.11`(Ubuntu 3.11.0rc1) 표준 라이브러리와 섞임 → `ensurepip` 실패. `/usr/local/bin/python3.11 -m venv`로 만들면 정상. | `pyvenv.cfg: home=/usr/bin, executable=/usr/local/bin/python3.11`; `_posixsubprocess` ImportError | venv 생성 시 인터프리터 경로를 명시해야 함 | 환경 구성 문서에 `/usr/local/bin/python3.11 -m venv .venv` 명시 (0-A 선택 시 재빌드 후 재확인) |
| E-3 | WSL의 `npm`은 Windows 설치본(`/mnt/d/program/nodejs/npm`). `node` 없음. | `which npm` | WSL에서 Windows npm 사용 시 경로·성능 문제 | 3.4 항목(nvm) |
| E-4 | Graphviz(`dot`) 미설치. `diagrams`는 Graphviz 바이너리 필요. | `which dot` → 없음 | README 아키텍처 그림 생성 불가 | `sudo apt install graphviz` (사용자 실행, sudo 비밀번호 필요) |
| E-5 | `sudo`는 비밀번호 필요 → apt 설치는 사용자가 직접 실행해야 함. | `sudo -n true` → password required | E-1, E-4 해결 시 사용자 작업 필요 | — |

### 0. Python 인터프리터 복구 방식
| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| E-1 해결 | **0-A** `sudo apt install libsqlite3-dev libbz2-dev liblzma-dev uuid-dev` 후 3.11.9 소스를 같은 위치에 `make altinstall`로 재빌드 | 3.11.9 유지(D13), 표준 sqlite3·lzma 모두 복구, 추가 패키지 의존 없음 | 사용자가 sudo로 빌드 수행(10분 내외, 미확인), 기존 `/usr/local` 덮어씀 | |
| | **0-B** 위 apt 패키지 설치 후 pyenv로 `~/.pyenv`에 3.11.9 별도 설치 | 시스템 Python 비파괴(CLAUDE.md §5 비파괴), 사용자 홈에 격리, venv 경로 혼선(E-2) 회피 | pyenv 도구 하나 추가 | **권장** — 기존 `/usr/local` 인터프리터를 건드리지 않음 (비파괴) |
| | **0-C** 현 인터프리터 유지 + `pysqlite3-binary`(0.5.4.post2, cp311 wheel 있음 [PyPI])로 sqlite3 대체 | sudo 불필요 | `_lzma`/`_bz2`/`_uuid` 누락은 그대로, SQLAlchemy·Alembic에 모듈 대체 shim 필요, 비표준 | 비권장 |

---

## 1. ML 버전 세트 (Python 3.11 + RTX 4060 sm_89 + WSL2 Ubuntu 22.04)

제약 근거 [PyPI]:
- `unsloth 2026.11.12` requires: `torch>=2.4.0,<2.15.0`, `transformers>=4.52.4,<=5.17.0`(일부 버전 제외), `trl>=0.18.2,<=1.15.0`, `peft>=0.18.0`, `bitsandbytes>=0.45.5,!=0.46.0,!=0.48.0`, `datasets<5.0.0`, xformers, triton.
- `unsloth_zoo 2026.11.12` requires: `torch<2.16.0`, `transformers<=5.18.0`, `trl<=1.18.2`.
- 따라서 **최신 torch 2.15.0, transformers 5.24.1, trl 1.19.0은 Unsloth 상한 초과로 사용 불가**.
- `torch 2.14.1`(PyPI 기본 wheel)은 `cuda-toolkit==13.0.3`, `nvidia-cudnn-cu13`, `triton~=3.8.0`에 의존 → CUDA 13.0 빌드. 드라이버 621.01 / CUDA UMD 13.5 [실측]이므로 드라이버 요구는 충족하는 것으로 보임(런타임 미확인).
- download.pytorch.org에 `torch-2.14.1+cu126`, `+cu130`, `+cu132` cp311 manylinux_2_28 wheel 존재. glibc 2.35 [실측] ≥ 2.28 충족.

### 1.1 권장 버전 세트 (해석 성공 [resolve])
| 패키지 | 버전 | 비고 |
|---|---|---|
| torch | 2.14.1 | Unsloth 상한(<2.15) 내 최신 |
| torchvision | 0.29.2 | resolver가 선택 (`torch>=2.14.0`) |
| triton | 3.8.0 | torch 의존 |
| unsloth / unsloth_zoo | 2026.11.12 / 2026.11.12 | 최신 |
| transformers | 5.17.0 | Unsloth 상한 |
| trl | 1.15.0 | Unsloth 상한 |
| peft | 0.22.0 | 최신 |
| bitsandbytes | 0.50.2 | 최신 |
| accelerate | 1.16.0 | resolver 선택 |
| datasets | 4.8.5 | resolver 선택 |
| xformers | 0.0.36 | resolver 선택 (py3-none-any wheel — 커널 포함 여부 **미확인**) |
| torchao / cut-cross-entropy | 0.18.0 / 25.1.1 | unsloth_zoo 의존 |
| huggingface_hub | 1.33.0 | |
| tensorboard | 2.21.0 | NFR-17 |

모든 버전은 `requirements.txt`에 `==`로 고정(NFR-03). **GPU 실동작(4bit 로드·학습 1 step·VRAM)은 환경 구성 단계 smoke로 검증해야 함(U-2)**.

### 1.2 CUDA wheel 선택
| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| torch CUDA 빌드 | **1-A** PyPI 기본 `torch==2.14.1` (CUDA 13.0 번들) | `requirements.txt`에 extra index 불필요, 해석 검증 완료 [resolve] | bitsandbytes 0.50.2의 CUDA 13 바이너리 포함 여부 **미확인**, CUDA 13 계열 생태계 성숙도 미확인 | **권장** (smoke 실패 시 1-B로 전환) |
| | **1-B** `--index-url https://download.pytorch.org/whl/cu126` `torch==2.14.1+cu126` | CUDA 12.x 계열이 bnb/xformers/Unsloth에서 오래 쓰여 호환 사례가 많을 가능성(미확인) | requirements에 index 지정 필요, PyPI 의존(cuda-toolkit 13)과 섞일 위험 — 해석 미검증 | 대안 |
| | **1-C** `+cu130`/`+cu132` 인덱스 | 최신 | 1-A 대비 이점 불명확 | 비권장 |

---

## 2. Memory 서빙 방식

| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| Memory 서빙 | **2-A** 메인 FastAPI 프로세스 안에서 모델 로드 | 프로세스 1개, 호출 오버헤드 없음 | 학습/평가 시 GPU 비우려면 **웹·관리자 API 전체를 내려야 함** → 학습 중 관리자 "학습 현황"(FR-29) 조회 불가. 모델 로드 시간이 API 재시작마다 발생 | |
| | **2-B** 별도 Memory 프로세스(FastAPI, 포트 8001)에 `POST /api/v1/memory/query`(FR-19). 메인 API(8000)는 httpx로 호출 | **Memory 서버만 내리면 GPU가 비어 학습 가능**(NFR-02), 학습 중에도 관리자 페이지 동작(FR-29), Memory 다운 시 메인 API는 FR-21 "불확실(사유: memory_unavailable)" 응답(NFR-10) | 프로세스 2개 기동, 내부 HTTP 1홉(로컬이라 수 ms 수준 — 미측정) | **권장** — NFR-02 + FR-29 + FR-21/NFR-10을 구조로 만족 |
| | **2-C** 메인 프로세스 내 로드 + `MEMORY_ENABLED` 플래그로 미로드 기동 | 프로세스 1개 | 학습 전후 전환 시 메인 API 재시작 필요, 2-A 단점 일부 잔존 | |

- 추론 로딩: FR-19 문구대로 Transformers + PEFT(bnb 4bit 베이스 + LoRA 어댑터), greedy 생성. Unsloth `for_inference` 사용은 선택(미확인 이득). 평가 CLI(E/F/Qwen 단독)는 Memory 서버를 내린 상태에서 모델을 직접 로드하거나, 서버를 띄워 HTTP로 호출 — G3에서 하나로 고정.

---

## 3. 프론트엔드

### 3.1 프레임워크·라우터
| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| Next.js | **3-A** Next.js 16.4.x [npm: 16.4.6, engines node>=20.9.0] + App Router + React 19 + TypeScript | 현행 메이저, App Router가 기본 | 최신 메이저라 자료 변화 많음 | **권장** |
| | 3-B Next.js 15.x + App Router | 한 단계 안정 | 신규 프로젝트에서 구버전 선택 이점 작음 | |
| 렌더링 범위 | **3-C** 화면은 Client Component 중심, 모든 비즈니스 로직·인증 판정은 FastAPI. Next API Routes·Server Actions 미사용 | 백엔드 1곳(D5), 인증 강제가 FastAPI에 집중(NFR-18) | SSR 이점 미사용(로컬 단일 사용자라 무관 — D7) | **권장** |
| | 3-D Next 서버 컴포넌트/Route Handler에서 FastAPI 호출(BFF) | SEO·초기 렌더 | 로직 2곳 분산, 과설계 | |

### 3.2 UI·차트·데이터 패칭
| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| UI | **3-E** Tailwind CSS 4.3.x [npm] + shadcn/ui(CLI 4.23.x [npm], 필요한 컴포넌트만 복사: Table, Button, Input, Badge, Dialog, Select, Tabs) | 의존성 최소(코드 복사형), 관리자 표·필터 화면 빠름 | Tailwind 학습 필요 | **권장** |
| | 3-F MUI | 컴포넌트 풍부(DataGrid) | 번들·스타일 체계 무거움 | |
| | 3-G Tailwind만 | 가장 가벼움 | 표·다이얼로그 직접 구현 | |
| 차트 | **3-H** Recharts 3.11.x [npm] | React 선언형, shadcn 차트 컴포넌트가 Recharts 기반(미확인) — loss 곡선(FR-29)·지표 막대(FR-28)·비율(FR-26) 충분 | 대용량 포인트 성능 한계(수천 step 수준은 문제 없을 것으로 예상, 미측정) | **권장** |
| | 3-I Chart.js 4.6.x + react-chartjs-2 | Canvas라 대용량 빠름 | 명령형 설정, 래퍼 추가 | |
| 데이터 패칭/폴링 | **3-J** `fetch` + 작은 폴링 훅(학습 현황 페이지만 `setInterval`) | 의존성 0 | 캐시·재시도 직접 | **권장** (폴링 화면 1개뿐 — FR-29) |
| | 3-K SWR 2.5.x (`refreshInterval`) | 폴링·캐시 한 줄 | 의존성 추가 | 대안 |
| | 3-L TanStack Query 5.x | 기능 최다 | 이 규모엔 과함 | |

### 3.3 Node.js 버전·설치
| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| Node 버전 | **3-M** Node 24 LTS(Krypton, v24.22.3 2026-11-10) | LTS 기간이 길게 지나 생태계 검증 충분, Next 16 engines 충족 | 현재 Maintenance LTS 단계(종료 2028-04로 알고 있으나 **미확인**) | **권장** |
| | 3-N Node 26 LTS(Lithium, v26.13.1) | Active LTS, 지원 기간 가장 김 | LTS 진입 직후라 네이티브 모듈 호환 사례 적을 수 있음(미확인) | 대안 |
| 설치 방법 | **3-O** nvm v0.41.0(사용자 홈 설치, sudo 불필요) → `nvm install 24` | sudo 없이 설치(E-5), 버전 전환 쉬움, `.nvmrc`로 고정 | 셸 초기화 스크립트 추가. **WSL PATH에 Windows npm(E-3)이 섞이므로 설치 후 `which node npm`이 `~/.nvm/...`인지 확인 필요** | **권장** |
| | 3-P NodeSource apt | 시스템 패키지 관리 | sudo 필요, 버전 전환 불편 | |
| | 3-Q Windows Node 사용 | 설치 불필요 | `/mnt` 경유 성능·경로 문제, WSL 내 FastAPI와 혼선 | 비권장 |

---

## 4. 관리자 인증·Next.js↔FastAPI 연결

| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| 세션 방식 | **4-A** 서버측 세션 테이블(앱 DB `admin_sessions`: 랜덤 토큰의 해시·만료) + HttpOnly·SameSite=Lax 쿠키 | 로그아웃·만료 즉시 무효화, **추가 서명 비밀키 불필요**(→ 사용자가 `.env`에 새 비밀값을 넣을 필요 없음, NFR-04), ORM으로 정의돼 DB 이전 가능(NFR-15), 테스트 쉬움(NFR-12) | 구현 수십 줄 | **권장** — D6 "세션" + NFR-18 + NFR-04 |
| | 4-B Starlette `SessionMiddleware`(itsdangerous 서명 쿠키) | 가장 짧은 코드 | 서명용 `SESSION_SECRET`을 사용자가 `.env`에 추가해야 함, 만료 전 서버측 무효화 불가 | 대안 |
| | 4-C JWT(Bearer/쿠키) | 무상태·확장 | 무효화 어려움, 단일 로컬 사용자에 과함, D6 "세션"과 불일치 | 비권장 |
| 비밀번호 해시 | **4-D** `argon2-cffi` 25.1.0 직접 사용(Argon2id) | 의존성 1개, 표준 알고리즘 | — | **권장** |
| | 4-E `pwdlib[argon2]` 0.4.2 | FastAPI 문서 계열에서 쓰임(미확인), 알고리즘 교체 추상화 | 래퍼 1단 추가 | 대안 |
| | 4-F passlib | 오래 쓰인 라이브러리 | 유지보수 상태 **미확인**(1.9.5가 2026-11-23 게시됨 [PyPI]) | 비권장 |
| 연결 방식 | **4-G** Next.js `rewrites`로 `/api/*` → `http://127.0.0.1:8000` 프록시(동일 출처) | CORS 불필요, 쿠키가 1st-party라 SameSite 문제 없음, 프론트 코드에 백엔드 주소 하드코딩 없음 | **프록시 타임아웃 주의**: Executive 최대 60초(D15)인데 Next rewrites 프록시 기본 타임아웃이 30초라는 기억이 있음 — **미확인**. 설정(`experimental.proxyTimeout` 등)으로 늘리거나 장시간 요청만 직접 호출 필요 | **권장** (타임아웃은 환경 구성 시 실측) |
| | 4-H 브라우저 → FastAPI 직접 호출 + CORS(credentials, 허용 출처 env 설정) | 프록시 타임아웃 문제 없음 | 쿠키 SameSite/credentials 설정 필요, 배포 시 출처 관리 | 대안 (CORS 허용 출처 설정 키는 NFR-09용으로 두되 기본 비활성) |

---

## 5. ORM / 마이그레이션 / Canonical 접근

| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| 앱 DB ORM | **5-A** SQLAlchemy 2.1.9 (2.x `Mapped[]` 선언) + Alembic 1.20.1, **동기 엔진** | 사실상 표준, MariaDB 방언 지원(NFR-15), Alembic `render_as_batch=True`로 SQLite ALTER 대응 | 모델·Pydantic 스키마 이중 정의 | **권장** |
| | 5-B SQLModel 0.0.50 (+Alembic) | 모델=스키마 단일 정의 | 아직 0.0.x 버전 체계, 내부는 SQLAlchemy라 결국 SA 지식 필요 | 대안 |
| | 5-C 비동기 SQLAlchemy(aiosqlite/asyncmy) | 비동기 일관성 | 드라이버 추가, 테스트 복잡, 단일 사용자에 이득 작음(D7) | |
| Canonical SQLite 접근 | **5-D** 표준 `sqlite3` + 원시 SQL, 읽기 전용(`file:...?mode=ro` URI) | FR-04 격리(추론 경로 미제공)를 모듈 경계로 표현, ORM 매핑 불필요 | — | **권장** (E-1 해결 전제) |
| | 5-E Canonical도 SQLAlchemy Core | DB 통일 | Canonical은 이전 대상 아님(D18) — 과설계 | |
| 마이그레이션 실행 | 스키마 마이그레이션은 CLAUDE.md §5상 승인 대상 → 최초 생성·이후 변경 모두 사용자 승인 후 `alembic upgrade` 실행 | | | 규칙 |

---

## 6. OpenAI SDK·비용 하드캡·토큰 카운팅

| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| SDK | **6-A** 공식 `openai` 3.60.0 [PyPI], 동기 클라이언트, Chat Completions + JSON 스키마 응답(Executive 단계 출력·검증 라벨) | 구조화 출력으로 파싱 실패 감소 | SDK 3.x에서의 Chat Completions/구조화 출력 인터페이스 **미확인**(문서 미열람) | **권장** |
| | 6-B Responses API | 신규 API | 동일하게 미확인, 이 용도에 이점 불명확 | |
| | 6-C LangChain/LiteLLM | 추상화 | 과설계, 비용 계측 우회 위험 | 비권장 |
| 하드캡 위치 | **6-D** 모든 호출이 지나는 **공통 래퍼 1개**(`llm_client.call(purpose, ...)`) + 앱 DB `api_usage` 원장 테이블. 호출 전: `누적 실비용 + 이번 호출 최대 예상비용 > $20`이면 차단(`CostCapExceeded` → FR-21 "불확실(사유: cost_cap)"), 호출 후: `response.usage` 실측 토큰·비용 기록. 사용처(purpose) ①qa_gen ②verify ③eval ④executive 태그 | 웹과 CLI가 **같은 원장**을 봐서 $20 누적이 전 사용처 공통(D2, NFR-07), 사용처별 통계(FR-26) 바로 집계 | CLI·웹 동시 실행 시 경쟁 — 확인+예약을 한 트랜잭션에서 처리(SQLite 쓰기 잠금으로 직렬화) | **권장** |
| | 6-E 로컬 JSON 원장 파일 | 단순 | 프로세스 간 동시성·통계 집계 약함 | |
| | 6-F OpenAI 대시보드 Usage/한도 기능 의존 | 구현 없음 | 지연 반영, 코드 레벨 차단 아님, 사용처 구분 없음 | 비권장 (보조로 대시보드 한도 설정은 사용자 선택) |
| 토큰 카운팅 | **6-G** 실비용 = `response.usage`(권위), 사전 추정 = `tiktoken` 0.14.0 `o200k_base` 입력 토큰 + 요청 `max_tokens` | 차단 판단은 보수적, 기록은 정확 | 사전 추정은 근사 | **권장** |
| 단가 | 설정값(`configs/pricing.yaml` 등)으로 관리, 공식 가격 **미확인(U-1)** | | | 규칙 |
| timeout·재시도 | SDK `timeout`·`max_retries` 사용, 단 Executive는 60초 전체 마감에서 남은 시간으로 매 호출 timeout 산정(D15, NFR-10) | | | 권장 |

---

## 7. AI 검증용 근거 검색 (FR-27, D8)

| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| 근거 검색 | **7-A** 엔티티 매칭: Canonical에서 만든 엔티티 사전(선수·감독 영문명, 팀, 대회 연도)으로 질문+답변+Executive trace의 엔티티를 문자열 매칭 → 해당 지식 문서(`source_record_ids`, FR-06) + 템플릿 SQL 사실 조회 | 추가 의존성 0, 결정적·설명 가능(근거 ID를 그대로 기록), 인명 영문 표기(D12) 덕에 매칭 용이 | 팀명은 질문이 한국어일 가능성 → **팀명 한국어 별칭이 필요한지 미정**(FR-07은 인명만 규정) | **권장** |
| | 7-B SQLite FTS5(trigram 토크나이저)로 지식 문서 전문검색 | 한국어도 trigram으로 부분 일치, 추가 패키지 없음(SQLite 내장 — E-1 해결 후 FTS5 사용 가능 여부 **미확인**) | 랭킹 품질 보통, 인덱스 생성 단계 추가 | 7-A에서 엔티티 0건일 때 보조로 추가 가능 |
| | 7-C `rank-bm25` 0.2.2 | 단순 | 한국어 토크나이저 별도 필요, 마지막 릴리스 오래됨(미확인) | |
| | 7-D 임베딩 검색(OpenAI embeddings 또는 로컬 모델) | 의미 검색 | 비용 추가(D2 캡 소모) 또는 GPU 경합(NFR-02), 범위 밖 Vector RAG(B, D3)와 유사 — 과설계 | 비권장 |

---

## 8. AI 검증·평가 실행 위치

| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| 채팅 답변 AI 1차 검증 | 8-A 응답 경로 동기 실행 | 단순 | 응답 지연 증가, 검증 실패가 응답에 영향(NFR-10 위반 위험) | |
| | **8-B** 응답 저장 후 FastAPI `BackgroundTasks`로 실행, 상태 `미검증→검증완료/검증실패` + CLI `verify --pending`로 누락분 재실행 | 응답 지연 무영향, 실패 시 "미검증" 유지(NFR-10), 큐 인프라 불필요 | 서버 재시작 시 진행 중 작업 유실 → CLI 재실행으로 보완 | **권장** |
| | 8-C Celery/RQ 등 작업 큐 | 내구성 | Redis 등 인프라 추가, 과설계 | 비권장 |
| | 8-D CLI 배치만 | 가장 단순 | 관리자 화면에 즉시 반영 안 됨 | 대안 |
| 실험 평가 | CLI 전용(D9, FR-31), 결과는 고정 경로 JSON/CSV(FR-36) → 관리자 API가 파일 읽기 | | | 확정 사항 반영 |
| 웹 요청 처리 | **8-E** 동기 엔드포인트(`def`, 스레드풀) + 동기 SQLAlchemy/OpenAI/httpx, 60초 마감은 시간 예산 방식 | 동기 일관성, 테스트 단순 | 동시성 낮음(단일 사용자 D7이라 무관) | **권장** |
| | 8-F 전면 async(AsyncOpenAI, `asyncio.timeout`) | 전체 타임아웃 표현이 깔끔 | 동기 DB와 혼용 시 이벤트 루프 블로킹 위험, async DB 필요(5-C) | 대안 |

---

## 9. 테스트

| 항목 | 후보 | 장점 | 단점 | 권장 |
|---|---|---|---|---|
| 백엔드 | **9-A** pytest 9.2.0 + FastAPI `TestClient`(httpx 0.29.0), OpenAI 클라이언트·Memory 서버는 가짜 구현 주입, GPU 필요 테스트는 `@pytest.mark.gpu`로 기본 제외 | NFR-12 범위(ETL·QA 검증·분할 교집합 0(NFR-11)·API 계약·하드캡·관리자 인증)를 GPU·API 비용 없이 검증 | — | **권장** |
| 프론트 | **9-B** `next build` + `tsc --noEmit` + ESLint만 | 최소, NFR-12는 프론트 테스트 요구 없음 | 화면 동작은 수동 확인 | **권장** |
| | 9-C 9-B + Playwright 1.65.x 스모크 1개(질문→답변 표시, 관리자 로그인) | E2E 회귀 확인 | 브라우저 설치·유지 비용 | 대안 |
| | 9-D Vitest 5.x + React Testing Library | 컴포넌트 단위 | 이 규모엔 이득 작음 | |

---

## 10. 기타 (작은 결정, 권장안 그대로 진행 예정 — 이의 있으면 지적)

| 항목 | 권장 | 근거 |
|---|---|---|
| 서버 | uvicorn 0.54.0, 포트: Next 3000 / API 8000 / Memory 8001 / TensorBoard 6006 (모두 env 설정) | NFR-09 |
| 설정 | 앱 실행 설정 = 환경변수(+ 사용자가 작성하는 `.env`, 에이전트는 `.env.example`만 생성), 학습·평가 = `configs/*.yaml`(PyYAML) | NFR-04, FR-15 |
| 프로세스 기동 | `scripts/*.sh` 몇 개(api, memory, web, tensorboard). 프로세스 매니저 미도입 | D13(Docker 미사용), 과설계 회피 |
| 데이터 처리 | pandas 3.1.1(ETL), Fjelstul CSV → Canonical SQLite | FR-02 |
| README 그림 | `diagrams` 0.25.1(+ Graphviz apt, E-4), shields.io 정적 배지, Mermaid | 사용자 확정 |
| kill-switch | 외부 호출 경로별 플래그(예: AI 검증 on/off). CLAUDE.md §5 "새 경로는 kill-switch, 기본 비활성"을 greenfield에 어떻게 적용할지(기본 off로 둘지)는 G3에서 확인 | CLAUDE.md §5 |

---

## 11. 결정 필요 항목 요약

| # | 항목 | 권장안 | 한 줄 이유 |
|---|---|---|---|
| S0 | Python 복구(E-1) | 0-B: apt로 dev 헤더 설치 + pyenv 3.11.9 | 현 인터프리터에 sqlite3 없음 → SQLite 전부 차단. 기존 `/usr/local` 비파괴 |
| S1 | ML 버전 세트 | torch 2.14.1 / unsloth 2026.11.12 / transformers 5.17.0 / trl 1.15.0 / peft 0.22.0 / bnb 0.50.2 | Unsloth 상한 내 최신, pip 해석 성공. 런타임은 smoke로 검증 |
| S2 | CUDA wheel | 1-A PyPI 기본(CUDA 13.0), 실패 시 cu126 | extra index 없이 단순, 드라이버 13.5 지원 |
| S3 | Memory 서빙 | 2-B 별도 프로세스(8001) | Memory만 내려 학습 가능(NFR-02), 학습 중 관리자 조회(FR-29) |
| S4 | 프론트 | Next 16 App Router + TS, Client 중심, Tailwind 4 + shadcn/ui, Recharts, fetch+폴링 | 로직은 FastAPI 한 곳, 관리자 표·차트 최소 의존 |
| S5 | Node | Node 24 LTS via nvm (대안 26) | sudo 불필요, Windows npm 혼선 회피 |
| S6 | 세션 | 4-A DB 세션 테이블 + HttpOnly 쿠키, argon2-cffi | 즉시 무효화, `.env` 추가 비밀 불필요 |
| S7 | 연결 | 4-G Next rewrites 프록시 (60초 타임아웃 실측 필요) | CORS·쿠키 문제 제거 |
| S8 | ORM | 5-A SQLAlchemy 2.1 + Alembic(동기), Canonical은 sqlite3 읽기전용 | MariaDB 이전(NFR-15), FR-04 격리 |
| S9 | OpenAI·비용 | 6-A/6-D/6-G 공통 래퍼 + DB 원장 + usage 실측/tiktoken 추정 | 웹·CLI 공통 $20 캡(D2) |
| S10 | 근거 검색 | 7-A 엔티티 매칭(+필요 시 FTS5) | 의존성 0, 근거 추적 가능 |
| S11 | 검증 실행 | 8-B BackgroundTasks + CLI 재실행, 웹은 동기 엔드포인트 | 응답 지연·실패 격리(NFR-10) |
| S12 | 테스트 | pytest+TestClient+가짜 클라이언트 / 프론트 build+tsc+lint | NFR-12 범위를 GPU·비용 없이 |
| Q1 | (질문) 팀명 한국어 별칭 | — | 질문이 "브라질"처럼 한국어 팀명이면 엔티티 매칭(7-A)·Executive 엔티티 식별에 별칭 사전 필요. FR-07은 인명만 규정 |

### 미확인 목록
1. GPU 런타임 전체(torch cu130 + bnb 0.50.2 + xformers 0.0.36 + Unsloth on sm_89/WSL) — 의존성 해석만 확인(U-2).
2. bitsandbytes 0.50.2의 CUDA 13 바이너리 포함 여부, xformers 0.0.36(py3-none-any) 커널 포함 여부.
3. Next.js 16 rewrites 프록시 기본 타임아웃(30초로 기억, 60초 Executive와 충돌 가능).
4. openai 3.x SDK의 Chat Completions·구조화 출력 인터페이스.
5. gpt-4o-mini 공식 단가(U-1).
6. Node 24 LTS 종료일, shadcn 차트의 Recharts 기반 여부.
7. 재빌드 후 SQLite FTS5(trigram) 사용 가능 여부, `_lzma`/`_bz2` 누락이 datasets/pandas에 미치는 실제 영향.
8. passlib 유지보수 상태(비권장 처리).

---

## G2 확정 결과 (사용자 승인 "승인")

S1~S12는 권장안대로 확정. 변경·추가 사항:

| # | 확정 내용 |
|---|---|
| S0 (변경) | **Python 3.12 (deadsnakes PPA, apt `python3.12 python3.12-venv python3.12-dev`, 사용자가 sudo 실행)**. venv는 `python3.12 -m venv .venv`. 0-A/0-B/0-C 대신 이 방식. jammy용 `3.12.16-1+jammy1`(2026-10-26 게시, Launchpad API). |
| S1 (재확인) | Python 3.12 대상 `pip install --dry-run --python-version 3.12 --abi cp312 --only-binary=:all:` 해석 성공: torch 2.14.1(cp312 manylinux_2_28), torchvision 0.29.2, triton 3.8.0, unsloth/unsloth_zoo 2026.11.12, transformers 5.17.0, trl 1.15.0, peft 0.22.0, bitsandbytes 0.50.2, xformers 0.0.36, accelerate 1.16.0, datasets 4.8.5, torchao 0.18.0, 그 외 웹/DB 패키지 동일. **GPU 런타임은 여전히 미확인(U-2)**. |
| 추가 | **rapidfuzz 3.14.6** (cp312 wheel 확인) — 고유명사를 Canonical 엔티티 이름으로 스냅 |
| Q1 (해결) | 한국어 별칭 사전 없음. 고유명사(선수·팀·국가·감독)는 학습 QA·Memory 하위 질의 모두 영문 canonical 표기, 본문 한국어. Executive 엔티티 식별이 같은 호출에서 영문 canonical JSON 출력 → rapidfuzz 스냅 → 미매칭 시 그대로 통과 + trace "엔티티 미매칭". 최종 답변은 자연스러운 한국어. |
| kill-switch | 두지 않음(CLAUDE.md §5 개정). 구성요소별 실패 모드와 복구를 architecture.md 9장에 명시. |
| 10장 kill-switch 행 | 위 결정으로 대체(무효). |
