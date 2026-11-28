# 작업 목록 (G4 — 승인 대기)

- 상태: **v0 / G4 승인 대기** — 이 목록이 승인되기 전에는 코드를 작성하지 않는다.
- 입력: `docs/harness/architecture.md`(G3 승인본, 13장 권장안 승인), `docs/harness/requirements.md`(v2), `docs/harness/stack_candidates.md`(G2 확정), `worldcup-memory-project.md`(WMP), `CLAUDE.md`
- 표기: 관련 ID = FR/NFR/D/A(architecture.md 10장)/U(미확인). `GPU` = 로컬 GPU 사용, `API` = OpenAI 실호출(비용 발생), `수동` = 사용자가 직접 해야 하는 일(sudo, `.env` 기입, 비밀번호 입력, 승인 등).
- 작업 하나 = 브랜치 하나(`task/<작업id>`) = 리뷰 1회. 단위테스트는 기본 실행에서 GPU·네트워크·OpenAI를 쓰지 않는다(`gpu`/`network` 마커로 분리, 기본 제외). OpenAI 실호출은 22·23 운영 작업에서만 발생한다.
- 범위 밖(오케스트레이터 별도 작성): `README.md` 본문, `docs/assets/`, `docs/diagrams/`. 단 24번이 README '시작하기' 절만 갱신한다.

---

## 0. 진행 상태 (작업 완료·병합 시마다 갱신)

| 작업id | 작업명 | 상태 | 커밋 |
|---|---|---|---|
| 01-env-setup | 환경 구성 | ✅ main 병합 | 3f04f4f |
| 02-common-cli | 공통 모듈·CLI·Memory API 계약 | ✅ main 병합 | e491861 |
| 03-db-schema | 앱 DB 모델·마이그레이션 | ✅ main 병합 | ee7f690 |
| 04-llm-wrapper | OpenAI 래퍼·$20 하드캡 | ✅ main 병합 | 53cf188 |
| 05-ingestion | Fjelstul 원본 취득 | ✅ main 병합 | 60c6488 |
| 06-canonical-etl | Canonical SQLite ETL | ✅ main 병합 | 1e07915 |
| 07-wiki-docs | 지식 문서(Markdown) | ✅ main 병합 | 067ae4c |
| 08-test-set | 평가 질문 선정의·격리 | ⏸ 완료·병합 승인 대기 | 4893aa5 |
| 09-sql-qa | SQL 사실 QA | ⬜ 대기 | |
| 10-generator-qa | Generator QA (gpt-4o-mini) | ⬜ 대기 | |
| 11-split-dataset | 검증·중복 제거·분할 | ⬜ 대기 | |
| 12-training | QLoRA 학습 | ✅ main 병합 | 7a4e57e |
| 13-memory-server | Memory API 서버 | ✅ main 병합 | 8010032 |
| 14-executive | Executive 루프 | ⬜ 대기 | |
| 15-api-chat | 채팅 API | ⬜ 대기 | |
| 16-verification | AI 1차 검증 | ⬜ 대기 | |
| 17-admin-auth | 관리자 인증 | ⬜ 대기 | |
| 18-admin-api | 관리자 API | ⬜ 대기 | |
| 19-web-chat | 채팅 화면 | ⬜ 대기 | |
| 20-web-admin | 관리자 화면 | ⬜ 대기 | |
| 21-evaluation | 평가 실험 | ⬜ 대기 | |
| 22-smoke-e2e | smoke E2E · 중간 승인 게이트 | ⬜ 대기 | |
| 23-scale-up | 5,000/500/500 확대 | ⬜ 대기 | |
| 24-readme-start | README 시작하기 갱신 | ⬜ 대기 | |
| chore | 포트 8011 · §7 주석 규칙 · 구성도 교체 | ✅ main 병합 | c2db977 |

## 1. 트랙과 의존 그래프

| 트랙 | 작업 | 설명 |
|---|---|---|
| 0 공통 | 01 → 02 → {03, 04} | 환경·설정·Memory API 계약·DB·OpenAI 래퍼. 모든 트랙의 바닥 |
| G GPU | 12 → 13 | 학습 코드·Memory 서버. 02 이후 **데이터 없이** 손으로 만든 소형 fixture JSONL과 베이스 Qwen으로 개발·검증 가능 |
| D 데이터 | 05 → 06 → {07, 08} → 09 → 10 → 11 | ETL → 지식 문서 → 테스트 격리 → SQL QA → Generator QA → 검증·분할. 실제 학습 데이터의 유일한 공급원(크리티컬 패스) |
| W 웹·API | 14 → 15 → {16, 17} → 18 ; 19 → 20 | Executive·메인 API·검증·관리자 API·Next.js. 02의 Memory API 계약 + `FakeMemoryClient`(테스트) / 베이스 Qwen Memory 서버(수동 확인)로 학습 모델 없이 개발 가능 |
| E 평가 | 21 | 08(테스트 셋)·13(모델 로드)·14(Executive) 이후 |
| I 통합 | 22 [G-smoke] → 23 → 24 | smoke E2E 실행 → **중간 승인 게이트** → 5,000/500/500 확대 → README 시작하기 |

