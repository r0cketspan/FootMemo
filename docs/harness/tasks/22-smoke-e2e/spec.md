# 22-smoke-e2e 스펙 — smoke E2E 실행 [G-smoke 게이트]

- 트랙: I / 브랜치: `task/22-smoke-e2e` / 의존: 01~21 전부 머지
- 관련 ID: FR-14, D11, FR-16, NFR-13, U-10, NFR-02, NFR-07
- GPU / API / 수동: **GPU / API(실비용) / 수동: `.env` 키 기입, 실제 app.db 마이그레이션 승인, 관리자 계정 생성, 실행 승인, G-smoke 게이트 승인**
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
smoke 규모(train 200~500)로 `ETL → QA → 학습 → 평가 → 웹 → 관리자`를 실데이터·실모델·실 OpenAI로 1회 끝까지 돌리고, **실측값만으로** G-smoke 보고를 만들어 사용자 승인을 받는다. **승인 전 23 진행 금지.**

신규 코드는 `scripts/smoke_pipeline.sh` 하나. `configs/qa_generation.yaml`은 smoke 값 확인만(변경이 필요하면 보고 후 승인).

## 2. 의존 인터페이스 (상위 spec 대조 완료)
| 출처 | 가정 |
|---|---|
| CLI(05~12, 21) | `footmemo fetch-data`, `build-canonical`, `build-docs`, `define-tests`, `gen-qa`, `split`, `train [--run-id ID]`, `eval --groups … --train-run-id ID --run-id ID`, `cost report`, `verify --pending`, `admin create`. 각 명령 실패 시 exit ≠ 0 |
| 산출물 경로 | `data/raw/SOURCE.json`, `data/processed/canonical.sqlite`, `data/processed/entity_names.json`, `data/documents/**/*.md`, `data/splits/test_smoke.jsonl`·`test_groups_smoke.json`(08), gen-qa 출력 `data/reflection_qa/sql_qa.jsonl`·`generator_qa.jsonl`(09·10), split 출력 `data/splits/train.jsonl`·`val.jsonl`(11), `reports/dataset_stats.json`, `models/memory/<run_id>/adapter/`, `experiments/<run_id>/{metrics.jsonl,summary.json,run_meta.json}`, `reports/eval/<eval_run_id>/summary.json` |
| 08 설정 | `configs/qa_generation.yaml`의 `scale: smoke` + smoke 규모 값(train 200~500 범위) |
| 12 `train --run-id` | 12 spec 4.3: `--run-id ID`(`[a-z0-9-]`) 지정 가능, 표준출력 마지막 줄 항상 `run_id=<id>`. 종료 코드 3 = GPU 사용 중(Memory 서버 미중지), 5 = CUDA OOM(`suggestion` 출력) |
| 04 `cost report` | 사용처별 committed 합계·reserved·총합·캡·잔액 출력 |
| 13 | `scripts/run_memory.sh`, env `MEMORY_ADAPTER_PATH` |

## 3. `scripts/smoke_pipeline.sh`
```text
사용법: scripts/smoke_pipeline.sh [--from STEP] [--to STEP] [--yes]
STEP: fetch-data | build-canonical | build-docs | define-tests | gen-qa | split | train | eval
```
동작
1. `set -euo pipefail`. 스크립트 위치 기준 저장소 루트(`$(dirname "$0")/..`)로 이동, `.venv/bin/activate` 존재 확인 후 활성화(`SMOKE_SKIP_VENV=1`이면 건너뜀 — 드라이런 테스트 전용, 기본 미설정). `.env`는 **읽지 않는다**(키 로딩은 Python 측 python-dotenv, P-1).
2. `SMOKE_ID=smoke-$(date -u +%Y%m%d-%H%M%S)`, 로그 디렉터리 `reports/smoke/$SMOKE_ID/` 생성. `TRAIN_RUN_ID=train-$SMOKE_ID`, `EVAL_RUN_ID=eval-$SMOKE_ID`. `--from`으로 재개할 때는 `SMOKE_ID`, `TRAIN_RUN_ID`를 env로 받아 재사용(`SMOKE_ID=... scripts/smoke_pipeline.sh --from eval`).
3. 사전 점검(실패 시 exit 1, 아무 것도 실행하지 않음):
   - `grep -E '^scale:\s*smoke' configs/qa_generation.yaml` (smoke 규모 확인)
   - `python -c "import footmemo"` 성공
   - GPU 락 비어 있음: `train`/`eval` 단계가 포함되면 `flock -n run/gpu.lock true`로 확인(실패 → "Memory 서버를 먼저 중지하세요")
   - `footmemo cost report` 출력 저장(`cost_before.txt`)
