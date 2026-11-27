# 04-llm-wrapper — OpenAI 공통 래퍼·비용 하드캡 (spec)

- 트랙 0 / 의존: 02, 03 / 브랜치: `task/04-llm-wrapper`
- 관련 ID: NFR-07, D2, FR-09, FR-25, A3, U-1, U-9 / arch 6장 "비용 하드캡 동작" / stack 6-A, 6-D, 6-G
- 원칙: **모든 OpenAI 호출은 `footmemo.llm`만 한다**(02 규칙 R3). 다른 모듈은 `LLMClient`만 사용.
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 파일
| 파일 | 역할 |
|---|---|
| `src/footmemo/llm/__init__.py` | **추가(목록 외)**: 공개 이름 재노출(`LLMClient`, `LLMResult`, `get_llm_client`, 예외 클래스) |
| `src/footmemo/llm/cost.py` | 단가 로드, 비용 계산, 토큰 추정, 원장(예약/확정/실패), CostCapExceeded |
| `src/footmemo/llm/client.py` | Transport 추상화, OpenAI Transport, LLMClient(재시도·timeout·JSON) |
| `src/footmemo/llm/usage_report.py` | 사용처별 집계 + CLI `cost report` |
| `configs/pricing.yaml` | 단가·하드캡 |
| `src/footmemo/cli.py` (수정) | `COMMAND_MODULES`에 `"footmemo.llm.usage_report"` 1줄 추가 |
| `tests/test_llm_cost.py` | 가짜 Transport 테스트 |

## 2. `configs/pricing.yaml`
```yaml
# 단가 출처: 제3자 가격표 기준, OpenAI 공식 가격 미확인(U-1). 변경은 사용자 결정.
hard_cap_usd: 20.0            # D2 누적 하드캡. 상향은 사용자 결정
default_model: gpt-4o-mini
models:
  gpt-4o-mini:
    input_per_1m_usd: 0.15
    output_per_1m_usd: 0.60
```
- 캐시 입력 할인 등은 반영하지 않는다(보수적 = 실제보다 같거나 큼).

## 3. `footmemo.llm.cost`
```python
class PricingError(Exception):
    exit_code = 1

class CostCapExceeded(Exception):
    exit_code = 4                           # cli EXIT_COST_CAP
    cap_usd: float; committed_usd: float; reserved_usd: float; estimate_usd: float
    # str: "비용 하드캡 초과: 누적 {committed:.4f} + 예약 {reserved:.4f} + 이번 추정 {estimate:.4f} > {cap:.2f} USD. `footmemo cost report`로 확인, 상향은 사용자 결정"

@dataclass(frozen=True)
class ModelPrice:
    input_per_1m_usd: float
    output_per_1m_usd: float

@dataclass(frozen=True)
class Pricing:
    hard_cap_usd: float
    default_model: str
    models: Mapping[str, ModelPrice]
    def price(self, model: str) -> ModelPrice: ...   # 없으면 PricingError("단가 미정 모델: …")

def load_pricing(path: Path | None = None) -> Pricing: ...
    # 기본 get_paths().configs/"pricing.yaml". hard_cap_usd > 0, 단가 >= 0, default_model ∈ models 아니면 PricingError
def cost_usd(price: ModelPrice, input_tokens: int, output_tokens: int) -> float: ...
    # input_tokens*in/1e6 + output_tokens*out/1e6
def estimate_input_tokens(messages: Sequence[Mapping[str, str]], encoding_name: str = "o200k_base") -> int: ...
    # tiktoken 인코딩(모듈 수준 캐시). sum(len(enc.encode(m["content"])) + 4 for m) + 3
    # tiktoken 최초 사용 시 인코딩 파일 다운로드(네트워크) — 단위테스트는 token_counter 주입으로 회피

@dataclass(frozen=True)
class UsageTotals:
    committed_usd: float
    reserved_usd: float

class CostLedger:
    def __init__(self, session_factory: sessionmaker[Session], pricing: Pricing) -> None: ...
    def totals(self) -> UsageTotals: ...
    def reserve(self, *, purpose: str, model: str, estimated_cost_usd: float,
                ref_type: str | None = None, ref_id: str | None = None) -> int: ...
    def commit(self, usage_id: int, *, input_tokens: int, output_tokens: int, cost_usd: float) -> None: ...
    def fail(self, usage_id: int) -> None: ...
```
`reserve` (한 트랜잭션, 엔진은 `make_engine(url, sqlite_immediate=True)` — 03 spec 3장):
1. `purpose ∉ USAGE_PURPOSES` → ValueError(행 삽입 없음).
2. `committed = SUM(cost_usd WHERE status='committed')`, `reserved = SUM(estimated_cost_usd WHERE status='reserved')` (NULL → 0).
3. `committed + reserved + estimated_cost_usd > hard_cap_usd` → `CostCapExceeded`(rollback, 삽입 없음). **같으면 허용.**
4. 아니면 `ApiUsage(status='reserved', cost_usd=0.0, …)` 삽입, commit, id 반환.

