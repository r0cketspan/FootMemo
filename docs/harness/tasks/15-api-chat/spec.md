# 15-api-chat — 메인 API: 채팅·피드백·health (스펙)

- 트랙: W · 의존: 14(Executive·MemoryClient), 03(DB 모델·세션), 04(llm 래퍼 팩토리), 02(설정)
- 관련 ID: FR-22~25, FR-34, NFR-02, NFR-09, NFR-10, A1, A8
- 브랜치: `task/15-api-chat`
- 생성 파일: `src/footmemo/api/__init__.py`, `api/main.py`, `api/deps.py`, `api/schemas.py`, `api/routes/__init__.py`, `api/routes/chat.py`, `api/routes/feedback.py`, `api/services/__init__.py`, `api/services/chat_store.py`, `scripts/run_api.sh`, `tests/test_api_chat.py`
- import 규칙: `api`는 torch/transformers/openai를 import하지 않는다(NFR-02, 02 AST 테스트).
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
FastAPI 메인 앱(127.0.0.1:8000): `POST /api/v1/chat`, `POST /api/v1/chat/{chat_id}/feedback`, `GET /api/v1/health`. 채팅은 Executive를 실행해 `chat_logs`·`chat_trace_steps`에 저장하고 응답한다. 예상된 실패는 HTTP 오류가 아니라 200 + `status="uncertain"`(NFR-10). 17·18이 같은 앱에 라우터를 추가하므로 앱 팩토리·의존성 구조가 공통 기반이다.

## 2. 의존 인터페이스
| ID | 시그니처 | 상태 |
|---|---|---|
| C1 | `get_settings()`: `api_host`, `api_port`, `app_db_url`, `memory_url`, `cors_origins: tuple[str, ...]`(빈 튜플 = CORS 비활성); `ConfigError`(OPENAI 키 없음 등) | 확정(02) |
| C2 | `get_paths().entity_names` | 확정(02) |
| D1 | `footmemo.db.models`: `ChatLog`, `ChatTraceStep`(unique(chat_log_id, step_no)), `Feedback`(chat_log_id unique, updated_at onupdate), 상수 `FEEDBACK_RATINGS`, `UNCERTAIN_REASONS`, `CHAT_STATUSES`, `utcnow()` | 확정(03) |
| D2 | `footmemo.db.session`: `make_engine(url)`, `make_session_factory(engine)`, `get_sessionmaker()`(lru_cache, settings.app_db_url) | 확정(03) |
| L1 | `footmemo.llm.client.get_llm_client() -> LLMClient`(캐시 없음, 키 없으면 `ConfigError`) | 확정(04) |
| E1 | 14: `Executive`, `ExecutiveResult`, `TraceStep`, `load_executive_config`, `load_executive_prompts`, `HttpMemoryClient`, `MemoryClient`, `EntitySnapper`, `load_entity_names` | 14 spec |

## 3. API 계약 (`api/schemas.py`, pydantic v2)
```python
class ChatRequest(BaseModel):
    question: str          # strip 후 1~1000자, 위반 422
class TraceStepOut(BaseModel):
    step_no: int; kind: str; payload: dict; latency_ms: int
class ChatResponse(BaseModel):
    chat_id: int
    status: Literal["answered", "uncertain"]
    uncertain_reason: str | None     # 값은 03 UNCERTAIN_REASONS 중 하나(검증은 Executive가 보장)
    answer: str
    trace: list[TraceStepOut]
    latency_ms: int
    memory_calls: int
class FeedbackRequest(BaseModel):
    rating: Literal["up", "down"]
    comment: str | None = None   # strip, 빈 문자열 → None, 최대 2000자
class FeedbackResponse(BaseModel):
    ok: bool
class HealthResponse(BaseModel):
    status: Literal["ok"]
    memory_reachable: bool
```
arch 7.1과 필드명 동일. 응답 키 추가·삭제 금지(19가 소비).

## 4. 파일별 시그니처

### `api/main.py`
```python
def create_app(*, settings: Settings | None = None) -> FastAPI
    # FastAPI(title="FootMemo API"), 라우터 등록(chat, feedback; 17·18이 여기에 include 추가),
    # cors_origins 비어있지 않을 때만 CORSMiddleware(allow_origins=list(cors_origins), allow_credentials=True) — 기본은 rewrites 동일 출처(A8)
    # GET /api/v1/health: deps.get_memory_client().health(timeout=2.0) → HealthResponse(status="ok", memory_reachable)
app = create_app()
```

### `api/deps.py`
```python
def get_session_factory_dep() -> sessionmaker          # 03 get_sessionmaker() 위임(테스트는 override)
def get_db() -> Iterator[Session]                       # 요청 단위 세션, finally close
def get_memory_client() -> MemoryClient                 # lru_cache HttpMemoryClient(settings.memory_url)
def get_snapper() -> EntitySnapper | None
    # lru_cache. get_paths().entity_names 없음/형식 오류 → 경고 로그 1회 + None (스냅 없이 동작, trace entity_snap.skipped)
def get_executive() -> Executive
    # lru_cache. Executive(get_llm_client(), get_memory_client(), load_executive_config(), snapper=get_snapper())
    # get_llm_client()가 ConfigError(OPENAI_API_KEY 미설정) → llm 자리에 KeyMissingLLM 주입:
    #   chat/chat_json 호출 시 LLMCallError(attempts=0, last_error="OPENAI_API_KEY 미설정")를 던지는 스텁 → Executive가 uncertain(openai_error)로 매핑(FR-21, 코디네이터 확정).
    #   비용 원장 미사용(호출 전 실패). 키 기입 후에는 02 get_settings 캐시 때문에 API 재시작 필요.
    # 그 외 ConfigError(configs/executive.yaml 없음·형식 오류) → 배포 오류이므로 500(예외 전파)
class KeyMissingLLM:   # deps.py 내부. chat/chat_json 시그니처는 04 LLMClient와 동일
```
테스트는 `app.dependency_overrides`로 `get_db`(임시 SQLite), `get_executive`(ScriptedLLM + FakeMemoryClient), `get_memory_client`를 교체.