```mermaid
flowchart LR
  T01[01 env] --> T02[02 common/cli/계약]
  T02 --> T03[03 db] & T04[04 llm 래퍼]
  T02 --> T12[12 training] --> T13[13 memory 서버]
  T02 --> T05[05 fetch] --> T06[06 canonical ETL]
  T06 --> T07[07 wiki] & T08[08 test 격리]
  T08 --> T09[09 SQL QA] --> T10[10 Generator QA] --> T11[11 검증·분할]
  T04 --> T10
  T04 & T06 --> T14[14 entities+executive] --> T15[15 api chat]
  T03 --> T15
  T15 --> T16[16 검증] & T17[17 admin 인증]
  T07 --> T16
  T16 & T17 --> T18[18 admin 조회 API]
  T15 --> T19[19 web chat] --> T20[20 web admin]
  T18 --> T20
  T08 & T13 & T14 & T07 --> T21[21 evaluation]
  T11 & T12 & T13 & T20 & T21 --> T22{{22 smoke E2E<br/>G-smoke 게이트}}
  T22 --> T23[23 확대 5000/500/500] --> T24[24 README 시작하기]
```

---

## 2. 작업 표

| 작업id | 작업명 | 트랙 | 생성/수정 소스파일 | 각 파일 역할 | 의존 작업 | 스펙 요약 | 관련 ID | 완료 기준 | 단위테스트 대상 | GPU / API / 수동 |
|---|---|---|---|---|---|---|---|---|---|---|
| 01-env-setup | 개발 환경 구성 | 0 | `.gitignore`<br>`.env.example`<br>`.nvmrc`<br>`pyproject.toml`<br>`requirements.txt`<br>`src/footmemo/__init__.py`<br>`scripts/setup_venv.sh`<br>`scripts/check_env.py` | Git 제외 목록(`*:Zone.Identifier`, `.env`, `.env.*`(단 `.env.example` 허용), `.venv/`, `data/`, `models/`, `run/`, `experiments/`, `reports/`, `web/node_modules/`, `web/.next/`, `.claude/settings.local.json`, `__pycache__/`)<br>`OPENAI_API_KEY=` 한 줄 등 키 이름만<br>Node 24 고정<br>`footmemo` 패키지 정의(src 레이아웃, 콘솔 스크립트 `footmemo`)<br>arch 1.2 버전 `==` 고정<br>패키지 루트(빈 버전 문자열)<br>`python3.12 -m venv .venv` + `pip install -r requirements.txt -e .` (torch는 PyPI 기본, 실패 시 cu126 인덱스 주석)<br>U-2/U-8 점검: `sqlite3`/`lzma`/`bz2` import, `torch.cuda.is_available()`·장치명·sm_89, bf16 지원, bitsandbytes 4bit 소형 matmul, `import unsloth`, triton JIT 소형 커널, `which node npm`이 `~/.nvm/` 경로인지 | 없음 | `git init`(기존 `.env`가 추적되지 않음을 `git status`로 확인 후 첫 커밋). 기존 `/usr/local/bin/python3.11`·`/usr/bin/python3` alternatives 미변경. Node는 nvm v0.41.0 → `nvm install 24` | NFR-16, NFR-04, NFR-05, NFR-03, D13, A13, U-2, U-5, U-8 | `python scripts/check_env.py` 전 항목 PASS 출력, `git status`에 `.env`·`.claude/settings.local.json` 미표시 | `check_env.py` 자체가 점검 스크립트(pytest 대상 아님) | GPU(점검) / — / **수동: sudo apt 설치(3장), nvm 설치(셸 rc 수정)** |
| 02-common-cli | 공통 모듈·CLI 골격·Memory API 계약 | 0 | `src/footmemo/common/config.py`<br>`src/footmemo/common/paths.py`<br>`src/footmemo/common/io.py`<br>`src/footmemo/common/seed.py`<br>`src/footmemo/common/gpu_lock.py`<br>`src/footmemo/common/runmeta.py`<br>`src/footmemo/memory/__init__.py`<br>`src/footmemo/memory/schemas.py`<br>`src/footmemo/cli.py`<br>`tests/test_common.py`<br>`tests/test_import_rules.py` | env + `configs/*.yaml` 로딩(호스트/포트/DB URL 등 NFR-09)<br>프로젝트 경로 상수(data/, models/, run/ …)<br>원자적 쓰기(tmp→rename), JSONL append, 깨진 마지막 줄 무시 읽기<br>seed 42 고정<br>`run/gpu.lock` `fcntl.flock` 배타 락, 실패 시 소유 PID 메시지로 종료<br>실행 메타(데이터·프롬프트·설정·라이브러리 버전, git 해시, seed) 기록<br>torch import 없는 패키지 초기화<br>Memory API 요청/응답 스키마 `{question}`→`{answer, model_version}`, health 스키마 — W·G 트랙 공통 계약<br>`footmemo <subcommand>` 진입점(서브커맨드는 각 작업이 등록, argparse)<br>설정·원자적 쓰기·락 테스트<br>arch 2장 의존 규칙 1~3을 AST 검사로 강제 | 01 | 계약을 먼저 고정해 G 트랙과 W 트랙이 서로를 기다리지 않게 함 | NFR-02, NFR-03, NFR-09, FR-19, A2, A10, arch 2장 규칙 | `pytest` 통과, `footmemo --help` 동작 | 원자적 쓰기 중단 시 기존 파일 보존, 깨진 JSONL 마지막 줄 무시, 두 번째 락 획득 실패, import 규칙 위반 탐지 | — / — / — |
| 03-db-schema | 앱 DB 모델·마이그레이션 | 0 | `src/footmemo/db/models.py`<br>`src/footmemo/db/session.py`<br>`alembic.ini`<br>`migrations/env.py`<br>`migrations/versions/0001_initial.py`<br>`scripts/backup_app_db.sh`<br>`tests/test_db.py` | arch 6장 7개 테이블(SQLAlchemy 2, `JSON` 타입, UTC)<br>엔진·세션 팩토리(DB URL은 설정값)<br>Alembic 설정<br>모델 메타데이터 연결<br>초기 스키마<br>`app.db`를 `data/app/backups/app.<ts>.db`로 복사(마이그레이션 전)<br>임시 DB 대상 테스트 | 02 | SQLite 전용 문법 금지. `verifications.chat_log_id`·`feedback.chat_log_id` unique, `ai_label`/`admin_label` 분리 | FR-37, NFR-15, FR-25, FR-27, FR-34, NFR-07, D18, A9 | 임시 DB에 `alembic upgrade head`/`downgrade base` 성공 | 업그레이드/다운그레이드 왕복, unique 제약, JSON 컬럼 왕복, SQLite 방언 전용 구문 미사용 | — / — / **수동: 실제 `data/app/app.db`에 `alembic upgrade` 실행은 매번 사용자 승인** |
| 04-llm-wrapper | OpenAI 공통 래퍼·비용 하드캡 | 0 | `src/footmemo/llm/client.py`<br>`src/footmemo/llm/cost.py`<br>`src/footmemo/llm/usage_report.py`<br>`configs/pricing.yaml`<br>`tests/test_llm_cost.py` | chat 호출·JSON 출력 호출, timeout·재시도 한도, purpose(`qa_gen`/`verify`/`eval`/`executive`) 필수<br>tiktoken `o200k_base` 추정 → 트랜잭션 내 예약(`reserved`) → 확정(`committed`)/실패(`failed`, 0원), 초과 시 `CostCapExceeded`<br>사용처별 합계 집계<br>단가·하드캡 $20(U-1 설정값)<br>가짜 OpenAI 전송으로 테스트 | 02, 03 | 다른 모듈의 `openai` 직접 import 금지(02 규칙 테스트). CLI `cost report` 등록 | NFR-07, D2, FR-09, FR-25, A3, U-1, U-9 | 가짜 전송으로 캡 직전 허용·초과 차단·실패 시 비용 0 검증 | 캡 판정(committed+reserved+추정), 예외 시 `failed`, 재시도 횟수, 사용처별 리포트 합계 | — / API(인터페이스만, 테스트는 모의) / **수동: `.env`에 `OPENAI_API_KEY` 기입(22 이전까지)** |
| 05-ingestion | Fjelstul 원본 취득 | D | `src/footmemo/ingestion/fetch.py`<br>`tests/test_ingestion.py` | 지정 커밋의 CSV를 `data/raw/`로 취득, `SOURCE.json`(커밋 해시·취득일·URL·라이선스 문구 CC BY-NC-SA 4.0 불일치 메모) 기록, CLI `fetch-data`<br>로컬 fixture로 메타 기록 검증 | 02 | 이미 있으면 해시 비교 후 건너뜀. 취득 방법(git clone vs raw 파일 다운로드)은 Phase 4에서 확정 | FR-01, NFR-06, NFR-03 | `footmemo fetch-data` 후 `data/raw/SOURCE.json`에 커밋 해시 기록 | SOURCE.json 필드, 재실행 시 건너뜀 | — / GitHub 네트워크 / — |
| 06-canonical-etl | Canonical SQLite 구축·조회·이름 목록 | D | `src/footmemo/preprocessing/schema_map.py`<br>`src/footmemo/preprocessing/build.py`<br>`src/footmemo/preprocessing/export_names.py`<br>`src/footmemo/canonical/db.py`<br>`src/footmemo/canonical/queries.py`<br>`tests/fixtures/raw_mini/*.csv`<br>`tests/test_canonical.py` | 원본 테이블·컬럼 → Canonical 매핑 + 필수 컬럼 검사(누락 목록 출력)<br>2002~2022 필터·정규화, tmp 생성 후 rename, CLI `build-canonical`<br>`entity_names.json`(이름·타입·ID만)<br>`mode=ro` 읽기 전용 연결<br>사실 조회 SQL(검증·평가 정답·AI 검증 공용)<br>소형 원본 fixture<br>ETL 테스트 | 05 | 2022 우선 구현 후 6개 대회 확장. 승부차기/경기 중 득점, 등록/출전, 자책골 구분 | FR-02, FR-03, FR-04, D18, D22, A5, A9, U-11 | 실데이터로 6개 대회 경기·득점 수 조회 결과 출력, 이름 목록 건수·중복 이름 수 실측 기록(U-11) | 스키마 불일치 시 종료·이전 파일 유지, 득점 유형 구분, ro 연결 쓰기 실패, 이름 목록에 사실 필드 없음 | — / — / — |
| 07-wiki-docs | 지식 문서 생성 | D | `src/footmemo/wiki/render.py`<br>`src/footmemo/wiki/build.py`<br>`tests/test_wiki.py` | 엔티티 유형별(tournaments/teams/players/matches/managers/awards) 한국어 본문·영문 고유명사 Markdown 렌더링<br>전체 생성, front matter 메타(`document_id`, `source_table`, `source_record_ids`, `dataset_version`), CLI `build-docs`<br>fixture Canonical 대상 테스트 | 06 | 문서는 AI 검증 근거(16)·Oracle H(21)·Generator 입력(10)에 쓰임 | FR-05, FR-06, FR-07, D22 | `data/documents/`에 6개 유형 문서 생성, 전 문서 메타 4필드 존재 | 메타 필드 존재, 결정적 출력(동일 입력 동일 파일), 고유명사 영문 유지 | — / — / — |
| 08-test-set | 테스트 질문 선정의·격리 | D | `src/footmemo/synthesis/test_set.py`<br>`configs/qa_generation.yaml`<br>`tests/test_test_set.py` | 학습 QA 생성 전 테스트 질문(단일·다단계·범위 밖·덜 알려진 출전/경기/관계) 정의, SQL 정답, 그룹 ID 부여, `data/splits/test_*.jsonl`, CLI `define-tests`<br>규모(smoke/full)·유형 비중·seed 설정<br>결정성·정답 테스트 | 06 | 이후 분할(11)이 이 그룹 ID로 교집합 0 검사 | FR-13, FR-33, NFR-11, FR-10 | smoke 규모 테스트 셋 파일 생성 + 실행 메타 기록 | seed 고정 결정성, 정답이 SQL 결과와 일치, 그룹 ID 유일 | — / — / — |
| 09-sql-qa | SQL 사실 QA·자동 검증 | D | `src/footmemo/synthesis/sql_qa.py`<br>`src/footmemo/synthesis/verify.py`<br>`tests/test_sql_qa.py` | QA 유형(단일/통합/역방향/다단계/범위 밖) 템플릿별 SQL 사실 QA 생성(검증용 형식 `id, question, answer, qa_type, source_ids, verified`)<br>QA를 원본 레코드 SQL로 재확인(연도·이름 오류 탐지)<br>테스트 | 08 | 테스트 정답 관계를 직접 묻는 QA는 생성 단계에서 제외 표시 | FR-08, FR-10, FR-11, FR-12, FR-13 | smoke 규모 SQL QA 생성, 전부 `verified=true` | 템플릿 정답 일치, 오답 주입 시 검증 실패, 유형 비중 설정 반영 | — / — / — |
| 10-generator-qa | Generator QA(표현 다양화·관계형) | D | `src/footmemo/synthesis/generator.py`<br>`configs/prompts/generator/v1.md`<br>`tests/test_generator.py` | gpt-4o-mini로 표현 변형·Consolidation/Verification/Entity Surfacing/Cross-document QA 생성, 배치 단위 append, 재실행 시 완료 ID 건너뜀, 결과를 09 `verify`로 재검증, CLI `gen-qa`<br>버전 관리 프롬프트<br>가짜 llm으로 테스트 | 09, 04, 07 | 고유명사 영문 canonical 유지 검사, 표현 변형은 원 QA 그룹 ID 상속 | FR-09, FR-07, FR-12, NFR-07, D1, D22 | 가짜 llm으로 전체 흐름 통과(실호출은 22) | 재개 시 중복 호출 없음, 출력 스키마, 영문 고유명사 누락 시 폐기, 그룹 ID 상속 | — / API(실행 시) / — |
| 11-split-dataset | 중복 제거·그룹 분할·학습 JSONL·통계 | D | `src/footmemo/synthesis/dedup.py`<br>`src/footmemo/synthesis/split.py`<br>`src/footmemo/synthesis/export.py`<br>`src/footmemo/synthesis/stats.py`<br>`tests/test_split.py` | 정규화 기반 중복·모호 질문 제거<br>그룹 단위 train/val 분할 + test 그룹 교집합 0 검사(위반 시 파일 미생성)<br>학습 JSONL(`messages`, 근거 문서 미포함)<br>`reports/dataset_stats.json`(유형별·분할별 개수, 엔티티 커버리지), CLI `split` | 10, 08 | 산출물은 원자적 쓰기 | FR-11, FR-12, FR-13, FR-26, NFR-11 | 교집합 0 확인 로그 + train/val JSONL + stats 파일 생성 | 교집합 >0 시 종료·미생성, 그룹 분리 보장, messages 형식, stats 합계 일치 | — / — / — |
| 12-training | QLoRA 학습·metrics 기록 | G | `src/footmemo/training/data.py`<br>`src/footmemo/training/metrics.py`<br>`src/footmemo/training/train.py`<br>`configs/training.yaml`<br>`scripts/run_tensorboard.sh`<br>`tests/fixtures/tiny_train.jsonl`<br>`tests/test_training.py` | JSONL → chat template 데이터셋<br>step 콜백: train/eval loss, lr, tokens/sec, peak VRAM, 진행률, ETA → `metrics.jsonl`/`metrics.csv`/TensorBoard<br>Unsloth 4bit QLoRA SFT, GPU 락, `models/memory/<run_id>/adapter`, 종료 시 학습 시간·체크포인트별 val 정확도(정규화 EM) 기록, CLI `train`<br>WMP 7장 초기값(r16/α32, bs1×ga8, len1024, 3ep, 2e-4, 8bit AdamW, GC, seed42)<br>TensorBoard 기동(127.0.0.1:6006)<br>손으로 만든 소형 QA 20~50건<br>CPU 테스트 + `gpu` 마커 smoke | 02 | 데이터 트랙 완료 전 fixture로 GPU 런타임(U-2)·VRAM(FR-16)을 조기 실측. OOM 시 1024→512, r16→8 절차는 config 변경 + 새 run | FR-15, FR-16, FR-17, NFR-01, NFR-02, NFR-17, D16, D17, A2, A10, U-2 | fixture로 수 step 학습 → 어댑터 저장 + metrics·tb 생성 + peak VRAM 실측값 기록 | 콜백 기록 형식·ETA 계산, 설정 로드, (gpu) 5 step 학습 | **GPU** / — / — |
| 13-memory-server | Memory 모델 로드·서버(8011) | G | `src/footmemo/memory/model.py`<br>`src/footmemo/memory/server.py`<br>`scripts/run_memory.sh`<br>`tests/test_memory_server.py` | 베이스 4bit + 선택적 LoRA 어댑터(`MEMORY_ADAPTER_PATH`) 로드, 생성 함수(서버·평가 공용)<br>FastAPI `POST /api/v1/memory/query`, `GET /api/v1/memory/health`, 기동 시 GPU 락, 127.0.0.1<br>uvicorn 기동<br>생성 함수 모의로 계약 테스트 + `gpu` 마커 | 12, 02 | 어댑터 없으면 베이스 Qwen으로 동작(W 트랙 수동 확인·QWEN_BASE 평가용). OOM은 500 → 호출 측 `memory_unavailable` | FR-19, NFR-02, NFR-10, A1, A2 | 베이스 Qwen으로 서버 기동, curl 질의 응답, 락 보유 중 학습 CLI 즉시 종료 확인 | 02 계약 준수, 어댑터 경로 오류 시 기동 실패, (gpu) 실제 생성 | **GPU** / HF Hub(최초 다운로드) / — |
| 14-executive | 엔티티 스냅·Executive 루프 | W | `src/footmemo/entities/snap.py`<br>`src/footmemo/executive/memory_client.py`<br>`src/footmemo/executive/loop.py`<br>`configs/executive.yaml`<br>`configs/prompts/executive/v1.md`<br>`tests/test_executive.py` | `entity_names.json` 로드 + rapidfuzz 스냅(임계값 설정값), 미매칭은 통과<br>`MemoryClient` 프로토콜, `HttpMemoryClient`(httpx), `FakeMemoryClient`(테스트)<br>엔티티 JSON → 스냅 → 하위 질의·Memory 호출(≤3회, 60초, 라운드당 하위 질의 상한) → 한국어 종합, `status`·`uncertain_reason`·trace 단계 산출, JSON 파싱 실패 1회 재요청<br>반복·시간·임계값 설정<br>프롬프트 | 04, 06(이름 목록 형식), 02(계약) | torch·canonical import 금지. 단일 질의 모드(E)와 반복 모드(F)를 설정으로 선택 | FR-20, FR-21, FR-23, FR-04, D15, D22, A4, A5, U-11 | 가짜 llm + Fake Memory로 6개 uncertain 사유 전부 재현 | 스냅 매칭/미매칭 trace, timeout·iteration_limit·memory_unavailable·cost_cap·openai_error·parse_error, E/F 모드 차이 | — / API(실행 시) / — |
| 15-api-chat | 메인 API: 채팅·피드백·health | W | `src/footmemo/api/main.py`<br>`src/footmemo/api/deps.py`<br>`src/footmemo/api/schemas.py`<br>`src/footmemo/api/routes/chat.py`<br>`src/footmemo/api/routes/feedback.py`<br>`src/footmemo/api/services/chat_store.py`<br>`scripts/run_api.sh`<br>`tests/test_api_chat.py` | 앱 팩토리, 라우터 등록, 설정(CORS·호스트) 주입<br>DB 세션·Executive·MemoryClient 의존성 주입<br>요청/응답 모델<br>`POST /api/v1/chat`<br>`POST /api/v1/chat/{id}/feedback`(재제출 시 갱신)<br>`chat_logs`·`chat_trace_steps` 저장<br>uvicorn 기동(127.0.0.1:8000)<br>TestClient 테스트 | 14, 03 | `GET /api/v1/health`에 `memory_reachable`. 사용자 경로는 예외 대신 `uncertain` | FR-22~25, FR-34, NFR-02, NFR-10, A1, A8 | Fake Memory로 채팅 → DB 저장 → 피드백 갱신 테스트 통과, 베이스 Qwen 서버 대상 수동 curl 1회 | 응답 계약, trace 저장, 피드백 upsert, Memory 다운 시 `uncertain(memory_unavailable)` | — / API(실행 시) / — |
| 16-verification | 근거 검색·AI 1차 검증 | W | `src/footmemo/retrieval/evidence.py`<br>`src/footmemo/verification/verifier.py`<br>`src/footmemo/verification/runner.py`<br>`configs/prompts/verifier/v1.md`<br>`src/footmemo/api/routes/chat.py`(수정)<br>`tests/test_verification.py` | 엔티티 → 지식 문서 + Canonical 사실 조회<br>gpt-4o-mini 라벨(정답/오답/근거없음/부분정답) + 근거 파싱<br>`verifications` 갱신(pending/done/failed), CLI `verify --pending`<br>프롬프트<br>채팅 응답 후 BackgroundTasks로 검증 등록 | 15, 06, 07, 04 | 검증 실패가 채팅 응답에 영향 없음. AI 라벨 보존 | FR-27, D8, D19, NFR-10, A6 | 가짜 llm으로 pending→done/failed 전이 및 CLI 재실행 통과 | 라벨 4종 파싱, 실패 시 `failed`·채팅 무영향, pending 재실행, 근거 검색 fixture | — / API(실행 시) / — |
| 17-admin-auth | 관리자 인증·계정 CLI | W | `src/footmemo/api/auth.py`<br>`src/footmemo/api/routes/admin_auth.py`<br>`tests/test_admin_auth.py` | argon2id 해시, 세션 토큰 생성·해시 저장·만료·폐기, HttpOnly 쿠키, 관리자 의존성(401)<br>`login`/`logout`/`me`, CLI `admin create <username>`(getpass 입력)<br>인증 테스트 | 15 | `admin set-password` 포함 여부는 Phase 4 결정(미확인) | FR-30, NFR-18, D6, D20, A7 | 로그인→me→logout→401 흐름 테스트 통과 | 평문 미저장, 잘못된 비밀번호, 만료·폐기 세션 401 | — / — / **수동: 관리자 비밀번호 입력** |
| 18-admin-api | 관리자 조회·검수 API | W | `src/footmemo/api/routes/admin_stats.py`<br>`src/footmemo/api/routes/admin_chats.py`<br>`src/footmemo/api/routes/admin_feedback.py`<br>`src/footmemo/api/routes/admin_files.py`<br>`src/footmemo/api/services/stats.py`<br>`src/footmemo/api/services/files.py`<br>`tests/test_admin_api.py` | `stats/usage`·`stats/dataset`<br>`chats` 목록·필터·상세, `PUT …/verification`<br>`feedback` 목록·필터<br>`experiments`·`training/runs`·`metrics?since_step`<br>질문 수·평균/P95 지연·Memory 호출·사용처별 비용·👍/👎·라벨 분포 집계<br>`reports/`·`experiments/` 읽기(깨진 마지막 줄 무시) | 17, 16 (파일 형식: 11·12·21 산출물 fixture로 대체) | 조회·검수 전용, 실행 엔드포인트 없음 | FR-26~29, FR-35, FR-36, D9, D10, A10 | 전 엔드포인트 인증 없이 401, fixture 기반 응답 테스트 통과 | P95 계산, 필터, admin_label 갱신 시 ai_label 보존, metrics 증분 조회 | — / — / — |
| 19-web-chat | Next.js 골격·채팅 화면 | W | `web/package.json`<br>`web/next.config.ts`<br>`web/tsconfig.json` 외 Next·Tailwind·ESLint 설정<br>`web/app/layout.tsx`<br>`web/app/page.tsx`<br>`web/components/chat/*.tsx`<br>`web/lib/api.ts`<br>`scripts/run_web.sh` | 버전 고정(Next 16.4, React 19, Tailwind 4.3, Recharts 3.11)<br>`/api/*` → 8000 rewrites, 프록시 타임아웃 > 60초(U-7 확인)<br>TS·스타일·린트 설정<br>공통 레이아웃<br>질문 입력·답변·trace(엔티티 미매칭 포함)·👍/👎·코멘트<br>입력창·답변·trace·피드백 컴포넌트(shadcn/ui 필요분만)<br>fetch 래퍼<br>`next dev`/`next start`(127.0.0.1:3000) | 15, 01(Node) | 표시 전용, 로직은 FastAPI | FR-22~24, FR-34, D5, D14, A8, U-7 | `tsc --noEmit`·ESLint·`next build` 통과 + 브라우저에서 채팅 1회(Fake/베이스 Qwen) | 타입체크·린트·빌드 | — / — / — |
| 20-web-admin | 관리자 화면 | W | `web/app/admin/login/page.tsx`<br>`web/app/admin/page.tsx`<br>`web/app/admin/chats/page.tsx`, `[id]/page.tsx`<br>`web/app/admin/feedback/page.tsx`<br>`web/app/admin/experiments/page.tsx`<br>`web/app/admin/training/page.tsx`<br>`web/components/admin/*.tsx`<br>`web/lib/usePolling.ts` | 로그인<br>통계(사용·데이터셋, Recharts)<br>검증 목록·필터 / 상세·최종 라벨 수정<br>피드백 목록<br>실험군별 지표 표·차트<br>loss 그래프·진행률/ETA·peak VRAM 폴링 + TensorBoard 링크<br>공용 표·차트·가드(`/admin/me` 401 → 로그인)<br>주기 폴링 훅 | 19, 18 | 접근 강제는 API, 화면 가드는 편의 | FR-26~30, FR-35, D10, D17, NFR-18 | 빌드 통과 + fixture 데이터로 6개 화면 수동 확인 | 타입체크·린트·빌드 | — / — / — |
| 21-evaluation | 오프라인 평가·리포트 | E | `src/footmemo/evaluation/groups.py`<br>`src/footmemo/evaluation/inprocess_client.py`<br>`src/footmemo/evaluation/metrics.py`<br>`src/footmemo/evaluation/judge.py`<br>`src/footmemo/evaluation/report.py`<br>`configs/evaluation.yaml`<br>`configs/prompts/judge/v1.md`<br>`tests/test_evaluation.py` | 실험군 A(이름 목록 미사용)·QWEN_BASE·QWEN_FT·E·F·H(정답 근거 문서 제공) 실행기<br>13 생성 함수를 쓰는 in-process `MemoryClient`<br>EM, Token/Set F1, Multi-hop Acc, Unsupported Claim Rate, Abstention Acc, Latency 평균·P95, 호출·토큰·비용, Build Cost, Peak VRAM<br>gpt-4o-mini 자동 채점<br>`reports/eval/<run_id>/*.json,csv` 완료 시 원자적 기록, 측정 모드 `in-process`·"엔티티 표기 정규화 사용(E/F)"·반복 예산 명시<br>그룹·설정<br>채점 프롬프트 | 08, 13, 14, 07, 04 | GPU 락 보유, CLI `eval --groups …` | FR-18, FR-31~33, FR-36, FR-04, D3, D23, A11, NFR-13 | 가짜 llm·가짜 생성 함수로 6개 그룹 리포트 생성 테스트 통과 | 지표 계산 고정 사례, A 그룹이 이름 목록 미사용, 리포트 형식·원자적 기록, 측정 모드 기록 | **GPU** / API(실행 시) / — |
| 22-smoke-e2e | smoke E2E 실행 **[G-smoke 게이트]** | I | `scripts/smoke_pipeline.sh`<br>`configs/qa_generation.yaml`(smoke 값 확인) | `fetch-data → build-canonical → build-docs → define-tests → gen-qa → split → train → eval` 순차 실행, 단계별 산출물 존재 확인<br>train 200~500 규모 | 01~21 전부 | 실제 OpenAI 호출·실제 학습. 학습/평가 전 Memory 서버 중지 → 완료 후 학습 어댑터로 재기동 → 웹 채팅·관리자 화면 E2E 확인. 실측값(VRAM·시간·비용·정확도, U-10)을 G-smoke 보고에 그대로 제시 | FR-14, D11, FR-16, NFR-13, U-10 | E2E 1회 완료 + 실측 보고 → **사용자 승인 전 23 진행 금지** | (운영 작업, 신규 단위테스트 없음; 전체 `pytest` 재통과) | **GPU / API / 수동: `.env` 키, `app.db` 마이그레이션 승인, 관리자 계정 생성, 게이트 승인** |
| 23-scale-up | 데이터 5,000/500/500 확대·재학습·재평가 | I | `configs/qa_generation.yaml`(수정)<br>`configs/training.yaml`(필요 시 수정) | 규모 값 변경<br>smoke 실측 기반 조정(OOM 시 len/rank 축소) | 22 + G-smoke 승인 | gen-qa·split·train·eval 재실행, 새 run_id(이전 run 보존), 하드캡 $20 잔액 확인 후 진행 | FR-14, D11, NFR-07, FR-31 | 확대 데이터로 학습·6개 그룹 평가 리포트 생성 | (설정 변경만, 전체 `pytest` 재통과) | **GPU / API / 수동: 비용 확인·승인** |
| 24-readme-start | README '시작하기' 갱신 | I | `README.md`('시작하기' 절만 수정) | sudo 설치·venv·nvm·`.env`·마이그레이션·관리자 생성·기동 스크립트·CLI 순서 | 23 (최소 22) | 다른 절·`docs/assets`·`docs/diagrams`는 손대지 않음 | D21, NFR-16 | 새 셸에서 문서 순서대로 기동 가능함을 확인 | — | — / — / — |

