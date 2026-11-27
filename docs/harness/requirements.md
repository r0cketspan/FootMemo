# 요구사항 문서 (v2 — G3 아키텍처 반영)

- 상태: **v2 / G3 승인 후 갱신** (architecture.md 12장 반영)
- 입력 문서: `worldcup-memory-project.md` (이하 `WMP`)
- 사용자 요청 원문: "worldcup-memory-project.md 를 읽고 프로젝트 설계를 해보자. 실제로 여기서 모델가지고 파인튜닝까지하고 간단한 웹으로 질문날리고 추가로 관리자페이지에서 통계 및 검증및 평가할수도 있게"
- 표기: `미확인` = 실측·추가 확인이 필요한 항목. `[Dn]` = 5장 확정 결정 번호(이전 Qn과 동일 번호).
- 변경 이력: v0(초안, 질문 15개) → v1(질문 Q1~Q15 답변 반영, FR-34~37·NFR-15~18 추가) → v2(architecture.md 12장 반영: Python 3.12, 고유명사 영문 canonical(D22), FR-04 개정, 평가 latency 측정 방식(D23), CLAUDE.md §5 개정 반영 — kill-switch 없음)

---

## 1. 배경 / 목표

### 1.1 배경
- 월드컵 지식을 소형 LLM(Qwen2.5-1.5B-Instruct)에 QLoRA로 학습시키고, Executive LLM이 이를 지식 저장소처럼 반복 질의하는 MeMo 방식을 구현한다 (WMP:13-15, WMP:6-7).
- 원본 연구 질문은 Graph RAG와의 비교(WMP:399)이나, 본 프로젝트는 Graph RAG/LLM Wiki 비교를 **범위 밖**으로 두고 MeMo 단독 효과(기준점 A·Qwen 원본·Oracle H 대비)를 측정한다 [D3, D4].
- 초기 범위: 2002~2022 남자 월드컵 6개 대회 (WMP:8, WMP:32).

### 1.2 현재 상태 (확인 결과)
- 작업 디렉터리에는 `CLAUDE.md`, `worldcup-memory-project.md`, `.claude/settings.local.json`, `docs/harness/`만 존재. 소스코드·데이터 없음, git 저장소 아님 (greenfield).
- 환경 실측: `nvidia-smi` → NVIDIA GeForce RTX 4060, 8188 MiB, driver 621.01. Python 3.11.9(`/usr/local/bin/python3.11`, 소스 빌드) — **`_sqlite3`/`_bz2`/`_lzma`/`_uuid` 모듈 누락** 발견(`import sqlite3` → `ModuleNotFoundError: No module named '_sqlite3'`, stack_candidates.md:15 E-1) → Python 3.12.x(deadsnakes)로 전환(D13). `nvcc`/`uv`/`conda` PATH에 없음. `node` 명령 없음, `npm`은 11.20.0 응답(Windows 측 npm 노출로 추정 — **미확인**). PyTorch/CUDA 설치 여부 **미확인**.

### 1.3 목표
1. Fjelstul 데이터 ETL → 지식 문서 → Reflection QA 생성 → Qwen2.5-1.5B QLoRA(Unsloth) 파인튜닝을 **이 머신에서 실제 수행**.
2. 공개(로그인 없는) 웹 채팅 UI에서 질문 → Executive(gpt-4o-mini) + Memory Model 응답, trace 표시, 👍/👎 피드백.
3. 관리자 페이지(로그인 필수): 통계, 채팅 답변 검증(AI 1차 + 관리자 최종), 실험 결과·사용자 피드백 조회, 학습 현황 조회.

