# 18-admin-api 테스트 설계

## ① 단위테스트 — `tests/test_admin_api.py` (pytest, 기본 실행)

Fixture
- 임시 SQLite + `create_all`, `TestClient(create_app())`, `get_db` override.
- `admin_client`: 17 `create_admin` + login 쿠키 보유 클라이언트. `anon_client`: 쿠키 없음.
- `seed_chats`: 채팅 6건(UTC 2026-11-01~03) — answered 4 / uncertain 2(`iteration_limit`, `memory_unavailable`), latency_ms `[100,200,300,400,1000,None]`, memory_calls `[1,2,3,1,0,0]`; verifications: answered 4건 = done(correct), done(incorrect, admin_label=correct), pending, failed / iteration_limit = 행 없음(→ missing) / memory_unavailable = 행 없음(→ not_applicable, D25); feedback: up 2, down 1.
- `seed_usage`: api_usage committed — executive 0.01, verify 0.002, qa_gen 1.5, eval 0.3 / reserved·failed 각 1건(합계 제외 확인용).
- `file_roots`: `tmp_path/reports`, `tmp_path/experiments` + `get_file_roots` override. 내용:
  - `reports/dataset_stats.json` (11 v1 최소본: `{"schema_version":1,"counts":{"train":300,"val":50,"test":60}}`)
  - `reports/eval/r1/summary.json`(21 형식 최소본), `reports/eval/.r2.tmp/`(미완), `reports/eval/r3/summary.json`(깨진 JSON)
  - 12 4.2 형식(`schema_version:1, run_id, type, step, ts`) 사용.
  - `experiments/t1/metrics.jsonl`(status running, train step 1~5, status completed + 깨진 마지막 줄), `summary.json{status:"completed", peak_vram_mib, train_runtime_sec}` → completed
  - `experiments/t2/metrics.jsonl`(status running + train 줄, 마지막 ts = now) → running
  - `experiments/t3/metrics.jsonl`(status running + train 줄, 마지막 ts = 1시간 전, 종료 줄 없음) → **stale**
  - `experiments/t5/metrics.jsonl`(… + status failed, error_kind cuda_oom, suggestion "max_seq_len 1024→512") → failed, suggestion 노출
  - `experiments/t4/`(`tb/`만) → 제외

| # | 대상 | 입력 | 기대 |
|---|---|---|---|
| 1 | 인증 | 모든 관리자 GET/PUT 경로(파라미터화, 라우트 목록에서 자동 수집)를 anon_client로 | 전부 401 |
| 2 | 쓰기 경로 수 | `app.routes` 중 `/api/v1/admin/` 하위 비-GET | `PUT .../verification`, 17의 login/logout만 |
| 3 | p95 | `[]`, `[5]`, `[1..20]`, `[100,200,300,400,1000]` | None, 5, 19, 1000 |
| 4 | parse_period | `"2026-11-01"`,`"2026-11-01"` | [11-01 00:00Z, 11-02 00:00Z) |
| 5 | parse_period | from>to / "abc" | ValueError → API 422 |
| 6 | stats/usage | 전체 기간 | questions 6, status_counts {answered:4, uncertain:2}, latency mean 400.0, p95 1000, memory_calls total 7, feedback up 2 down 1 up_ratio≈0.667 |
| 7 | stats/usage | verification 분포 | correct 2(admin 우선 반영), pending 1, failed 1, missing 1(iteration_limit), not_applicable 1(memory_unavailable) |
| 8 | stats/usage | by_purpose | committed만 합산(qa_gen 1.5 등), total=1.812, cost_cap_usd = `usage_summary(...)["cap_usd"]`(격리 루트에 `configs/pricing.yaml` 복사) |
| 9 | stats/usage | 데이터 0건 기간 | questions 0, mean/p95 None, up_ratio None, 200 |
| 10 | stats/dataset | 파일 있음/없음/깨짐 | available true+data / false / false+error |
| 11 | chats | 필터 없음, page_size=2 | total 6, items 2, created_at desc |
| 12 | chats | label=correct | final_label 기준 2건 |
| 13 | chats | label=none / verify_status=missing / verify_status=not_applicable / status=uncertain | 3 / 1 / 1 / 2, not_applicable 행에 `uncertain_reason` 포함(화면 "불확실(사유)") |
| 14 | chats | page_size=101 / page=0 | 422 |
| 15 | chats | question 300자 | 200자 + "…" |
| 16 | chats/{id} | 존재 | trace step_no 오름차순, verification·feedback 포함 |
| 17 | chats/{id} | 없는 id | 404 |
| 18 | PUT verification | `{label:"partial", note:"x"}` | admin_label partial, admin_username 일치, reviewed_at 설정, **ai_label·ai_rationale·status 불변** |
| 19 | PUT verification | label "정답" 등 코드 외 값 | 422 |
| 20 | PUT verification | 행 없는 검증 대상 채팅(iteration_limit) / 비대상(memory_unavailable) | 행 생성 status pending·admin 필드만 / 409 `not_verifiable` |
| 21 | feedback | rating=down | 1건, question·final_label 포함 |
| 22 | experiments | 목록 | r1만(.r2.tmp·r3 제외) |
| 23 | experiments/{run_id} | r1 / r3 / `..%2Fx` / `.r2.tmp` | 200(+per_question_csv) / 404 / 404 / 404 |
| 24 | training/runs | — | t1 completed, t2 running, t3 stale, t5 failed(suggestion 포함), t4 없음; peak_vram_mib·max_steps 필드명 |
| 25 | metrics | t1, since_step=-1 | records 7개(status 0 + train 1~5 + status completed 5, 깨진 줄 제외), last_step 5, status completed, max_steps |
| 26 | metrics | t1, since_step=3 | train 4·5 + status completed(step 5) |
| 27 | metrics | since_step=99 | [] |
| 28 | metrics | step 필드 없는 줄·schema_version≠1 줄 섞임 | 그 줄 제외 |

실행: `pytest tests/test_admin_api.py -q`, 이후 `pytest -q`.

## ② HITL
사전: 17 HITL 완료(관리자 계정), API 기동, 로그인 쿠키 `/tmp/cj`.

| 단계 | 명령 | 확인 | 기대 |
|---|---|---|---|
| 1 | `curl -s http://127.0.0.1:8000/api/v1/admin/stats/usage` (쿠키 없이) | 상태 | 401 |
| 2 | `curl -s -b /tmp/cj .../admin/stats/usage \| python -m json.tool` | 필드 | 3절 구조, 채팅이 없으면 questions 0 |
| 3 | 웹 또는 curl로 채팅 1건 생성 후 2 반복 | questions | +1, verification pending→done(검증 완료 후) |
| 4 | `curl -b /tmp/cj ".../admin/chats?page=1"` → id 확인 → `.../chats/<id>` | trace·verification | trace 단계 표시, ai_label 존재(검증 끝난 경우) |
| 5 | `curl -X PUT -b /tmp/cj -H 'content-type: application/json' -d '{"label":"partial","note":"수동"}' .../chats/<id>/verification` | ai_label | admin_label=partial, ai_label 그대로 |
| 6 | `.../training/runs`, `.../experiments` | 파일 없을 때 | 빈 목록 200 (22 이후엔 run 표시) |