4. API 비용 단계(`gen-qa`, `eval`) 직전: `--yes`가 없으면 현재 누적 비용·캡 잔액을 보여주고 `계속하려면 yes 입력:` 프롬프트. yes 외 입력 → exit 1.
5. 단계 실행: 각 단계를 `run_step <name> <cmd…>`로 실행 — 시작/종료 UTC 시각·소요 초·exit code를 `steps.tsv`에 append, 표준출력·오류를 `<name>.log`로 `tee`.
6. 단계별 산출물 확인 함수 `check_<name>`: 2절 경로 존재 + 비어 있지 않음(jsonl 줄 수 > 0, md 파일 수 > 0). 실패 → "산출물 없음: <경로>" exit 1.
7. 종료 시 `footmemo cost report` → `cost_after.txt`, 그리고 `summary.txt`(SMOKE_ID, TRAIN_RUN_ID, EVAL_RUN_ID, 단계별 소요, git 커밋 해시 `git rev-parse HEAD`, 작업트리 변경 여부 `git status --porcelain | wc -l`).
8. 스크립트는 Memory 서버를 **시작·중지하지 않는다**(서비스 재시작은 승인 대상, 사용자가 수행). 끝에 "Memory 서버 재기동: MEMORY_ADAPTER_PATH=models/memory/$TRAIN_RUN_ID/adapter scripts/run_memory.sh" 안내 출력.

eval 단계 명령: `footmemo eval --groups A,QWEN_BASE,QWEN_FT,E,F,H --train-run-id "$TRAIN_RUN_ID" --run-id "$EVAL_RUN_ID"`.

## 4. 실행 절차 (운영)
| # | 단계 | 수행 주체 | 비고 |
|---|---|---|---|
| 0 | 전체 `pytest -q` 재통과, `web/`에서 typecheck·lint·build | 에이전트 | 실패 시 중단·보고 |
| 1 | `.env`에 `OPENAI_API_KEY` 기입 확인(에이전트는 파일을 열지 않음 — 사용자에게 확인 요청) | 사용자 | |
| 2 | `scripts/backup_app_db.sh` → `alembic upgrade head`(실제 app.db) | 사용자 승인 후 | 매번 승인 |
| 3 | `footmemo admin create <username>` | 사용자(비밀번호 입력) | |
| 4 | Memory 서버 중지 확인 | 사용자 | 서비스 중지는 승인 대상 |
| 5 | **비용 사전 추정 제시 → 실행 승인** | 에이전트 → 사용자 | gen-qa 문항 수 × (호출당 평균 토큰 추정) × 단가, eval = 문항 수 × 그룹별 호출 수 추정 × 단가. "추정"임을 명시 |
| 6 | `scripts/smoke_pipeline.sh` | 승인 후 에이전트 또는 사용자 | 중단 시 `--from` 재개 |
| 7 | Memory 서버 학습 어댑터로 재기동, `scripts/run_api.sh`, `scripts/run_web.sh`, `scripts/run_tensorboard.sh` | 사용자(재시작 승인) | |
| 8 | 웹·관리자 E2E 체크(test.md ②-C) | 사용자 + 에이전트 기록 | 채팅 질문 3~5개(executive·verify 비용 소액) |
| 9 | `footmemo verify --pending` (남은 pending 처리) | 승인 후 | |
| 10 | G-smoke 보고 작성·제출 → **사용자 승인 대기** | 에이전트 | 5절 |

## 5. G-smoke 보고 항목 (게이트에서 사용자에게 제시)
원칙(NFR-13): 모든 수치는 파일에서 읽은 **실측값** + 출처 경로. 측정하지 않은 값은 "미측정". smoke 규모의 정확도는 통계적 의미가 약하다는 문구를 표 위에 붙인다. 추정치는 "추정"으로 표시하고 계산식을 함께 적는다.