### 1.4 원본 문서와의 차이 (확정)
- **C-1 프론트엔드**: WMP:311("MVP에서는 프론트엔드 없이 Python")과 달리, 사용자 요청에 따라 FastAPI + Next.js 웹 UI/관리자 페이지를 MVP에 포함 [D5]. 최종 스택은 G2(설계)에서 확정.
- **C-2 실험군**: WMP:266-275 중 A, E, F, H + Qwen 원본/학습본 단독만 포함. B, C, D, G 제외 [D3].
- **C-3 데이터 규모**: smoke(train 200~500) E2E 후 중간 승인 게이트, 이후 5,000/500/500 확대 [D11].
- **C-4 Graph RAG**: WMP:306의 기존 프로젝트 재사용·비교·하이브리드 모드 전부 범위 밖 [D4].
- **C-5 검증 대상**: 관리자 '검증'은 채팅 답변 대상. 학습 QA는 WMP:183대로 SQL 기반 자동 검증만 수행 [D8].

---

## 2. 기능 요구사항 (FR)

### 2.1 데이터 수집 / ETL
| ID | 요구사항 | 근거 | 상태 |
|---|---|---|---|
| FR-01 | Fjelstul World Cup Database를 `data/raw/`에 취득하고 원본 파일·버전(커밋 해시)·취득일·출처·라이선스를 기록한다. | WMP:44-48 | 확정 |
| FR-02 | 2002~2022 6개 대회 대상으로 Tournament/Team/Player/Manager/Match/Goal/Squad·Appearance/Award 엔티티를 정규화하여 Canonical SQLite에 적재한다. 실제 테이블·필드명은 원본 스키마에 맞춰 매핑. 구현 순서는 2022 우선. | WMP:50-63, WMP:72, WMP:366, WMP:372 | 확정 |
| FR-03 | 승부차기 득점/경기 중 득점, 선수단 등록/실제 출전, 자책골을 구분한다. | WMP:63 | 확정 |
| FR-04 | Canonical SQLite는 사실 검증·평가 정답 생성·채팅 답변 AI 검증(FR-27)에만 사용하고, MeMo 추론 경로(Executive/Memory)에는 제공하지 않는다. **예외(v2 개정)**: Canonical에서 추출한 엔티티 이름 목록(이름·타입·ID만, 사실·관계 없음)은 추론 경로의 엔티티 스냅(FR-20)에 사용할 수 있다. 실험군 E/F만 사용하고 A는 사용하지 않으며, 평가 리포트에 "엔티티 표기 정규화 사용"을 표기한다. | WMP:82, WMP:262, D8, D22, architecture.md A5 | 확정 (v2 개정) |

### 2.2 지식 문서 생성
| ID | 요구사항 | 근거 | 상태 |
|---|---|---|---|
| FR-05 | tournaments/teams/players/matches/managers/awards 단위 Markdown 지식 문서를 생성한다. | WMP:107-117 | 확정 |
| FR-06 | 문서마다 `document_id`, `source_table`, `source_record_ids`, `dataset_version` 메타데이터를 관리한다. | WMP:132 | 확정 |
| FR-07 | 문서·QA 본문은 한국어, **고유명사(선수·팀·국가·감독)는 영문 canonical 표기**를 사용한다(학습 QA·Memory 하위 질의 포함). 한국어 고유명사 매핑은 하지 않는다. | WMP:132, D12, D22 | 확정 (v2 갱신) |

