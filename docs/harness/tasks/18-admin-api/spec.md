# 18-admin-api 스펙 — 관리자 조회·검수 API

- 트랙: W / 브랜치: `task/18-admin-api` / 의존: 17(인증), 16(verifications), 15(chat_logs·deps), 04(usage_report), 파일 형식 11·12·21
- 관련 ID: FR-26~29, FR-35, FR-36, D9, D10, A10, NFR-18
- GPU / API / 수동: — / — / —
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
관리자 화면(20)이 쓰는 **조회·검수 전용** API. 실행 엔드포인트(학습·평가·검증 실행)는 만들지 않는다(D9).
- DB 집계: 사용 통계, 채팅 목록·상세, 피드백 목록, 관리자 최종 라벨 갱신(AI 라벨 보존).
- 파일 읽기: `reports/dataset_stats.json`, `reports/eval/<run_id>/`, `experiments/<run_id>/metrics.jsonl`. 쓰기 없음.
- 모든 엔드포인트는 라우터 단위 `dependencies=[Depends(get_current_admin)]` → 인증 없으면 401.

## 2. 의존 인터페이스 (02/03/04/11/12/16 spec 대조 완료)
| 출처 | 가정 |
|---|---|
| 17 | `footmemo.api.auth.get_current_admin` (AdminUser 반환, 실패 401) |
| 15 | `footmemo.api.deps.get_db`, `footmemo.api.main.create_app`(18은 라우터 4개 include 추가) |
| 03 | `ChatLog`(arch 6장 컬럼), `ChatTraceStep(chat_log_id, step_no, kind, payload, latency_ms)`, `Verification(chat_log_id unique, status, ai_label, ai_rationale, evidence, ai_prompt_version, ai_verified_at, admin_label, admin_note, admin_user_id, reviewed_at, error)`, `Feedback(chat_log_id unique, rating, comment, created_at, updated_at)`, `ApiUsage(created_at, purpose, status, cost_usd, input_tokens, output_tokens, ...)` |
| 03 | **라벨 저장 코드** `VERIFICATION_LABELS = (correct, incorrect, unsupported, partial)`, `VERIFICATION_LABELS_KO`, `VERIFICATION_STATUSES`, `CHAT_STATUSES`, `UNCERTAIN_REASONS`, `USAGE_PURPOSES` — 03 2.2 상수를 import(18이 새로 정의하지 않음). 16도 같은 상수 사용 |
| 16 | 검증 대상 채팅(answered 또는 uncertain(iteration_limit))만 `pending` 행 생성. 고정 안내 문구로 끝난 uncertain(그 외 5개 사유)은 **검증하지 않고 행도 없음**(D25 — 사용자 결정). 16 `is_verifiable(chat)` 재사용. 16 `run_verification`은 admin_* 필드를 수정하지 않음 |
| 04 | `footmemo.llm.usage_report.usage_summary(session_factory, pricing, *, since=None, until=None) -> {cap_usd, committed_usd, reserved_usd, remaining_usd, by_purpose:{qa_gen,verify,eval,executive:{committed_calls, failed_calls, reserved_calls, input_tokens, output_tokens, cost_usd, reserved_usd}}, since, until}`, `footmemo.llm.cost.load_pricing()` |
| 02 | `get_paths()` → `.reports`, `.eval_reports`(=reports/eval), `.dataset_stats`, `.experiments`; `footmemo.common.io.read_jsonl(path, *, missing_ok=False)`(깨진 마지막 줄 무시), `iter_jsonl` |
| 11 | `reports/dataset_stats.json` — 내용은 그대로 전달(스키마 해석 안 함). 11 스키마 v1 키: `counts{train,val,test}`, `by_type{split:{qa_type:n}}`, `by_origin`, `dropped`, `entity_coverage{type:{covered,total,ratio}}`, `test_isolation` |
| 12 | `experiments/<run_id>/metrics.jsonl`(12 4.2: 줄마다 `schema_version, run_id, type ∈ {status,train,eval,checkpoint}, step, ts`; train 줄 `max_steps, epoch, progress, train_loss, learning_rate, grad_norm, tokens_per_sec, peak_vram_mib, elapsed_sec, eta_sec`; status 줄 `status ∈ {running,completed,failed,interrupted}, error_kind, message, suggestion`), `summary.json`(종료 시: `run_id, status, started_at, ended_at, train_runtime_sec, max_steps, global_step, final_train_loss, peak_vram_mib, checkpoints[{checkpoint, step, val_em, val_n}], best_checkpoint, adapter_path`), `run_meta.json`(02 run_meta 스키마, `extra.max_steps`) |
| 21 | `reports/eval/<run_id>/summary.json` (21 spec 4절 형식). 완료된 run만 디렉터리가 존재(원자적 rename) |