| 구역 | 항목 | 출처 |
|---|---|---|
| 1. 실행 정보 | SMOKE_ID, git 커밋, TRAIN/EVAL run_id, 단계별 소요 시간·exit code, 재시도·재개 내역 | `reports/smoke/<id>/summary.txt`, `steps.tsv` |
| 2. 데이터 | Fjelstul 커밋 해시·취득일, 6개 대회 경기·득점 수, `entity_names.json` 건수·중복 이름 수(U-11), 지식 문서 유형별 수, 테스트 문항 수(유형별·lesser_known 수), SQL QA 수·verified 비율, Generator QA 생성 수·폐기 수(사유별: 영문 고유명사 누락·검증 실패), 중복 제거 수, train/val 수, **test 교집합 0 로그** | `data/raw/SOURCE.json`, 각 단계 `.log`, `reports/dataset_stats.json` |
| 3. 비용 | 사용처별(qa_gen·eval·executive·verify) 실비용·토큰·호출 수, 이번 smoke 증분(`cost_after - cost_before`), 누적 총액, **$20 캡 잔액**, 사전 추정 대비 실측 차이 | `cost_before/after.txt`, `footmemo cost report` |
| 4. 학습 | **peak VRAM(MB, 8188 대비 %)**, 학습 시간, 총 step, 평균 tokens/sec, 최종 train/eval loss, 체크포인트별 val EM, OOM 발생 여부와 적용 설정(max_seq_len·rank — FR-16), 어댑터 크기 | `experiments/<train_run_id>/summary.json`, `metrics.jsonl`, `configs/training.yaml` |
| 5. 평가 | 6개 그룹 × FR-31 지표 표(EM, Token/Set F1, Multi-hop, Unsupported Claim, Abstention, Latency 평균·P95, 호출·토큰·비용), 측정 모드·엔티티 정규화·반복 예산, 추론 peak VRAM, 채점 실패 수, 문항 수 | `reports/eval/<eval_run_id>/summary.json` |
| 6. 서빙·웹 E2E | Memory 서버 기동 시간·서빙 VRAM(`nvidia-smi` 1회), 웹 채팅 질문별 latency·memory_calls·status, uncertain 발생 사유, AI 검증 완료/실패 수, 관리자 6개 화면 체크 결과, 학습 중 관리자 화면 동작 여부(FR-29) | `chat_logs`, 관리자 화면, test.md ②-C 체크리스트 |
| 7. U-10 관찰 | QWEN_FT 답변 샘플 5~10개(질문·정답·예측 원문) — 영문 고유명사 유지·한국어 문장 품질. 판단은 사용자에게 맡기고 에이전트는 관찰 사실만 | `per_question.csv` |
| 8. 문제·위험 | 실패·재시도·경고, 미확인 항목(U-2, U-7, U-11 결과) 갱신 | 로그 |
| 9. 23 진행안 | 확대 규모(5,000/500/500), **확대 비용 추정**(23 spec 3절 공식, smoke 실측 단가 기반), 학습 시간 추정(smoke 초/step × 예상 step), VRAM 여유에 따른 설정 변경 제안(필요 시), 선택지: 승인 / 규모·설정 조정 후 승인 / 중단 | 계산식 명시 |

게이트 결과는 `docs/harness/program_list.md`가 아닌 사용자 응답으로 받는다. 승인 문구("승인"/"proceed" 등)가 없으면 23을 시작하지 않는다.

## 6. 엣지케이스
- gen-qa가 하드캡에 걸림 → 스크립트 중단. 보고 후 사용자 결정(캡 상향 또는 smoke 규모 축소).
- train OOM → 12 절차(len 1024→512, 필요 시 r16→8)는 **설정 변경 = 승인 대상**: 보고 후 승인받아 `--from train` 재개(새 TRAIN_RUN_ID).
- eval 중 실패 → `.tmp` 남음 → 사용자 확인 후 정리, `--from eval` 재개(새 EVAL_RUN_ID).
- 이미 `data/raw`가 있으면 fetch-data는 해시 비교 후 건너뜀(05 동작).
- 웹 E2E 중 Memory 서버가 다운 → 채팅 uncertain(memory_unavailable) — 이 자체도 보고 항목.

## 7. 실패 모드와 복구
| 실패 | 감지 | 동작 | 복구 |
|---|---|---|---|
| 단계 실패 | exit ≠ 0 / 산출물 없음 | 스크립트 즉시 종료, 로그 보존 | 원인 수정 후 `--from <step>` |
| 비용 초과 | CostCapExceeded | 해당 CLI 종료 | 사용자 결정 |
| app.db 마이그레이션 실패 | alembic 오류 | API 기동 전 발견 | `data/app/backups/app.<ts>.db` 복원(사용자 승인) |
| 학습 어댑터 품질 불량 | 평가 지표·U-10 관찰 | 게이트 보고 | 23 보류, 설정·데이터 조정안 제시 |
| 롤백 | — | — | 스크립트 1개 → revert. 산출물은 run_id별 보존, 이전 어댑터로 `MEMORY_ADAPTER_PATH` 복귀 |

## 8. 완료 기준 (DoD)
- [ ] `pytest -q` 전체 + 웹 정적 검증 통과.
- [ ] `scripts/smoke_pipeline.sh` 8단계 exit 0, `steps.tsv`·로그 보존.
- [ ] 학습 어댑터로 Memory 재기동 후 웹 채팅·관리자 6화면 체크리스트 완료.
- [ ] 5절 보고서 9개 구역 모두 실측값/“미측정”으로 채워 제출.
- [ ] **사용자 G-smoke 승인 수신**(승인 전 23 금지).