`commit`: 해당 행 `status='committed'`, 토큰·`cost_usd` 기록. `fail`: `status='failed'`, `cost_usd=0.0`, 토큰 NULL 유지. 대상 행이 `reserved`가 아니면 ValueError(이중 확정 방지).

알려진 동작: 예약 후 프로세스가 강제 종료되면 `reserved` 행이 남아 캡 계산에 계속 포함된다(보수적). `cost report`가 예약 합계를 보여 주며, 정리 명령은 두지 않는다(범위 밖, 필요 시 사용자 요청).

## 4. `footmemo.llm.client`
```python
class LLMError(Exception):
    exit_code = 1
class LLMCallError(LLMError):               # 재시도 후 최종 실패(OpenAI 장애·timeout·4xx 등) → 웹 uncertain(openai_error)
    attempts: int; last_error: str
class LLMResponseFormatError(LLMError):     # chat_json 응답이 JSON 파싱 불가/객체 아님 → Executive가 1회 재요청 후 executive_parse_error
    result: "LLMResult"                      # 비용은 이미 확정 기록됨

class TransportError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None: ...

@dataclass(frozen=True)
class ChatRequest:
    model: str
    messages: tuple[Mapping[str, str], ...]   # {"role": "system"|"user"|"assistant", "content": str}
    max_tokens: int
    temperature: float
    response_format: Mapping[str, Any] | None  # None 이면 텍스트
    seed: int | None

@dataclass(frozen=True)
class ChatResponse:
    text: str
    input_tokens: int                          # usage.prompt_tokens
    output_tokens: int                         # usage.completion_tokens
    model: str

class Transport(Protocol):
    def __call__(self, request: ChatRequest, *, timeout_s: float) -> ChatResponse: ...

class OpenAITransport:
    def __init__(self, api_key: str) -> None: ...
        # 지연 import: from openai import OpenAI; self._client = OpenAI(api_key=api_key, max_retries=0)
        # (재시도는 LLMClient가 직접 → 횟수 테스트 가능)
    def __call__(self, request: ChatRequest, *, timeout_s: float) -> ChatResponse: ...

@dataclass(frozen=True)
class LLMResult:
    text: str
    data: dict | None              # chat_json 일 때 파싱된 객체
    input_tokens: int
    output_tokens: int
    cost_usd: float
    usage_id: int                  # api_usage.id
    model: str
    latency_ms: int                # 성공 시도의 Transport 호출 시간
    attempts: int

class LLMClient:
    def __init__(self, *, transport: Transport, ledger: CostLedger, pricing: Pricing,
                 token_counter: Callable[[Sequence[Mapping[str, str]]], int] = estimate_input_tokens,
                 timeout_s: float = 30.0, max_retries: int = 2, backoff_s: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None: ...

    def chat(self, *, purpose: str, messages: Sequence[Mapping[str, str]], model: str | None = None,
             max_tokens: int = 512, temperature: float = 0.0, seed: int | None = None,
             ref_type: str | None = None, ref_id: str | None = None,
             deadline: float | None = None) -> LLMResult: ...

    def chat_json(self, *, purpose: str, messages: Sequence[Mapping[str, str]],
                  json_schema: Mapping[str, Any], schema_name: str, model: str | None = None,
                  max_tokens: int = 512, temperature: float = 0.0, seed: int | None = None,
                  ref_type: str | None = None, ref_id: str | None = None,
                  deadline: float | None = None) -> LLMResult: ...

def get_llm_client() -> LLMClient: ...
    # Settings.require_openai_api_key() (없으면 ConfigError), load_pricing(),
    # CostLedger(make_session_factory(make_engine(settings.app_db_url, sqlite_immediate=True)), pricing),
    # OpenAITransport(key). 캐시하지 않음(호출 측이 보관).
```