---

## 3. 사용자 수동 작업

| 시점 | 작업 | 명령/내용 |
|---|---|---|
| 01 이전 | Python 3.12·빌드 도구·Graphviz 설치(sudo) | `sudo apt update && sudo apt install -y software-properties-common`<br>`sudo add-apt-repository -y ppa:deadsnakes/ppa && sudo apt update`<br>`sudo apt install -y python3.12 python3.12-venv python3.12-dev build-essential graphviz`<br>확인: `python3.12 -c "import sqlite3, lzma, bz2; print(sqlite3.sqlite_version)"` (실패 시 `libsqlite3-0` 설치 여부 확인 — U-8) |
| 01 | Node 24 설치(sudo 불필요, `~/.bashrc` 수정) | nvm v0.41.0 설치 스크립트 실행 → 새 셸 → `nvm install 24` → `which node npm`이 `~/.nvm/...`인지 확인. 에이전트 실행 원하면 승인 필요 |
| 04~22 사이 | OpenAI 키 기입 | `.env`에 `OPENAI_API_KEY=...` (에이전트는 `.env`를 읽거나 쓰지 않음) |
| 15·22 | 앱 DB 마이그레이션 승인 | `scripts/backup_app_db.sh` 후 `alembic upgrade head` — 실행마다 승인 |
| 17·22 | 관리자 계정 생성 | `footmemo admin create <username>` 후 비밀번호 직접 입력 |
| 12·13·21·22·23 | GPU 단일 소유 운영 | 학습/평가 전 Memory 서버 중지, 끝나면 재기동(락이 위반 시 즉시 종료시킴) |
| 22 | **G-smoke 게이트 승인** | smoke 실측 보고 검토 후 확대 여부 결정 |
| 23 | 비용 확인 | `footmemo cost report`로 누적 확인, 하드캡 상향은 사용자 결정 |
| 매 작업 | 브랜치 리뷰·머지 승인 | 작업당 1브랜치 |