### `api/services/chat_store.py`
```python
class ChatNotFound(Exception): ...
def save_chat(session: Session, question: str, result: ExecutiveResult) -> int
    # 한 트랜잭션: ChatLog 1행 + TraceStep N행(step_no 순). created_at = UTC now. commit 후 id 반환
def upsert_feedback(session: Session, chat_log_id: int, rating: str, comment: str | None, *, now: datetime | None = None) -> None
    # chat 없음 → ChatNotFound. 기존 행 있으면 rating·comment·updated_at 갱신(created_at 유지), 없으면 insert
    # unique 충돌(동시 제출) → rollback 후 1회 재시도로 update
```

### `api/routes/chat.py`
```python
router = APIRouter(prefix="/api/v1")
@router.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, background_tasks: BackgroundTasks,
         db: Session = Depends(get_db), executive: Executive = Depends(get_executive)) -> ChatResponse
    # result = executive.run(req.question)  (동기 def → 스레드풀, 단일 사용자 D7)
    # chat_id = save_chat(db, req.question, result)
    # (16이 이 지점에 검증 등록 코드 추가 — background_tasks 인자는 그 용도로 미리 둠)
    # ChatResponse 조립(trace는 result.trace 그대로)
```

### `api/routes/feedback.py`
```python
@router.post("/chat/{chat_id}/feedback", response_model=FeedbackResponse)
def feedback(chat_id: int, req: FeedbackRequest, db: Session = Depends(get_db)) -> FeedbackResponse
    # ChatNotFound → 404 {"detail":"chat_not_found"}
```

### `scripts/run_api.sh`
```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
HOST="$(.venv/bin/python -m footmemo.common.config api_host)"
PORT="$(.venv/bin/python -m footmemo.common.config api_port)"
exec .venv/bin/uvicorn footmemo.api.main:app --host "$HOST" --port "$PORT" --workers 1
```
`--workers 1`: BackgroundTasks 검증(16)이 같은 프로세스에서 돌고, 비용 하드캡 예약이 DB 트랜잭션으로 직렬화되므로 다중 워커 불필요(D7).

## 5. 엣지케이스
- Executive가 uncertain 반환 → HTTP 200, 그대로 저장(answer는 고정 문구 또는 종합 답).
- Executive가 예상 밖 예외(버그) → FastAPI 기본 500, chat 미저장(로그에 스택). 사유 집합(FR-21)을 넓히지 않음.
- DB 저장 실패(디스크·잠금) → 500. 응답에 chat_id가 필수이므로 저장 없는 응답은 만들지 않음. 이때 이미 쓴 OpenAI 비용은 `api_usage`에 남음(04).
- 피드백 재제출 → 같은 행 갱신(FR-34, `feedback.chat_log_id` unique).
- 존재하지 않는 chat_id 피드백 → 404.
- `memory_reachable` 확인은 2초 timeout, 실패해도 health는 200.
- 질문 1000자 초과 → 422(Executive 비용 보호). 이 상한은 스펙 결정(요구사항에 수치 없음).
- `OPENAI_API_KEY` 미설정 → 200 `uncertain(openai_error)`, chat 저장, trace `error`{stage:"plan", message:"OPENAI_API_KEY 미설정"}. health는 200.

## 6. 실패 모드와 복구
| 실패 | 감지 | 보이는 동작 | 복구 |
|---|---|---|---|
| Memory 다운 | 14 `MemoryUnavailable` | 200 `uncertain(memory_unavailable)`, `/health` memory_reachable=false | `scripts/run_memory.sh` |
| OpenAI 장애/캡 | 14 매핑 | 200 `uncertain(openai_error/cost_cap)` | 다음 요청 / 사용자 결정 |
| 이름 목록 없음 | deps 경고 | 스냅 없이 정상 응답 | 06 `build-canonical` 후 API 재시작(사용자) |
| app.db 미마이그레이션 | 테이블 없음 → 500 | 채팅 실패 | `scripts/backup_app_db.sh` → `alembic upgrade head`(사용자 승인, 03) |
| 프로세스 재시작 | — | 진행 중 요청 실패, 저장분 유지 | `scripts/run_api.sh` |

## 7. 완료 기준 (DoD)
1. `pytest tests/test_api_chat.py` 통과 — Fake Memory로 채팅 → DB 저장 → 피드백 갱신, Memory 다운 시 `uncertain(memory_unavailable)`.
2. import 규칙(02) 통과: `footmemo.api` 하위에 torch/transformers/openai import 없음.
3. 수동: 베이스 Qwen Memory 서버(13) + `.env` 키 상태에서 `scripts/run_api.sh` 후 curl 채팅 1회(HITL 3).