### 4.1 `chat` 처리 순서
1. 입력 검증(실패 시 예약 없음): `purpose ∈ USAGE_PURPOSES`(03 상수) 아니면 ValueError; `messages` 비어 있으면 ValueError; `model = model or pricing.default_model`; `pricing.price(model)` (PricingError).
2. 추정: `est_in = token_counter(messages)`, `estimate = cost_usd(price, est_in, max_tokens)`.
3. `usage_id = ledger.reserve(...)` → CostCapExceeded는 그대로 전파(Transport 호출 없음).
4. 시도 루프 `attempt = 1 .. 1+max_retries`:
   - `timeout = timeout_s`; `deadline`이 있으면 `remaining = deadline - clock()`; `remaining <= 0` → 루프 종료(실패 처리); `timeout = min(timeout_s, remaining)`.
   - `resp = transport(request, timeout_s=timeout)`.
   - `TransportError(retryable=True)` → 마지막 시도가 아니고 (deadline 없음 또는 `clock() + backoff < deadline`)이면 `sleep(backoff_s * 2**(attempt-1))` 후 재시도.
   - `TransportError(retryable=False)` → 즉시 실패 처리.
   - 그 외 예외(버그 등) → `ledger.fail(usage_id)` 후 원 예외 재발생.
5. 성공: `cost = cost_usd(price, resp.input_tokens, resp.output_tokens)` → `ledger.commit(...)` → LLMResult.
6. 실패: `ledger.fail(usage_id)` → `LLMCallError(attempts, last_error)`.
- 로그: 성공/실패마다 INFO 한 줄(purpose, model, 토큰, 비용, attempts). **메시지 본문·API 키는 로그에 남기지 않는다.**

### 4.2 `chat_json`
- `response_format = {"type": "json_schema", "json_schema": {"name": schema_name, "schema": json_schema, "strict": True}}` 로 `chat`과 동일 절차.
- 성공 후 `json.loads(text)`가 실패하거나 dict가 아니면 `LLMResponseFormatError(result=…)` (비용은 이미 committed — 토큰이 소비됐으므로). 성공 시 `data` 채움.

### 4.3 `OpenAITransport` (U-9: 2026-11-28 openai 3.60.0 wheel 소스로 확인한 인터페이스)
- 호출: `self._client.chat.completions.create(model=…, messages=list(…), max_completion_tokens=max_tokens, temperature=…, response_format=… (None이면 생략), seed=… (None이면 생략), timeout=timeout_s)`.
  - `max_completion_tokens`·`max_tokens` 둘 다 SDK에 존재. `max_completion_tokens` 사용(미확인: gpt-4o-mini에서 두 인자 동작 차이 — 22 실호출에서 확인).
- 응답: `text = resp.choices[0].message.content or ""`, `resp.usage.prompt_tokens`, `resp.usage.completion_tokens`, `resp.model`. `usage`가 None이면 추정값으로 대체하지 않고 `TransportError("usage 누락", retryable=False)`.
- 예외 매핑(`openai._exceptions` 클래스 존재 확인): `APITimeoutError`, `APIConnectionError`, `RateLimitError` → retryable=True; `APIStatusError` 중 `status_code >= 500` → True, 그 외(400/401/403/404/422) → False.