---

## 4. 권장 실행 순서와 이유

**권장 순서:** `01 → 02 → 12 → 13 → 03 → 04 → 05 → 06 → 07 → 08 → 09 → 10 → 11 → 14 → 15 → 16 → 17 → 18 → 19 → 20 → 21 → 22[G-smoke] → 23 → 24`

질문 "파인튜닝 코드를 먼저 작성해 모델이 나온 뒤 채팅을 구현하는 게 맞나?"에 대한 답:
1. **파인튜닝 *코드*를 앞에 두는 것은 맞다.** 가장 큰 미확인 위험이 GPU 런타임(U-2: torch 2.14.1/CUDA 13.0 + bitsandbytes + Unsloth on WSL/sm_89/Py3.12)과 8GB VRAM 여유(FR-16)다. 실패하면 torch 인덱스 전환·버전 재고정이 필요해 다른 작업의 전제가 바뀔 수 있다. 그래서 12·13을 02 직후에 두고, 데이터 없이 `tests/fixtures/tiny_train.jsonl`로 학습·어댑터 저장·VRAM 실측까지 끝낸다.
2. **학습된 *모델*이 나올 때까지 채팅을 미룰 필요는 없다.** 실제 학습 데이터는 D 트랙(05~11, OpenAI 생성 포함)이 끝나야 생기고, 그 학습은 22에서 처음 돈다. 채팅·관리자(W 트랙)는 02에서 고정한 Memory API 계약 + `FakeMemoryClient`(단위테스트)와 어댑터 없는 베이스 Qwen Memory 서버(수동 확인)로 개발할 수 있다. 학습 모델은 나중에 `MEMORY_ADAPTER_PATH`만 바꿔 연결된다.
3. **D 트랙을 W 트랙보다 먼저 두는 이유:** D가 크리티컬 패스이고, W의 엔티티 스냅 임계값(U-11)과 AI 검증 근거(16)가 실제 `entity_names.json`·지식 문서·Canonical에 의존한다. fixture로 대체는 가능하지만 실데이터로 맞추는 편이 재작업이 적다.
4. **FR-14 때문에 G-smoke 게이트(22)는 웹·관리자까지 끝난 뒤에 있다.** smoke 규모 E2E가 "ETL→QA→학습→웹→관리자"를 모두 포함해야 하므로, 21까지 완료 후 22에서 한 번에 실데이터로 돌리고 실측 보고 → 사용자 승인 → 23 확대 순서다.

