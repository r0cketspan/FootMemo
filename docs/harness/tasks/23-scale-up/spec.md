# 23-scale-up 스펙 — 데이터 5,000/500/500 확대·재학습·재평가

- 트랙: I / 브랜치: `task/23-scale-up` / 의존: 22 완료 + **G-smoke 사용자 승인**
- 관련 ID: FR-14, D11, NFR-07, D2, FR-31, FR-16, NFR-13
- GPU / API / 수동: **GPU / API(가장 큰 비용 구간) / 수동: 비용 추정 확인·승인(2회 체크포인트), 서비스 중지·재기동**
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
smoke 실측을 근거로 비용·시간을 **사전 추정해 사용자 승인을 받은 뒤** 규모를 train 5,000 / val 500 / test 500으로 키워 테스트 정의 → QA 생성 → 분할 → 학습 → 6개 그룹 평가를 새 run_id로 수행한다. 이전(smoke) run은 보존한다.

코드 변경 없음. 수정 파일은 `configs/qa_generation.yaml`(규모), 필요 시 `configs/training.yaml`(smoke 실측 기반, 승인 필요)뿐.

## 2. 의존 인터페이스 (상위 spec 대조 완료)
| 출처 | 인터페이스 |
|---|---|
| 08 `configs/qa_generation.yaml` | `scale: smoke\|full` + `sizes.full: {train: 5000, val: 500, test: 500}`(08 3장). 09 `sql_qa.total.full`(2000), 10 `generator.relational.full`도 같은 scale 키로 선택됨 |
| 08·11 출력 | 08 `define-tests --scale full`은 `test_full.jsonl`·`test_groups_full.json`을 새로 씀(smoke 파일 유지, 같은 seed면 smoke 그룹 ⊆ full 그룹 — 08 7.1). 11 `split`은 `train.jsonl`·`val.jsonl`·`reports/dataset_stats.json`을 덮어씀 → 3.1에서 smoke 산출물을 먼저 복사 보존 |
| 10 `gen-qa` | job_id가 의미 기반(`para:<group_id>` 등, 10 4장) → full 계획에 포함된 smoke 완료 작업은 재호출 없음. smoke에서 생성된 QA 중 full test 그룹에 걸리는 것은 `is_blocked`로 제외됨(재사용량은 `--dry-run`의 미완료 작업 수로 확인) |
| 04 | `footmemo cost report`: 사용처별 committed·reserved·총합·캡·잔액 |
| 22 보고 | smoke 실측: 사용처별 비용·호출 수, train/val/test 수, 학습 초/step·tokens/sec·peak VRAM, 평가 그룹별 latency |

## 3. 절차

### 3.0 전제 확인
- 사용자의 G-smoke 승인 문구 확인. 없으면 시작하지 않는다.
- Memory 서버 중지(사용자). `flock -n run/gpu.lock true` 성공.

### 3.1 smoke 산출물 보존 (비파괴)
`ARCHIVE=data/archive/<SMOKE_ID>/` 에 `cp -a`: `data/splits/`, `data/reflection_qa/`, `reports/dataset_stats.json`. 원본은 지우지 않는다(이후 CLI가 덮어씀). `models/`, `experiments/`, `reports/eval/`는 run_id별이라 그대로 둔다.

### 3.2 비용·시간 사전 추정 (체크포인트 1 — 사용자 승인 필요)
smoke 실측값(22 보고서 출처)만 사용, 결과는 모두 "추정"으로 표기하고 식을 함께 제시한다.

| 항목 | 식 |
|---|---|
| QA 생성 | `qa_gen_est = (qa_gen_cost_smoke / n_trainval_smoke) × max(0, N_trainval_full − n_reused)`, `N_trainval_full = 5500`, `n_reused` = smoke에서 생성돼 재사용될 QA 수(불확실하면 0 — 보수적) |
| 평가 | `eval_est = (eval_cost_smoke / n_test_smoke) × 500` (그룹 답변 + 채점 포함, smoke와 같은 그룹 구성 전제) |
| 웹 확인(Executive·검증) | `web_est = n_chats_planned × (executive_cost_smoke + verify_cost_smoke) / n_chats_smoke` (기본 n_chats_planned = 5) |
| 합계 | `total_est = (qa_gen_est + eval_est + web_est) × 1.3` (여유 30%) |
| 잔액 | `remaining = cap − (committed + reserved)` (`footmemo cost report`) |
| 학습 시간 | `steps_full = ceil(N_train_full / (batch × grad_accum)) × epochs`, `train_time_est = (train_time_smoke / steps_smoke) × steps_full` (시퀀스 길이 분포가 smoke와 같다고 가정) |
| 평가 시간 | `Σ_group latency_mean_smoke × 500` + 채점 시간(smoke 비율 적용) |