### 2.3 Reflection QA 생성 및 검증
| ID | 요구사항 | 근거 | 상태 |
|---|---|---|---|
| FR-08 | SQL로 검증 가능한 사실 QA를 Python/SQL로 생성한다. | WMP:136 | 확정 |
| FR-09 | Generator LLM(OpenAI gpt-4o-mini)으로 질문 표현 다양화 및 관계형 QA(Consolidation, Verification, Entity Surfacing, Cross-document Synthesis)를 생성한다. 호출 토큰·비용을 기록한다(NFR-07). | WMP:136-144, D1, D2 | 확정 |
| FR-10 | QA 유형 비중 초기 목표(단일 35/통합 25/역방향 15/다단계 20/범위 밖 5%)를 설정값으로 관리한다. | WMP:148-156 | 확정 |
| FR-11 | QA를 검증·추적용 형식(`id, question, answer, qa_type, source_ids, verified`)과 학습용 JSONL(`messages`) 두 형식으로 저장한다. 학습 입력에 근거 문서를 포함하지 않는다. | WMP:158-179 | 확정 |
| FR-12 | 모든 학습 QA를 원본 레코드로 SQL 기반 자동 사실 확인하고, 의미 중복·잘못된 연도/이름·모호 질문을 제거한다. (AI 검증·관리자 검수 대상 아님) | WMP:183-184, D8 | 확정 |
| FR-13 | 테스트 질문을 학습 QA 생성 **전에** 독립 정의·격리하고, 표현 변형 그룹 단위로 train/val/test를 분할한다. 다단계 테스트의 정답 관계를 직접 묻는 동일·유사 QA는 학습에서 제외한다. | WMP:185-188 | 확정 |
| FR-14 | 1단계: train 200~500 QA로 ETL→QA→학습→웹→관리자 E2E 완료 후 **중간 승인 게이트**. 2단계: 5,000/500/500으로 확대. | WMP:190-196, D11 | 확정 |

### 2.4 Memory Model 파인튜닝
| ID | 요구사항 | 근거 | 상태 |
|---|---|---|---|
| FR-15 | Qwen2.5-1.5B-Instruct(Unsloth 4bit)를 Unsloth+Transformers+TRL+PEFT로 **4bit QLoRA SFT로 고정**한다(LoRA/Full SFT 비교 없음). 하이퍼파라미터는 WMP 초기값을 `configs/training.yaml`로 관리한다. 학습 실행은 CLI. | WMP:198-219, D9, 학습 방식 결정 | 확정 |
| FR-16 | smoke test로 peak VRAM·처리 속도를 실측하고, OOM 시 max_seq_len 1024→512, 필요 시 LoRA rank 16→8로 축소한다. | WMP:221, WMP:353-355 | 확정 |
| FR-17 | 학습 스크립트는 step별 metrics(train/eval loss, learning rate, tokens/sec, peak VRAM, 진행률, ETA)를 로컬 파일(JSON/CSV)과 TensorBoard에 기록하고, 종료 시 학습 시간·체크포인트별 QA 정확도를 기록한다. | WMP:223, D15, 학습 현황 FR | 확정 |
| FR-18 | 파인튜닝 전/후 Qwen 단독 정확도를 측정한다. | WMP:277, WMP:369-371, D3 | 확정 |

### 2.5 추론 서버 / Executive
| ID | 요구사항 | 근거 | 상태 |
|---|---|---|---|
| FR-19 | FastAPI + Transformers/PEFT로 Memory 모델을 1회 로드하고 `POST /api/v1/memory/query` (`{"question"}` → `{"answer","model_version"}`)를 제공한다. | WMP:229-246, D5 | 확정 |
| FR-20 | Executive(OpenAI gpt-4o-mini)는 엔티티 식별 → 하위 질의 생성·Memory 호출 → 추가 질의 판단 → **최대 반복 3회, 전체 timeout 60초** → 답변 종합·불확실성 표시 절차를 따른다. 엔티티 식별은 같은 호출에서 영문 canonical 엔티티 JSON으로 출력 → rapidfuzz로 Canonical 이름 목록(FR-04 예외)에 스냅 → 미매칭 시 원문 그대로 통과하고 trace에 "엔티티 미매칭" 기록. 하위 질의의 고유명사는 영문 canonical, 최종 답변은 자연스러운 한국어. 웹 서비스 모드 = 실험군 F 설정. | WMP:248-260, D1, D3, D15, D22 | 확정 (v2 갱신) |
| FR-21 | Memory 호출 실패·timeout·반복 한도 도달·비용 하드캡 도달 시 "정보 부족/불확실" 상태와 사유를 반환한다. | WMP:254, D2 | 확정 |