병렬 가능 구간(에이전트·사람이 여럿일 때): 02 이후 {G 트랙 12·13}, {0 트랙 03·04 → D 트랙 05~11}, {W 트랙 14~20(fixture 사용)}은 서로 독립. 합류점은 21(08·13·14 필요)과 22.

---

## 5. 미확인 / Phase 4 결정 필요

| # | 항목 | 처리 작업 |
|---|---|---|
| U-1 | gpt-4o-mini 공식 단가(설정값으로 둠) | 04 |
| U-2 | GPU 런타임 전체 동작 | 01(점검), 12(학습 실측) |
| U-7 | Next.js 16 rewrites 프록시 타임아웃 설정 방법 | 19 |
| U-8 | deadsnakes 3.12의 `_sqlite3`/`_lzma`/`_bz2`, triton JIT 컴파일러 필요 여부 | 01 |
| U-9 | openai 3.x SDK 구조화 출력 인터페이스 | 04 |
| U-10 | 영문 고유명사 + 한국어 본문 학습 품질 | 22 |
| U-11 | 스냅 임계값·동명이인 처리 | 06(실측), 14 |
| P-1 | `.env` 로딩 방식: 고정 패키지 목록에 `python-dotenv` 없음 → 추가할지, 기동 스크립트에서 `set -a; . ./.env`로 넘길지 | 02 (승인 필요) |
| P-2 | Fjelstul 취득 방식(git clone 지정 커밋 vs raw 파일 다운로드) | 05 |
| P-3 | `admin set-password` CLI 포함 여부 | 17 |
| P-4 | CLI 프레임워크: 고정 목록에 typer/click 없음 → stdlib argparse로 가정 | 02 |
| P-5 | 첫 커밋 범위(docs/harness, CLAUDE.md, WMP 포함 여부)와 브랜치 운용(작업당 브랜치 → main 머지) | 01 |