## 5. `footmemo.llm.usage_report`
```python
def usage_summary(session_factory: sessionmaker[Session], pricing: Pricing, *,
                  since: datetime | None = None, until: datetime | None = None) -> dict: ...
def format_summary(summary: dict) -> str: ...
def register(subparsers) -> None: ...      # footmemo cost report [--json] [--since YYYY-MM-DD] [--until YYYY-MM-DD]
def run_report(args) -> int: ...
```
`usage_summary` 반환(18 관리자 통계도 재사용 가능):
```json
{
  "cap_usd": 20.0,
  "committed_usd": 1.23, "reserved_usd": 0.01, "remaining_usd": 18.76,
  "by_purpose": {
    "qa_gen":   {"committed_calls": 0, "failed_calls": 0, "reserved_calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "reserved_usd": 0.0},
    "verify":   {"...": "..."}, "eval": {"...": "..."}, "executive": {"...": "..."}
  },
  "since": null, "until": null
}
```
- 4개 purpose 키는 항상 존재(0 채움). 토큰·비용은 committed 행만 합산. `remaining_usd = cap - committed - reserved`(기간 필터와 무관하게 **전체** 기준 — 캡은 누적이므로). 기간 필터는 `by_purpose`에만 적용(`created_at` 기준, since 포함·until 미포함, UTC 날짜).
- `format_summary`: purpose별 한 줄 표 + 합계 + `캡 20.00 / 잔액 18.76 USD`.
- `run_report`: 기본 엔진 사용. `api_usage` 테이블 없음(`OperationalError`/`no such table`) → stderr `"앱 DB 미마이그레이션: scripts/backup_app_db.sh 후 alembic upgrade head (사용자 승인 필요)"`, 반환 1. `--json`은 `json.dumps(summary, ensure_ascii=False, indent=2)`.

## 6. 엣지케이스
| 상황 | 기대 |
|---|---|
| committed+reserved+estimate == cap | 허용 |
| 초과 | CostCapExceeded, Transport 미호출, api_usage 행 증가 없음 |
| 예약 중 다른 프로세스 예약 | IMMEDIATE 트랜잭션으로 직렬화(busy_timeout 30초) |
| retryable 실패 2회 후 성공 | attempts 3, sleep 2회(1.0, 2.0), committed 1행 |
| non-retryable | attempts 1, sleep 0회, failed 1행, LLMCallError |
| deadline 경과 | 남은 시도 없이 failed + LLMCallError |
| JSON 파싱 실패 | committed(비용 기록) + LLMResponseFormatError |
| 미지원 purpose/모델 | ValueError/PricingError, 행 없음 |
| API 키 없음 | `get_llm_client()` ConfigError(exit 1) |

## 7. 실패 모드와 복구 (CLAUDE.md §5)
| 실패 | 감지 | 사용자 표시 | 복구 |
|---|---|---|---|
| OpenAI 장애/429/timeout | TransportError 재시도 한도 | 웹: 14가 `uncertain(openai_error)`, CLI: 종료 | 자동 복구 없음. api_usage `failed`(0원) |
| 하드캡 | reserve 사전 검사 | 웹 `uncertain(cost_cap)` / CLI `오류: 비용 하드캡 초과…` exit 4 | `footmemo cost report` 확인, `pricing.yaml` 상향은 사용자 결정 |
| 예약 잔존(강제 종료) | `cost report`의 reserved | 캡이 보수적으로 줄어듦 | 사용자 판단으로 수동 정리(DB 수정은 승인 필요) |
| 단가 오류(U-1) | 22에서 OpenAI 대시보드와 비교 | — | `pricing.yaml` 수정(기존 committed 비용은 재계산하지 않음 — 기록 당시 단가) |
| 이 작업은 신규 모듈 | — | — | 롤백 = 브랜치 미병합, cli.py 1줄 되돌림 |

## 8. 완료 기준 (DoD)
- [ ] `pytest tests/test_llm_cost.py` 통과(가짜 Transport, 임시 DB — 네트워크·OpenAI 호출 0).
- [ ] `pytest` 전체 통과(02 R3 규칙: `openai` import가 `footmemo.llm` 밖에 없음).
- [ ] `T=$(mktemp -d); cp -r configs $T/; FOOTMEMO_ROOT=$T footmemo cost report` → 미마이그레이션 안내 + exit 1. 이어서 `FOOTMEMO_ROOT=$T alembic upgrade head`(임시 DB) 후 재실행 → 4개 purpose 0원 표 + exit 0. (에이전트는 실제 `.env`·`data/app/app.db`를 쓰지 않도록 항상 임시 루트 사용)
- [ ] `footmemo --help`에 `cost` 표시.
