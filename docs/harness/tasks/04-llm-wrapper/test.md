# 04-llm-wrapper — 테스트 설계

프레임워크: pytest. 네트워크·OpenAI 호출 0. 임시 SQLite(`tmp_path/"app.db"`)에 `Base.metadata.create_all` (마이그레이션 검증은 03 담당).

공용 fixture:
- `pricing`: `Pricing(hard_cap_usd=1.0, default_model="m", models={"m": ModelPrice(1_000_000.0, 2_000_000.0)})` → 입력 1토큰 = $1, 출력 1토큰 = $2 (계산 단순화).
- `ledger`: `CostLedger(make_session_factory(make_engine(url, sqlite_immediate=True)), pricing)`.
- `FakeTransport`: 미리 정한 결과 큐(`ChatResponse` 또는 `TransportError` 인스턴스)를 순서대로 반환/발생, 호출 기록(`calls: list[(ChatRequest, timeout_s)]`).
- `counter = lambda msgs: 0` 기본(추정 입력 0토큰 → 추정 비용 = max_tokens × $2).
- `FakeSleep`: 인자 기록.
- `make_client(**kw)`: 위 조합의 LLMClient, `max_retries=2, backoff_s=1.0`.

## ① 단위테스트 (tests/test_llm_cost.py)

### 단가·비용
| # | 케이스 | 입력 | 기대 |
|---|---|---|---|
| P1 | 실제 pricing.yaml 로드 | `load_pricing(repo_root/"configs/pricing.yaml")` | cap 20.0, default `gpt-4o-mini`, in 0.15, out 0.60 |
| P2 | 비용 계산 | `cost_usd(ModelPrice(0.15,0.60), 1_000_000, 500_000)` | `0.45` (approx 1e-12) |
| P3 | 미등록 모델 | `pricing.price("x")` | PricingError |
| P4 | 잘못된 파일 | `hard_cap_usd: 0` / default_model 미등록 | PricingError |

### 하드캡(원장)
| # | 케이스 | 절차 | 기대 |
|---|---|---|---|
| C1 | 캡 직전 허용 | cap 1.0, `reserve(estimated_cost_usd=1.0)` | 성공, reserved 1행 |
| C2 | 초과 차단 | committed 0.6 행 존재 → `reserve(0.5)` | CostCapExceeded, `committed_usd==0.6`, `estimate_usd==0.5`, 행 수 불변 |
| C3 | 예약 포함 판정 | reserved 0.6 존재 → `reserve(0.5)` | CostCapExceeded |
| C4 | failed 미포함 | failed 행(estimated 5.0, cost 0) → `reserve(0.9)` | 성공 |
| C5 | commit | reserve → `commit(id, input_tokens=3, output_tokens=4, cost_usd=0.1)` | status committed, 토큰·비용 기록 |
| C6 | fail | reserve → `fail(id)` | status failed, cost_usd 0.0 |
| C7 | 이중 확정 방지 | commit 후 다시 commit / fail | ValueError |
| C8 | purpose 검증 | `reserve(purpose="chat")` | ValueError, 행 없음 |
| C9 | 예외 메시지 | C2의 str | `비용 하드캡 초과` 포함, `exit_code == 4` |

### LLMClient.chat
| # | 케이스 | 설정 | 기대 |
|---|---|---|---|
| L1 | 정상 | Fake: `ChatResponse("hi", 2, 3, "m")`, `max_tokens=10`, cap 100 | result.text `hi`, cost `2*1+3*2=8.0`, attempts 1, api_usage 1행 committed cost 8.0 |
| L2 | 추정에 max_tokens 사용 | cap 19, counter→0, max_tokens 10 (추정 20) | CostCapExceeded, `FakeTransport.calls == []` |
| L3 | 캡 직전 허용 | cap 20, 위와 동일 | 성공 |
| L4 | 재시도 후 성공 | Fake: retryable, retryable, 성공 | attempts 3, sleep 기록 `[1.0, 2.0]`, committed 1행(예약 1개만) |
| L5 | 재시도 소진 | retryable × 3 | LLMCallError(attempts 3), sleep `[1.0, 2.0]`, failed 1행 cost 0 |
| L6 | 재시도 불가 | non-retryable | LLMCallError attempts 1, sleep `[]`, failed |
| L7 | max_retries=0 | retryable 1회 | attempts 1, 실패 |
| L8 | 예상 밖 예외 | Fake가 `RuntimeError` | RuntimeError 전파, failed 1행 |
| L9 | purpose 검증 | `purpose="x"` | ValueError, 행 0, Transport 미호출 |
| L10 | 빈 messages | `[]` | ValueError |
| L11 | deadline 반영 timeout | `clock`이 100.0 반환, `deadline=105.0`, timeout_s 30 | Transport에 전달된 `timeout_s == 5.0` |
| L12 | deadline 경과 | `clock` 110.0, deadline 105.0 | Transport 미호출, LLMCallError, failed 1행 |
| L13 | deadline 안에서만 backoff | clock 100.0 고정, deadline 100.5, retryable 1회 | sleep 미호출(백오프 1.0이 마감 초과), LLMCallError |
| L14 | ref 기록 | `ref_type="chat_log", ref_id="12"` | api_usage 행에 기록 |
| L15 | 기본 모델 | model 생략 | ChatRequest.model == pricing.default_model |