program_list 미기재 수정 파일: `src/footmemo/api/main.py`(include_router 4줄).

## 3. 공통 규칙
- 기간 파라미터 `from`, `to`: ISO 8601(`2026-11-28` 또는 `2026-11-28T10:00:00Z`). 날짜만 주면 `from`=그날 00:00 UTC, `to`=그날 **포함**(= 다음날 00:00 미만). 파싱 실패 422. `from > to` → 422.
- 페이지: `page`(1부터, 기본 1), `page_size`(기본 20, 1~100). 응답 `{items, page, page_size, total}`. 정렬 `created_at desc, id desc`.
- final_label = `admin_label` 있으면 그것, 없으면 `ai_label`, 둘 다 없으면 null.
- 시간 응답은 UTC ISO 8601(`Z`). naive 값은 UTC 간주.
- run_id 경로 파라미터: `^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$` 불일치 또는 해석 경로가 루트 밖이면 404(경로 탐색 방지).
- P95 = nearest-rank: 오름차순 정렬, `idx = ceil(0.95*n) - 1`. n=0이면 null. (21과 동일 정의)

## 4. 엔드포인트와 응답
| 메서드·경로 | 파라미터 | 응답 |
|---|---|---|
| GET `/api/v1/admin/stats/usage` | from, to | `UsageStats` (아래) |
| GET `/api/v1/admin/stats/dataset` | — | `{available: bool, mtime: str\|null, data: object\|null}` (파일 없음 → available=false, JSON 깨짐 → available=false + `error:"invalid_json"`) |
| GET `/api/v1/admin/chats` | label(`correct\|incorrect\|unsupported\|partial\|none`), status(`answered\|uncertain`), verify_status(`pending\|done\|failed\|missing\|not_applicable`), from, to, page, page_size | `{items: ChatListItem[], ...}` |
| GET `/api/v1/admin/chats/{id}` | — | `ChatDetail`. 없으면 404 |
| PUT `/api/v1/admin/chats/{id}/verification` | body `{label: 4코드 중 하나, note?: str(≤2000)}` | 갱신된 `VerificationOut`. 채팅 없음 404, 라벨 오류 422, 검증 비대상 채팅(not_applicable) 409 `{"detail":"not_verifiable"}` |
| GET `/api/v1/admin/feedback` | rating(`up\|down`), from, to, page, page_size | `{items: FeedbackItem[], ...}` |
| GET `/api/v1/admin/experiments` | — | `{items: [{run_id, created_at, groups: str[], n_questions, scale}]}` created_at desc |
| GET `/api/v1/admin/experiments/{run_id}` | — | summary.json 원문 + `{"per_question_csv": bool}` 필드 추가. 없음 404 |
| GET `/api/v1/admin/training/runs` | — | `{items: TrainingRunItem[]}` started_at desc |
| GET `/api/v1/admin/training/runs/{run_id}/metrics` | since_step(int, 기본 -1) | `{run_id, status, max_steps, last_step, records: object[]}` — `step > since_step`인 줄만, step 오름차순 |

