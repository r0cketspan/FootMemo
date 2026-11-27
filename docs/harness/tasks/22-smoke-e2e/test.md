# 22-smoke-e2e 테스트 설계

## ① 자동 검증 (program_list: 신규 단위테스트 없음, 전체 재통과)
| # | 명령 | 기대 |
|---|---|---|
| 1 | `pytest -q` (기본 마커: gpu·network 제외) | 전부 PASS |
| 2 | (선택, GPU) `pytest -q -m gpu` | 12·13·21 gpu 테스트 PASS — Memory 서버 중지 상태에서 |
| 3 | `cd web && npm ci && npm run typecheck && npm run lint && npm run build` | 성공 |
| 4 | `bash -n scripts/smoke_pipeline.sh` | 문법 오류 없음 |
| 5 | `shellcheck scripts/smoke_pipeline.sh` (설치돼 있으면; 없으면 "미실행"으로 보고 — 설치는 sudo 필요하므로 하지 않음) | 경고 0 또는 목록 보고 |
| 6 | 스크립트 로직 드라이런(scratch, 커밋 안 함): scratch 디렉터리에 가짜 `footmemo` 셸 스크립트(인자 기록 후 해당 산출물 파일을 만들고 exit 0)를 PATH 앞에 두고 `--yes`로 실행 | `steps.tsv` 8줄, 단계 순서 정확, eval 인자에 `--train-run-id train-smoke-…` 포함 |
| 7 | 6에서 가짜 `split`이 산출물을 만들지 않게 변경 | "산출물 없음" + exit 1, 이후 단계 미실행 |
| 8 | 6에서 `--from eval` + `SMOKE_ID`/`TRAIN_RUN_ID` env | eval만 실행 |
| 9 | `--yes` 없이 실행, 프롬프트에 "no" | gen-qa 전에 exit 1, gen-qa 미호출 |
| 10 | `flock run/gpu.lock sleep 30 &` 상태에서 실행 | 사전 점검에서 exit 1 ("Memory 서버를 먼저 중지") |

주의: 6~10은 실제 `data/`·`reports/`·`run/`을 건드리지 않도록 **scratch 경로의 별도 git worktree**(`git worktree add <scratch>/wt HEAD`)에서 그 worktree의 스크립트로 실행한다(`data/` 등은 Git 제외라 worktree에 없음 → 가짜 산출물이 실제 데이터와 섞이지 않음). worktree에는 `.venv`가 없으므로 드라이런에서는 venv 활성화 단계를 `SMOKE_SKIP_VENV=1`로 건너뛸 수 있게 한다(스크립트의 유일한 테스트용 env, 기본 미설정). 끝나면 `git worktree remove <scratch>/wt`(사용자 승인 후).

## ② HITL

### A. 사전 (사용자)
| 단계 | 행동 | 기대 |
|---|---|---|
| 1 | `.env`에 키 기입 여부를 사용자가 확인(에이전트는 열지 않음) | 확인 응답 |
| 2 | 승인 후 `scripts/backup_app_db.sh && alembic upgrade head` | 백업 파일 생성, 마이그레이션 성공 |
| 3 | `footmemo admin create <username>` | 생성 완료 |
| 4 | Memory 서버 중지, `flock -n run/gpu.lock true && echo free` | free |
| 5 | 에이전트의 비용 사전 추정(spec 4절 #5) 확인 → 실행 승인 | 승인 |

### B. 파이프라인 실행
| 단계 | 확인 포인트 | 기대 |
|---|---|---|
| 1 | `scripts/smoke_pipeline.sh` 진행 중 다른 터미널 `nvidia-smi -l 5` | train·eval 중 단일 Python 프로세스만 GPU 사용 |
| 2 | 학습 중 API·웹 기동 상태에서 `/admin/training` | 진행률·loss·ETA가 5초 주기로 갱신(FR-29), 채팅은 uncertain(memory_unavailable) |
| 3 | 완료 | `reports/smoke/<id>/summary.txt`, `steps.tsv` 8단계 exit 0 |
| 4 | `reports/smoke/<id>/split.log` | test 교집합 0 로그 |

### C. 웹·관리자 E2E (학습 어댑터로 Memory 재기동 후)
| # | 행동 | 기대 |
|---|---|---|
| 1 | `curl http://127.0.0.1:8001/api/v1/memory/health` | model_version이 학습 어댑터 표시 |
| 2 | `curl http://127.0.0.1:8000/api/v1/health` | memory_reachable true |
| 3 | 웹에서 질문 3~5개(단일·다단계·범위 밖 1개씩 + 존재하지 않는 선수 1개) | 답변·trace·미매칭 배지, uncertain 시 사유 |
| 4 | 각 답변 👍/👎 | feedback 저장 |
| 5 | `/admin` 통계 | 질문 수·비용(executive·verify 증가)·라벨 분포 |
| 6 | `/admin/chats` → 상세 → 관리자 라벨 수정 | AI 라벨 보존, 최종 라벨 반영 |
| 7 | `/admin/feedback` | 4의 피드백 |
| 8 | `/admin/experiments` | smoke eval run, 6그룹 표, smoke 문구 |
| 9 | `/admin/training` | 완료된 smoke run, 전체 loss 곡선, TensorBoard 링크 동작 |
| 10 | Memory 서버 중지 후 질문 1개 → 재기동 | uncertain(memory_unavailable) → 재기동 후 정상 |

### D. 게이트
| 단계 | 기대 |
|---|---|
| 1 | 에이전트가 spec 5절 9개 구역 보고 제출(실측값·출처 경로·미측정 표기) |
| 2 | 사용자 응답: 승인 / 조정 / 중단. 승인 전 23 미착수 |
