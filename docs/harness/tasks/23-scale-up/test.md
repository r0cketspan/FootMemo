# 23-scale-up 테스트 설계

## ① 자동 검증 (설정 변경만 — 신규 단위테스트 없음)
| # | 명령 | 기대 |
|---|---|---|
| 1 | `pytest -q` | 전체 PASS (설정 변경이 테스트 fixture 경로에 영향 없음 — 테스트는 `configs/`의 smoke 값에 의존하지 않아야 함. 의존하면 실패 목록 보고) |
| 2 | 02 설정 로더로 `configs/qa_generation.yaml` 로드 후 규모 값 출력 | scale=full, train 5000 / val 500 / test 500 |
| 3 | (training.yaml 변경 시) 12 설정 로더로 로드 | 변경 키만 다름(`git diff configs/` 로 확인) |
| 4 | `git diff --stat` | `configs/` 외 변경 없음 |

비용 추정 계산은 손계산 대신 scratch Python 한 줄 스크립트로 수행하고 입력값(22 보고 출처 파일 경로)과 출력값을 보고에 함께 붙인다(재현 가능하게).

## ② HITL
| 단계 | 행동 | 확인 포인트 | 기대 결과 |
|---|---|---|---|
| 1 | G-smoke 승인 확인 | 승인 문구 | 있음. 없으면 중단 |
| 2 | 에이전트가 3.1 보존 실행(`cp -a`) | `ls data/archive/<SMOKE_ID>/` | splits·reflection_qa·dataset_stats 존재 |
| 3 | **체크포인트 1**: 추정표(항목별 식·입력값·결과, 잔액, 학습·평가 예상 시간) 검토 | 추정 ≤ 잔액 여부 | 사용자 "승인" 또는 대안 선택 |
| 4 | Memory 서버 중지 | `flock -n run/gpu.lock true` | 성공 |
| 5 | define-tests·gen-qa·split 실행 | `split.log` | 교집합 0, train/val/test 실측 수 |
| 6 | **체크포인트 2**: `footmemo cost report` | qa_gen 증분 vs 추정, 잔액 vs eval 추정 | 기준 내면 계속, 아니면 재승인 |
| 7 | train 실행 중 `/admin/training` | 진행률·ETA·VRAM | 5초 갱신, peak VRAM < 8188MB |
| 8 | eval 완료 | `/admin/experiments` | full run 6그룹, smoke run도 목록에 남아 있음 |
| 9 | 새 어댑터로 Memory 재기동(승인) → 웹 질문 2~3개 | health model_version | 새 어댑터, 답변·trace 정상 |
| 10 | `footmemo cost report` 최종 | 총액 | $20(또는 사용자가 상향한 캡) 이하, 추정 대비 실측 보고 |