### 2.6 사용자 웹 UI (공개, 로그인 없음)
| ID | 요구사항 | 근거 | 상태 |
|---|---|---|---|
| FR-22 | 웹 페이지(Next.js)에서 질문(한국어)을 입력·전송하고 최종 답변을 표시한다. 로그인 없음. | 사용자 요청, D5, D6, D12 | 확정 |
| FR-23 | 답변과 함께 Executive의 하위 질의 및 각 Memory 응답 trace(질의 횟수, 단계별 응답, 엔티티 스냅 결과·"엔티티 미매칭" 기록)를 표시한다. | WMP:256-260, D14, D22 | 확정 (v2 갱신) |
| FR-24 | 응답 모드는 Executive+Memory 하나만 제공한다(모드 선택 UI 없음). | D14 | 확정 |
| FR-25 | 질문·답변·trace·지연시간·Memory 호출 수·API 토큰/비용을 앱 DB에 로그로 저장한다. | WMP:288-289, D10 | 확정 |
| FR-34 | **(신규)** 각 답변에 👍/👎와 선택적 코멘트로 사용자 피드백을 남길 수 있다. 피드백은 해당 채팅 로그에 연결 저장한다. | D9 | 확정 |

### 2.7 관리자 페이지 (로그인 필수, 조회·검수 전용)
| ID | 요구사항 | 근거 | 상태 |
|---|---|---|---|
| FR-26 | **통계**: 데이터셋 통계(QA 유형별/분할별 개수, 엔티티 커버리지) + 사용 통계(질문 수, 평균/P95 지연, 질문당 Memory 호출 수, 토큰·비용 누적, 피드백 👍/👎 비율, 검증 라벨 분포). | D10, WMP:148-154, WMP:288-289 | 확정 |
| FR-27 | **검증**: 모든 채팅 답변을 gpt-4o-mini가 관련 지식 문서 + Canonical SQLite 사실을 근거로 자동 1차 검증하여 라벨(정답/오답/근거없음 등)과 근거를 기록하고, 관리자가 목록·필터 화면에서 최종 라벨을 확정/수정한다. | D8 | 확정 (라벨 세트 정의는 미확인 U-3) |
| FR-28 | **실험 결과 조회**: 실험군(A, Qwen 원본, Qwen 학습본, E, F, H)별 지표(FR-31) 리포트를 표/차트로 조회한다. 실행은 CLI. | D3, D9, WMP:279-292 | 확정 |
| FR-29 | **학습 현황**: FR-17이 기록한 metrics를 주기적으로 읽어 loss 그래프·진행률/ETA·peak VRAM을 표시하고 TensorBoard 링크를 제공한다. 학습 실행·중지는 하지 않는다(CLI). | 학습 현황 FR, D9, D15 | 확정 |
| FR-30 | 관리자 화면은 관리자 계정 로그인(비밀번호 해시 저장 + 세션) 필수. 사용자 채팅 UI는 공개. | D6 | 확정 (계정 생성 방식은 미확인 U-4) |
| FR-35 | **(신규)** 사용자 피드백(FR-34) 목록을 👍/👎·기간으로 필터해 조회하고, 해당 채팅 trace·검증 라벨과 함께 볼 수 있다. | D9 | 확정 |