### LLMClient.chat_json
| # | 케이스 | 설정 | 기대 |
|---|---|---|---|
| J1 | 정상 | Fake text `{"a": 1}` | `data == {"a": 1}`; ChatRequest.response_format == `{"type":"json_schema","json_schema":{"name":"s","schema":{...},"strict":True}}` |
| J2 | 파싱 실패 | text `not json` | LLMResponseFormatError, `.result.cost_usd > 0`, api_usage committed |
| J3 | 비객체 | text `[1,2]` | LLMResponseFormatError |

### OpenAITransport 예외 매핑 (SDK 객체를 만들지 않고 매핑 함수 단위로)
- 구현은 예외 매핑을 `_map_openai_error(exc) -> TransportError` 함수로 분리한다.
| # | 입력 | 기대 retryable |
|---|---|---|
| E1 | `openai.APITimeoutError(request=httpx 요청 더미)` | True |
| E2 | `openai.RateLimitError` (status 429 응답 더미) | True |
| E3 | `openai.APIStatusError` status 500 | True |
| E4 | `openai.APIStatusError` status 400 / 401 | False |
- 더미 요청/응답 객체 생성 방법은 openai 3.60.0 예외 생성자 시그니처에 맞춘다(미확인 — 생성이 번거로우면 `exc.__class__` 기반 분기를 `type` 대체 객체로 검증해도 됨). 이 테스트 파일은 `footmemo.llm` 테스트이므로 R3 예외(테스트는 src 밖이라 규칙 대상 아님).

### 사용처 리포트
| # | 케이스 | 데이터 | 기대 |
|---|---|---|---|
| R1 | 합계 | committed: qa_gen 0.1(in 10/out 5), qa_gen 0.2(in 20/out 10), verify 0.3 / failed: eval 1건 / reserved: executive est 0.05 | qa_gen `committed_calls 2, input 30, output 15, cost 0.3`; verify cost 0.3; eval `failed_calls 1, cost 0`; executive `reserved_calls 1, reserved_usd 0.05`; `committed_usd 0.6`, `remaining_usd == cap - 0.65` |
| R2 | 빈 DB | — | 4개 키 모두 0, remaining == cap |
| R3 | 기간 필터 | since=2026-11-28 → 그 이전 행 제외 | by_purpose 변화, remaining은 전체 기준 그대로 |
| R4 | CLI 미마이그레이션 | 테이블 없는 임시 DB(격리 루트 + repo configs 복사)로 `main(["cost","report"])` | 반환 1, stderr `미마이그레이션` |
| R5 | CLI JSON | 테이블 생성 후 `main(["cost","report","--json"])` | stdout JSON 파싱 가능, `by_purpose` 4키 |

### (선택, network 마커) 토큰 추정
| # | 케이스 | 기대 |
|---|---|---|
| N1 | `@pytest.mark.network` `estimate_input_tokens([{"role":"user","content":"hello"}])` | 정수 > 4 (tiktoken 인코딩 다운로드 필요) |

## ② HITL (사용자 직접 실행)

### H1. 테스트
```bash
.venv/bin/pytest -q tests/test_llm_cost.py
.venv/bin/pytest -q tests/test_import_rules.py
```
- 기대: 전부 pass.

### H2. 비용 리포트(실제 app.db — 마이그레이션 승인 후에만)
```bash
.venv/bin/footmemo cost report
```
- 미마이그레이션이면 안내 문구 + rc 1(정상 동작). 마이그레이션 후에는 4개 사용처 0원, `캡 20.00 / 잔액 20.00 USD`.

### H3. (선택, 비용 발생 ~$0.0001) 실호출 1회 — 사용자가 `.env`에 키 기입 후
```bash
.venv/bin/python -c "from footmemo.llm import get_llm_client; r=get_llm_client().chat(purpose='eval', messages=[{'role':'user','content':'Say OK'}], max_tokens=5); print(r.text, r.input_tokens, r.output_tokens, r.cost_usd)"
.venv/bin/footmemo cost report
```
- 확인 포인트: 응답 텍스트 출력, `eval` 사용처 committed_calls 1·비용 > 0. OpenAI 대시보드 사용량과 토큰 수 비교(U-1·U-9 실측). 이 단계는 22 이전 언제든 선택.
