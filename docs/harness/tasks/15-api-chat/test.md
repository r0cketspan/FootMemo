# 15-api-chat — 테스트 설계

## ① 단위테스트 (pytest, `tests/test_api_chat.py`)
- fixture `db`: `make_engine(f"sqlite:///{tmp_path}/app.db")` + `Base.metadata.create_all` + `make_session_factory`(03) — 실제 `data/app/app.db`는 건드리지 않음. 02 conftest `isolated_root`가 FOOTMEMO_ROOT·env를 격리.
- fixture `client`: `create_app(settings=테스트 설정)` + `dependency_overrides`: `get_db`(tmp 세션), `get_executive`(14 `Executive(ScriptedLLM, FakeMemoryClient, cfg, snapper=None)`), `get_memory_client`(FakeMemoryClient). `ScriptedLLM`은 테스트 파일 안에 정의(14와 동일 방식, 파일 간 import 금지).
- OpenAI·GPU·네트워크 없음.

| # | 대상 | 입력 | 기대 |
|---|---|---|---|
| 1 | **응답 계약** | 정상 시나리오(plan → Memory "Argentina" → judge sufficient → synth) `POST /api/v1/chat {"question":"2022년 월드컵 우승국은?"}` | 200, 키 집합 == `{chat_id,status,uncertain_reason,answer,trace,latency_ms,memory_calls}`, status `answered`, `uncertain_reason` null, memory_calls 1 |
| 2 | **DB 저장** | 1번 후 DB 조회 | `chat_logs` 1행(question·answer·status·memory_calls·iterations·executive_model·prompt_version·input/output_tokens·cost_usd·memory_model_version 채워짐, created_at UTC), `chat_trace_steps` 행 수 == 응답 trace 길이, step_no 1..N, payload JSON 왕복 동일 |
| 3 | trace 순서 | 1번 응답 | kind 순서 `entity_plan, entity_snap, sub_query, memory_answer, judge, final` |
| 4 | **Memory 다운** | `FakeMemoryClient(fail="connect_error")` | 200, status `uncertain`, reason `memory_unavailable`, DB에도 같은 status·reason 저장 |
| 5 | cost_cap | plan에서 `CostCapExceeded` | 200 `uncertain(cost_cap)` |
| 6 | 입력 검증 | `{}` / `{"question":"  "}` / 1001자 | 422, Executive 미호출 |
| 7 | 예상 밖 예외 | Executive.run이 RuntimeError | 500, chat_logs 0행 (`TestClient(raise_server_exceptions=False)`) |
| 8 | **피드백 생성** | `POST /api/v1/chat/{id}/feedback {"rating":"up","comment":"좋아요"}` | 200 `{"ok":true}`, feedback 1행 |
| 9 | **피드백 upsert** | 같은 chat에 `{"rating":"down","comment":null}` | 행 수 1 유지, rating down, comment null, updated_at ≥ 이전, created_at 불변 |
| 10 | 빈 코멘트 | `"comment":"   "` | 저장값 None |
| 11 | 없는 chat | `/chat/9999/feedback` | 404 `{"detail":"chat_not_found"}` |
| 12 | rating 검증 | `"rating":"meh"` | 422 |
| 13 | health 정상 | Fake health True | `{"status":"ok","memory_reachable":true}` |
| 14 | health 다운 | Fake health False | 200 `{"status":"ok","memory_reachable":false}` |
| 15 | `get_snapper` 파일 없음 | 격리 루트(entity_names 없음), `get_snapper.cache_clear()` | None 반환, 경고 로그, 예외 없음 |
| 15b | OPENAI 키 없음 | `get_executive` override 없이(격리 루트라 키 없음), `configs_copy`로 executive 설정 제공, `get_memory_client`만 Fake | `POST /chat` 200 `uncertain(openai_error)`, chat_logs 1행, Memory 호출 0, `/health` 200 |
| 16 | `save_chat` 단위 | ExecutiveResult 직접 구성 | 반환 id로 조회 시 trace N행 |
| 17 | `upsert_feedback` 단위 | 없는 id | `ChatNotFound` |
| 18 | CORS 기본 비활성 | cors_origins `[]` | 응답에 `access-control-allow-origin` 없음 |
| 19 | 경량 import | 서브프로세스 `import footmemo.api.main, sys; print(any(m in sys.modules for m in ("torch","transformers","openai")))` | `False` — **openai는 04 래퍼가 지연 import한다는 가정**(아니면 openai 항목 제외하고 04와 정합) |

## ② HITL
전제: 03 마이그레이션이 실제 `app.db`에 적용됨(사용자 승인), 13 Memory 서버(베이스 Qwen) 기동, `.env`에 `OPENAI_API_KEY`(사용자 기입).

| 단계 | 명령/행동 | 확인 포인트 | 기대 |
|---|---|---|---|
| 1 | `scripts/run_api.sh` | 기동 | `Uvicorn running on http://127.0.0.1:8000` |
| 2 | `curl -s 127.0.0.1:8000/api/v1/health` | Memory 연결 | `{"status":"ok","memory_reachable":true}` |
| 3 | `curl -s -X POST 127.0.0.1:8000/api/v1/chat -H 'Content-Type: application/json' -d '{"question":"2022년 월드컵 우승국은?"}' \| python -m json.tool` | 응답 | status·answer·trace 존재. 베이스 Qwen이라 정답 여부는 판단하지 않음 |
| 4 | `curl -s -X POST 127.0.0.1:8000/api/v1/chat/<id>/feedback -H 'Content-Type: application/json' -d '{"rating":"up"}'` | 피드백 | `{"ok":true}` |
| 5 | `sqlite3 data/app/app.db "select id,status,uncertain_reason,memory_calls,cost_usd from chat_logs order by id desc limit 3;"` | 저장 | 3번 요청이 저장됨, cost_usd > 0 |
| 6 | Memory 서버 중지 후 3번 반복 | 실패 표시 | 200, `uncertain` / `memory_unavailable`, health false |
| 7 | `footmemo cost report` | 비용 원장 | executive 사용처에 3·6번 호출 반영 |