### 2.8 평가 / 실험
| ID | 요구사항 | 근거 | 상태 |
|---|---|---|---|
| FR-31 | 오프라인 평가 CLI로 격리된 test 셋에 대해 EM, Token/Set F1, Multi-hop Accuracy, Unsupported Claim Rate, Abstention Accuracy, Latency(평균·P95; E/F는 in-process Memory 호출로 측정하고 리포트에 측정 방식 표기, D23), API 호출·토큰·비용, Build Cost, Peak VRAM을 계산하고 CSV/JSON 리포트로 저장한다. 자동 채점이 필요한 지표는 gpt-4o-mini를 사용한다. Update Cost는 제외. | WMP:279-292, D2, D3, D23 | 확정 (v2 갱신) |
| FR-32 | MVP 실험군: **A**(gpt-4o-mini 단독), **Qwen 원본 단독**, **Qwen 학습본 단독**, **E**(Reflection QA + Qwen QLoRA + Executive 단일 질의), **F**(최대 3회 반복 질의 = 웹 서비스 모드), **H**(Oracle: 정답 근거 문서 제공). B, C, D, G 제외. | WMP:266-277, D3 | 확정 |
| FR-33 | 동일 원본 데이터·테스트 질문·Executive 모델·생성 설정으로 비교하고, 반복 질의 예산을 통제·공개한다. 덜 알려진 출전·경기·관계 질문을 테스트에 포함한다. | WMP:294 | 확정 |
| FR-36 | **(신규)** 평가 리포트는 관리자 페이지(FR-28)가 읽을 수 있는 고정 위치·형식으로 저장한다. | D3 | 확정 |

### 2.9 데이터 저장
| ID | 요구사항 | 근거 | 상태 |
|---|---|---|---|
| FR-37 | **(신규)** Canonical 사실 데이터는 SQLite(원본 제공 형식 기반)로 둔다. 앱 데이터(채팅 로그, trace, AI 검증·관리자 검수, 피드백, 관리자 계정, 비용 누적)는 ORM으로 정의하여 SQLite로 시작한다. | DB 결정 | 확정 |

---

## 3. 비기능 요구사항 (NFR)