```python
class UsageStats(BaseModel):
    from_: datetime | None = Field(alias="from"); to: datetime | None
    questions: int
    status_counts: dict[str, int]               # {"answered": n, "uncertain": n}
    uncertain_reasons: dict[str, int]           # 사유별
    latency_ms: dict[str, float | None]         # {"mean":..., "p95":...}
    memory_calls: dict[str, float | int | None] # {"total":..., "per_question_mean":...}
    chat_tokens: dict[str, int]                 # chat_logs 합 {"input":..., "output":...}
    cost_usd: dict                              # {"total": float, "by_purpose": {qa_gen, verify, eval, executive: {calls, input_tokens, output_tokens, cost_usd}}}
    cost_cap_usd: float
    feedback: dict                              # {"up": n, "down": n, "up_ratio": float|None}
    verification: dict[str, int]                # {"correct","incorrect","unsupported","partial"}: final_label 기준, + "pending","failed","missing"(대상인데 행 없음), "not_applicable"(D25: 고정 문구 uncertain — 라벨 분포 분모에서 제외)
class ChatListItem(BaseModel):
    id: int; created_at: datetime; question: str  # 200자 초과 시 잘라 "…"
    status: str; uncertain_reason: str | None; latency_ms: int | None; memory_calls: int | None
    verify_status: str            # pending|done|failed|missing(검증 대상인데 행 없음)|not_applicable(D25 비대상 uncertain — 화면 "불확실(사유)")
    ai_label: str | None; admin_label: str | None; final_label: str | None
    feedback_rating: str | None
class ChatDetail(BaseModel):
    chat: dict                     # chat_logs 전 컬럼
    trace: list[dict]              # [{step_no, kind, payload, latency_ms}] step_no 오름차순
    verification: VerificationOut | None
    feedback: dict | None          # {rating, comment, created_at, updated_at}
class VerificationOut(BaseModel):
    status: str; ai_label: str | None; ai_rationale: str | None; evidence: Any
    ai_prompt_version: str | None; ai_verified_at: datetime | None; error: str | None
    admin_label: str | None; admin_note: str | None; admin_username: str | None
    reviewed_at: datetime | None; final_label: str | None
class FeedbackItem(BaseModel):
    chat_id: int; rating: str; comment: str | None; created_at: datetime; updated_at: datetime | None
    question: str; answer: str | None   # 각 200자 절단
    status: str; verify_status: str; final_label: str | None
class TrainingRunItem(BaseModel):
    run_id: str; started_at: str | None
    status: str                    # completed|failed|interrupted|running|stale|unknown (아래 run_status)
    last_step: int | None; max_steps: int | None; progress: float | None
    eta_sec: float | None; peak_vram_mib: float | None; updated_at: str | None  # metrics.jsonl 마지막 줄 ts
    error_kind: str | None; suggestion: str | None   # 마지막 status 줄(OOM 제안 표시용)
```

## 5. 파일별 시그니처
### `src/footmemo/api/services/stats.py`
```python
def p95(values: Sequence[float]) -> float | None
def mean(values: Sequence[float]) -> float | None
def final_label(v: Verification | None) -> str | None
def usage_stats(db: Session, start: datetime | None, end: datetime | None) -> dict   # UsageStats 내용
def parse_period(from_: str | None, to: str | None) -> tuple[datetime | None, datetime | None]  # 3절 규칙, ValueError
```
- 집계는 `chat_logs.created_at ∈ [start, end)` 대상. by_purpose는 04 `usage_summary(get_sessionmaker(), load_pricing(), since=start, until=end)`의 `by_purpose`를 `{calls: committed_calls, input_tokens, output_tokens, cost_usd}`로 매핑(04는 날짜 단위 필터 — 시각 단위 from/to는 날짜로 내림, 응답에 그대로 표기), `cost_cap_usd = usage_summary.cap_usd`. 피드백·검증은 대상 채팅에 연결된 것만.
- SQLite 전용 함수 금지(NFR-15). P95는 Python에서 계산(단일 사용자 규모, D7).

### `src/footmemo/api/services/files.py`
```python
STALE_AFTER_SEC = 600
def safe_run_dir(root: Path, run_id: str) -> Path | None          # 정규식 + resolve 후 root 하위 확인
def read_json_file(path: Path) -> dict | None                     # 없음/깨짐 → None (로그 warning)
def read_dataset_stats(reports_dir: Path) -> dict                 # {available, mtime, data[, error]}
def list_eval_runs(reports_dir: Path) -> list[dict]               # reports/eval/*/summary.json, '.'로 시작 디렉터리 제외
def get_eval_run(reports_dir: Path, run_id: str) -> dict | None
def list_training_runs(experiments_dir: Path, now: float | None = None) -> list[dict]
def run_status(run_dir: Path, now: float) -> str
    # 1) summary.json status 있으면 그대로(completed/failed/interrupted)
    # 2) metrics.jsonl 마지막 type=status 줄이 종료 상태(completed/failed/interrupted)면 그것
    # 3) 마지막 status가 running(종료 줄 없음): 마지막 줄 ts가 now-STALE_AFTER_SEC 이내 → running, 아니면 stale(강제 종료 추정 — 12 4.2 전달 사항)
    # 4) metrics.jsonl 없음 → unknown
def read_metrics(experiments_dir: Path, run_id: str, since_step: int) -> dict | None
```
- `metrics.jsonl`도 `summary.json`도 없는 디렉터리는 학습 run 목록에서 제외(12는 status running 줄을 run_meta보다 먼저 씀). `started_at` = summary.started_at 또는 첫 status 줄 ts.
- metrics 줄에 `step` 없거나 int 아님, 또는 `schema_version` ≠ 1 → 그 줄 건너뜀(경고 1회).
- last_step·progress·eta_sec·peak_vram_mib는 마지막 `type=train` 줄에서, max_steps는 마지막 줄의 값.