판정·제시:
- `total_est ≤ remaining` → 표 제시 후 **승인 요청**("승인" 전 API 호출 금지).
- `total_est > remaining` → 진행하지 않고 선택지 제시: (a) 하드캡 상향(D2 변경, 사용자 결정 — `configs/pricing.yaml` 수정은 사용자 승인 후), (b) 규모 축소(예: train 3,000), (c) 평가 그룹 축소. 사용자가 고른 안으로 재추정 후 다시 승인.
- 학습 예상 시간이 길면(예: 4시간 이상) WSL 절전·Windows 업데이트 재부팅 위험을 함께 고지.

### 3.3 설정 변경
- `configs/qa_generation.yaml`: `scale: full`. 다른 키(`qa_type_weights`·`seed`·`sizes`) 변경 없음.
- `configs/training.yaml`: 기본 변경 없음. smoke에서 OOM이 있었거나 peak VRAM이 8188MB의 90%를 넘었으면 FR-16 순서(max_seq_len 1024→512, 그래도 부족하면 rank 16→8) 변경안을 근거와 함께 제시 → 승인 후에만 수정. smoke 실측 토큰 길이 분포상 1024 초과 샘플 비율도 함께 보고.
- 변경 후 `python -c "from footmemo.common.config import …"`(02 로더)로 로드 확인.

### 3.4 실행 (로그: `reports/scaleup/<SCALE_ID>/`, 각 명령 `2>&1 | tee <step>.log`)
1. `footmemo define-tests` (FR-13: 학습 QA 생성 **전에** test 500 확정)
2. `footmemo gen-qa`
3. `footmemo split` → test 교집합 0 로그 확인
4. **체크포인트 2**: `footmemo cost report`. 다음 중 하나면 중단·보고·재승인: 실제 qa_gen 증분 > `qa_gen_est × 1.2`, 또는 `remaining < eval_est × 1.3`.
5. `footmemo train --run-id train-<SCALE_ID>`
6. `footmemo eval --groups A,QWEN_BASE,QWEN_FT,E,F,H --train-run-id train-<SCALE_ID> --run-id eval-<SCALE_ID>`
7. 사용자 승인 후 Memory 서버를 새 어댑터로 재기동, 웹 채팅 2~3회·관리자 실험/학습 화면 확인.

`SCALE_ID = full-<UTC %Y%m%d-%H%M%S>`. 이전 smoke run(`train-smoke-…`, `eval-smoke-…`)은 삭제·덮어쓰기 없음.

### 3.5 결과 보고 (사용자 제출)
22 보고 5절의 구역 2(데이터)·3(비용: 추정 대비 실측)·4(학습)·5(평가: smoke 결과와 나란히, 같은 문항이 아님을 명시)·6(웹 확인)·8(문제) 형식. 실측이 아닌 값은 표시하지 않거나 "추정"/"미측정".

## 4. 엣지케이스
- gen-qa 도중 하드캡 → CLI 종료. 생성분은 배치 append로 보존(10). 사용자 결정 후 재실행 시 이어서 진행.
- split에서 교집합 > 0 → 학습 파일 미생성(11). 원인(08·10 정의) 보고, 임의 수정 금지.
- 학습 중 OOM → 새 run으로만 재시도(설정 변경 승인 필요). 실패 run 디렉터리 보존.
- 학습 중단(WSL 종료) → 12의 체크포인트 재개 또는 새 run(사용자 선택).
- full test 셋이 smoke test 셋을 포함하지 않을 수 있음 → smoke·full 결과 비교 시 "다른 문항"으로 표기.

## 5. 실패 모드와 복구
| 실패 | 감지 | 동작 | 복구 |
|---|---|---|---|
| 추정 초과 | 3.2 판정 | 실행 안 함 | 사용자 선택안으로 재추정 |
| 실비용이 추정 초과 | 체크포인트 2 | 중단 | 재승인 또는 중단 |
| 설정 변경 문제 | 학습·로드 오류 | 해당 단계 종료 | `git revert`로 config 원복, smoke 산출물은 `data/archive/`에서 복원 가능 |
| 새 어댑터 품질 불량 | 평가 | Memory는 이전 어댑터 유지 가능 | `MEMORY_ADAPTER_PATH`를 smoke 어댑터로 |

## 6. 완료 기준 (DoD)
- [ ] 체크포인트 1 승인 기록(추정표 포함), 체크포인트 2 통과 또는 재승인 기록.
- [ ] `data/archive/<SMOKE_ID>/` 보존 확인.
- [ ] test 500·train/val 규모 실측 수(목표와 차이 있으면 사유), 교집합 0 로그.
- [ ] 새 train run 완료 + `reports/eval/eval-<SCALE_ID>/summary.json` 6그룹.
- [ ] `pytest -q` 전체 재통과(설정 변경 후).
- [ ] 3.5 결과 보고 제출.