| ID | 분류 | 요구사항 | 근거 | 상태 |
|---|---|---|---|---|
| NFR-01 | 하드웨어 | RTX 4060 8GB VRAM(실측 8188 MiB), WSL2 Ubuntu에서 학습·추론 모두 동작. | WMP:5, 실측 | 확정 |
| NFR-02 | GPU 자원 | 학습·평가(CLI)와 Memory 서빙을 GPU에 동시에 올리지 않는다. 관리자 페이지는 학습/평가를 실행하지 않는다. | WMP:221, D9 | 확정 |
| NFR-03 | 재현성 | 데이터 버전, 프롬프트 버전, 학습 설정, 라이브러리 버전, seed(42), 평가 결과를 기록한다. | WMP:28, WMP:219, WMP:347 | 확정 |
| NFR-04 | 보안/비밀 | OpenAI 키는 사용자가 `.env`의 `OPENAI_API_KEY`에 직접 기입한다. 에이전트는 `.env`를 읽거나 쓰지 않으며, 구현 시 `.env.example`·`.gitignore`만 생성한다. HF 토큰은 불필요(필요 시 선택). | WMP:343, WMP:347, CLAUDE.md §5, D1 | 확정 |
| NFR-05 | 저장소 | 원본 데이터·모델 체크포인트·`.env`·앱 DB 파일은 Git에 포함하지 않는다. | WMP:347 | 확정 |
| NFR-06 | 라이선스 | 비상업적 개인 연구로 사용 제한. 공개 전 이용 조건 별도 검토 (README CC BY-NC-SA 4.0 vs WorldCups.ai CC BY-SA 4.0 불일치 기록). | WMP:44 | 확정 |
| NFR-07 | 비용 | 외부 API 사용처 ①QA 생성 ②채팅 답변 AI 1차 검증 ③실험 평가·자동 채점 ④웹 Executive. 모든 호출의 토큰·비용을 기록하고, **누적 $20 도달 시 호출 차단**. 예상 총비용 약 $10~15 (gpt-4o-mini $0.15/$0.60 per 1M 토큰, 제3자 가격표 기준 — 공식 가격 **미확인** U-1). | D2 | 확정 |
| NFR-08 | 성능 | Latency 평균·P95(end-to-end) 측정. 목표 수치는 두지 않는다. 단, Executive 전체 timeout 60초. | WMP:288, D15 | 확정 |
| NFR-09 | 배포/사용자 | 로컬 단일 사용자 환경. 클라우드 배포는 범위 밖이나 설정(호스트/포트/DB URL/CORS 등)을 환경설정으로 분리해 막히지 않게 설계. 향후 공개 시 사용자 UI rate limit 필요(메모). | D7 | 확정 |
| NFR-10 | 장애 대응 | 기능 플래그·kill-switch는 두지 않는다. 대신 구성요소별 실패 방식(감지·사용자 표시)과 복구·롤백 계획을 명시한다(architecture.md 9장). Memory API/외부 API 실패 시 오류 대신 실패 사유와 함께 "불확실" 응답을 표시한다. 외부 API 호출에 timeout·재시도 한도를 둔다. AI 1차 검증 실패 시 채팅 응답은 정상 반환하고 검증 상태만 "미검증"으로 남긴다. | WMP:253-254, CLAUDE.md:77(§5 개정 "Plan for failure"), architecture.md 9장 | 확정 (v2 갱신) |
| NFR-11 | 데이터 무결성 | test 셋 격리를 코드로 강제(학습 데이터와 test 질문 그룹 교집합 0 검사). | WMP:185-186 | 확정 |
| NFR-12 | 테스트 | pytest로 ETL·QA 검증·분할·API 계약·비용 하드캡·관리자 인증을 테스트한다. | WMP:307, D2, D6 | 확정 |
| NFR-13 | 정직성 | Loss만으로 지식 습득을 판단하지 않고, 실측되지 않은 수치를 결과로 보고하지 않는다. | WMP:221, WMP:223, WMP:294 | 확정 |
| NFR-14 | 언어 | 질문·본문·최종 답변 한국어. 고유명사(선수·팀·국가·감독)는 학습 QA·Memory 하위 질의에서 영문 canonical 표기. | D12, D22 | 확정 (v2 갱신) |
| NFR-15 | 이식성(DB) | **(신규)** 앱 DB는 ORM 추상화로 작성해 SQLite → MariaDB 등으로 DB URL 교체 + 마이그레이션으로 이전 가능해야 한다. SQLite 전용 문법에 의존하지 않는다. | DB 결정 | 확정 |
| NFR-16 | 개발 환경 | **(신규)** `git init` + **Python 3.12.x(deadsnakes PPA, apt 설치 — 사용자가 sudo 실행)** venv + pip(`requirements.txt`). 기존 `/usr/local` 3.11.9는 건드리지 않음. Docker 미사용. 프론트엔드는 Node.js 필요(WSL 내 설치 여부 **미확인** U-5). | D13, D5, stack_candidates.md:15 | 확정 (v2 갱신) |
| NFR-17 | 실험 로깅 | **(신규)** 로컬 JSON/CSV + TensorBoard. 외부 실험 관리 서비스(W&B) 미사용. | D15 | 확정 |
| NFR-18 | 보안(관리자) | **(신규)** 관리자 비밀번호는 평문 저장 금지(해시), 세션 기반 인증, 관리자 API는 인증 없이는 접근 불가. | D6 | 확정 |

---

## 4. 범위 밖 (Out of Scope)