### `src/footmemo/api/routes/admin_stats.py` / `admin_chats.py` / `admin_feedback.py` / `admin_files.py`
```python
router = APIRouter(prefix="/api/v1/admin", dependencies=[Depends(get_current_admin)])
def get_file_roots() -> tuple[Path, Path]   # (get_paths().reports, get_paths().experiments); admin_files.py에 정의, 테스트에서 override
```
- admin_stats: `stats/usage`, `stats/dataset`
- admin_chats: `chats`, `chats/{id}`, `PUT chats/{id}/verification`
  - PUT: `admin_label=label, admin_note=note, admin_user_id=admin.id, reviewed_at=now`. `ai_label`·`ai_rationale`·`evidence`·`status`는 **건드리지 않는다**. verifications 행이 없고 검증 대상이면 `status="pending"`으로 새로 만들고 관리자 필드만 채운다(이후 `verify --pending`이 AI 필드만 채우고 admin 필드는 보존 — 16 4.3). 비대상(not_applicable)이면 409.
- admin_feedback: `feedback`
- admin_files: `experiments`, `experiments/{run_id}`, `training/runs`, `training/runs/{run_id}/metrics`

## 6. 엣지케이스
- 데이터 0건: questions=0, mean/p95 null, up_ratio null, 500 아님.
- latency_ms가 null인 채팅은 지연 통계에서 제외.
- `label=none` → final_label null인 채팅(not_applicable 포함). `verify_status=missing` → 검증 대상인데 행 없음, `not_applicable` → 비대상 uncertain(행 없음, D25).
- metrics.jsonl 마지막 줄이 쓰는 중(깨짐) → 무시, 나머지 반환.
- since_step이 last_step 이상 → records [].
- reports/eval 아래 `.tmp` 디렉터리(21 작성 중) → 목록 제외.
- summary.json 손상 → 목록에서 제외 + warning 로그, 상세 404.
- `experiments/`·`reports/` 디렉터리 자체가 없음 → 빈 목록 / available=false.
- run_id `../x`, `.hidden` → 404.

## 7. 실패 모드와 복구
| 실패 | 감지 | 보이는 동작 | 복구 |
|---|---|---|---|
| 미인증 | 17 의존성 | 401 → 화면 로그인 이동 | 재로그인 |
| 파일 깨짐·없음 | JSON 파싱 실패 | 해당 항목 미표시/available=false, API 200 | 쓰는 쪽(11·12·21) 재실행 |
| 학습 중 metrics 동시 쓰기 | 마지막 줄 깨짐 | 마지막 줄 제외 | 다음 폴링에서 반영 |
| 잘못된 라벨 수정 | — | — | 관리자가 PUT 재호출로 덮어씀(AI 라벨은 보존되어 원복 근거 유지) |
| 배포 롤백 | — | — | 신규 파일 + main.py include 4줄 → 커밋 revert. DB 스키마 변경 없음 |

## 8. 완료 기준 (DoD)
- [ ] test.md ① 전부 PASS + 전체 `pytest` 재통과, import 규칙 테스트 통과.
- [ ] 모든 관리자 엔드포인트(17의 login 제외)가 미인증 401 — 파라미터화 테스트.
- [ ] fixture 파일(11·12·21 spec 형식)로 파일 기반 엔드포인트 응답 검증 — 12 형식 fixture는 running/completed/failed(cuda_oom)/stale(종료 줄 없음, 오래된 ts) 4종.
- [ ] PUT 후 ai_label 보존 확인.
- [ ] 쓰기 엔드포인트가 PUT verification 하나뿐임(라우트 목록 테스트).