---

## G4 승인 결과 (2026-11-28, 사용자 "승인")

| # | 결정 |
|---|---|
| P-1 | `python-dotenv` 추가해 `.env` 로드 |
| P-2 | Fjelstul 데이터는 지정 커밋으로 `git clone` (SOURCE.json에 커밋 해시 기록) |
| P-3 | `footmemo admin set-password <username>` CLI 포함 (17-admin-auth) |
| P-4 | CLI는 표준 argparse |
| P-5a | 첫 커밋에 docs/harness, CLAUDE.md, worldcup-memory-project.md, README.md, docs/assets, docs/diagrams 포함 (`.env` 제외 확인 후) |
| P-5b | 기본 브랜치 `main` |
| P-5c | G5 병합 승인은 **트랙 단위 묶음**으로 받는다 (예: "01~04 병합 승인") |
| P-6 | nvm 설치(`~/.bashrc` 수정 포함)는 01-env-setup에서 에이전트가 실행 |

### 병합 방식 변경 (2026-11-28, 사용자 지시)
P-5c(트랙 단위 묶음 승인)를 대체: **작업 하나가 끝날 때마다** 테스트 통과 확인 → `main`에 병합(fast-forward) → `git push origin main` → `main`에서 다음 작업 브랜치(`task/<작업id>`) 생성. 원격: github.com/r0cketspan/FootMemo (public).