| 항목 | 근거 |
|---|---|
| 실시간 경기 결과, 2026년 대회, 여자 월드컵, 승부 예측, 전술 영상 분석 | WMP:32 |
| 1930~1998 대회 | WMP:8, WMP:376 |
| WorldCups.ai / Wikidata / StatsBomb 데이터 통합 (Fjelstul만 사용) | WMP:44, WMP:39-42 |
| LLM Wiki + Graph RAG 구현·비교, 하이브리드 모드, 기존 프로젝트 연동 | D4 |
| 실험군 B(Vector RAG), C, D(일반 QA 학습), G | D3 |
| LoRA(비양자화)·Full SFT 비교, 논문 성능 완전 재현 | WMP:225, 학습 방식 결정 |
| 학습 QA의 AI 검증·관리자 검수 (SQL 자동 검증만) | D8 |
| 관리자 페이지에서 학습/평가 실행·중지 | D9 |
| 웹 UI 응답 모드 선택(Memory 단독 / Executive 단독) | D14 |
| 한국어 고유명사 매핑 | D12, D22 |
| Spring Boot 백엔드, vLLM / GGUF 서빙, Docker | WMP:308, WMP:231, D13 |
| 신규 대회 추가 학습·모델 병합(Update Cost), SQL Tool Calling 모드 | WMP:377, WMP:291, WMP:379 |
| 클라우드 배포, 사용자 계정/로그인, rate limit 구현(설계상 고려만) | D6, D7 |
| MariaDB 등 실제 DB 이전 (이전 가능성만 보장) | DB 결정 |
| 데이터셋·모델 공개 및 상업화 | WMP:44 |

---

## 5. 확정 결정

| # | 항목 | 결정 |
|---|---|---|
| D1 | Generator / Executive LLM | 둘 다 OpenAI gpt-4o-mini. 키는 사용자가 `.env`의 `OPENAI_API_KEY`에 직접 기입. HF 토큰 불필요(선택). |
| D2 | 외부 API 비용 | 사용처 ①QA 생성 ②채팅 답변 AI 1차 검증 ③실험 평가·자동 채점 ④웹 Executive. 누적 하드캡 $20 도달 시 차단. 예상 ~$10~15. 토큰·비용 기록 필수. |
| D3 | 실험군 | A, Qwen 원본 단독, Qwen 학습본 단독, E, F(=웹 서비스 모드), H. B·C·D·G 제외. 결과는 관리자 페이지에서 조회. |
| D4 | Graph RAG / LLM Wiki | 비교·하이브리드 전부 범위 밖. 신규 구현 없음. |
| D5 | 웹 스택 | FastAPI(백엔드 API + Memory 추론) + Next.js(프론트). 최종 스택은 G2에서 확정. |
| D6 | 인증 | 사용자 채팅 UI 공개. 관리자 화면은 계정 로그인(비밀번호 해시 + 세션) 필수. |
| D7 | 사용 환경 | 로컬 단일 사용자. 클라우드 배포는 범위 밖이나 막히지 않게 설계(향후 rate limit 메모). |
| D8 | 검증 | 채팅 답변 대상. gpt-4o-mini 자동 1차 검증(지식 문서 + Canonical SQLite 근거) → 관리자 최종 확정/수정. 학습 QA는 SQL 기반 검증만. |
| D9 | 평가 | 사용자 UI 답변별 👍/👎 + 코멘트. 관리자 페이지는 조회·검수 전용, 학습/평가 실행은 CLI. |
| D10 | 통계 | 데이터셋 통계 + 사용 통계(질문 수, 평균/P95 지연, Memory 호출 수, 토큰·비용, 피드백 비율, 검증 라벨 분포). |
| D11 | 데이터 규모 | smoke(train 200~500) E2E → 중간 승인 게이트 → 5,000/500/500 확대. |
| D12 | 언어 | 질문·답변 한국어. 고유명사 표기는 D22로 확장(v2). |
| D13 | 환경 | git init + Python 3.12.x(deadsnakes apt) venv + pip(requirements.txt). Docker 미사용. (v2: 3.11.9에서 변경 — 기존 인터프리터 `_sqlite3` 등 누락) |
| D14 | 채팅 화면 | Executive+Memory 모드, 최종 답변 + 하위 질의/Memory 응답 trace 표시. |
| D15 | 기본값 | Executive 최대 반복 3회, 전체 timeout 60초. 실험 로깅: 로컬 JSON/CSV + TensorBoard. |
| D16 | 학습 방식 | 4bit QLoRA + Unsloth 고정. |
| D17 | 학습 현황 화면 | 학습 스크립트가 step별 metrics 기록 → 관리자 페이지가 주기적으로 읽어 loss 그래프·진행률/ETA 표시 + TensorBoard 링크. 실행은 CLI. |
| D19 | AI 검증 라벨 | 정답 / 오답 / 근거없음 / 부분정답. "불확실" 응답(FR-21)은 응답 상태로 별도 구분. |
| D20 | 관리자 계정 생성 | CLI 명령으로 생성(웹 가입·최초 접속 설정 없음). |
| D21 | README (G1 이후 추가 요청) | G3 직후 작성. 상단 배너 이미지 1장, 스펙·개발환경, 아키텍처 그림(`diagrams` 로고 아이콘 + shields.io 배지 + Mermaid). **출처 필수**: MeMo 논문 https://arxiv.org/pdf/2605.15156v2 , MeMo 공식 코드 https://github.com/arunv3rma/MeMo |
| D25 | uncertain 답변 검증 (Phase 4 이후 결정) | 고정 안내 문구로 끝난 uncertain 답변은 AI 검증하지 않고 관리자 화면에 "불확실(사유)"로만 표시. 단 `iteration_limit`로 부분 답변한 경우는 검증. FR-27 "모든 답변"의 예외. |
| D26 | Phase 4 기본값 승인 | smoke 300/50/60, 테스트 유형 비중 단일 .35/obscure .25/multi_hop .30/out_of_scope .10, 범위 밖 정답 "알 수 없음", train_on_responses_only=true, Memory max_new_tokens 128(설정 가능), OpenAI 키 없음 → uncertain(openai_error). |
| D27 | 커밋 작성자 | 저장소 로컬 git config `user.name=최재영`, `user.email=choi.debugs.y@gmail.com`. 커밋 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 없음(CLAUDE.md §6). |
| D18 | DB | Canonical 사실 데이터 = SQLite. 앱 데이터 = ORM + SQLite 시작, 추후 MariaDB 등 이전 가능. |
| D22 | 고유명사 표기 (v2) | 선수·팀·국가·감독은 학습 QA·Memory 하위 질의에서 영문 canonical 표기, 본문·최종 답변은 한국어. Executive가 같은 호출에서 영문 canonical 엔티티 JSON 출력 → rapidfuzz로 Canonical 이름 목록에 스냅 → 미매칭 시 원문 통과 + trace "엔티티 미매칭". 이름 목록 사용은 E/F만, A 미사용, 리포트 표기(FR-04 개정). |
| D23 | 평가 latency 측정 (v2) | 평가 E/F는 in-process Memory 호출로 latency 측정, 리포트에 측정 방식 명시(웹 HTTP 경로보다 약간 낮게 나올 수 있음). |
| D24 | 실패 처리 원칙 (v2) | CLAUDE.md §5 개정에 따라 kill-switch 없음. 실패 방식·롤백 계획을 명시(architecture.md 9장). |

### 남은 미확인 항목
| # | 항목 | 처리 시점 |
|---|---|---|
| U-1 | gpt-4o-mini 공식 가격($0.15/$0.60 per 1M은 제3자 가격표 기준) | 사용자 수용(하드캡 $20로 통제). 구현 시 비용 단가는 설정값으로 둠 |
| U-2 | WSL 내 PyTorch/CUDA 동작 여부 | 환경 구성 단계에서 실측 |
| U-3 | ~~AI 1차 검증 라벨 세트~~ → **확정(D19)**: 정답 / 오답 / 근거없음 / 부분정답 4종 | 해소 |
| U-4 | ~~관리자 계정 생성 방식~~ → **확정(D20)**: CLI 명령으로 생성 | 해소 |
| U-5 | WSL 내 Node.js 미설치 (`node` 없음, `npm` 11.20.0만 응답) → 사용자 지시로 **설치**(버전은 G2 스택에 맞춤) | 환경 구성 작업에서 설치 |
| U-6 | 최종 웹 스택(Next.js 포함) | G2 |
