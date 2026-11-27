# 21-evaluation 테스트 설계

## ① 단위테스트 — `tests/test_evaluation.py` (pytest 기본 실행: GPU·네트워크·OpenAI 없음)

가짜 구성요소
- `FakeLLMClient`: `chat`/`chat_json` 호출을 `calls` 리스트에 (purpose, messages, kwargs)로 기록, 사전 정의 응답 큐 반환, 호출당 `input_tokens=10, output_tokens=5, cost_usd=0.001`. 옵션으로 n번째 호출에서 `LLMError`/`CostCapExceeded` 발생.
- `fake_model_loader(base_model, adapter_path, gen)`(13 `MemoryModel.load` 대체): `generate`가 dict 매핑으로 답 반환, `version` = base 또는 `base+<run_id>`. 로드 횟수 기록.
- `FakeExecutive`(executive_factory가 반환): `run(q)`가 mode·memory_client를 사용해 `memory_client.query` 1회(single) 또는 2회(iterative) 호출 후 고정 결과 반환.
- `FakeSnapper`: A·H·QWEN 그룹 실행 중 호출되면 AssertionError.
- fixture 파일: `tests/fixtures/eval/test_mini.jsonl`(6문항: single 2, multi_hop 2(gold 2개짜리 1), out_of_scope 1(answerable false), obscure 1(qa_type single)) — 08 5장 키 전체, `tests/fixtures/eval/documents/`(07 형식 md 3개 + index.json), `entity_names.json`(이름 5개, 그중 "Lionel Messi").

| # | 대상 | 입력 | 기대 |
|---|---|---|---|
| 1 | normalize_answer | `"  Brazil!! "`, `"ＢＲＡＺＩＬ"` | 둘 다 `"brazil"` |
| 2 | exact_match | pred "Brazil.", golds ["brazil"] / pred "Brazil won" | 1.0 / 0.0 |
| 3 | token_f1 | pred "france argentina", gold "argentina" | 0.6667(±1e-4) |
| 4 | token_f1 | 여러 gold | 최대값 |
| 5 | set_f1 | golds ["A","B"], pred "A, C" | 0.5 |
| 6 | set_f1 | golds 1개 | None |
| 7 | p95 | [] / [5] / 1..20 | None / 5 / 19 (18 테스트와 동일 값) |
| 8 | aggregate_group | 손으로 만든 rows 6개 | em·token_f1 평균, multihop_n, abstention_n, unsupported_claim_rate = Σunsup/Σtotal, latency mean/p95, api_calls 합 — 기대값 하드코딩 |
| 9 | aggregate_group | 답변 불가 문항 없음 | abstention_acc None |
| 10 | parse_groups | "F,A,A" / "X" | ValueError(중복) / ValueError |
| 11 | parse_groups | "F,QWEN_BASE,A" | [A, QWEN_BASE, F] (실행 순서) |
| 12 | load_test_items | fixture, limit=3 | 3개, 파일·줄 순서 유지, answerable 필드 그대로, gold = answers(답변 불가면 []) |
| 13 | build_oracle_index / oracle_context | source_ids 일치 문서 | 해당 문서 본문 포함, max_chars 절단, 일치 없음 → "" |
| 14 | EvalLLM | Executive가 purpose="executive"로 호출 | inner에는 purpose="eval", ref_type="eval_run" 전달, counters 누적, reset 후 0 |
| 15 | **A 그룹 격리** | 실행 후 FakeLLM.calls 중 A 구간 메시지 | entity_names 항목("Lionel Messi")·문서 본문 미포함, Snapper 미호출 |
| 16 | InProcessMemoryClient | generate_fn 정상 / RuntimeError("CUDA out of memory") | MemoryQueryResponse(answer, model_version) / MemoryUnavailable |
| 17 | judge | chat_json 정상 JSON | JudgeResult 필드 매핑, failed False |
| 18 | judge | 1회차 스키마 불일치, 2회차 정상 | 2회 호출, 성공 |
| 19 | judge | 2회 모두 불일치 / LLMError | failed True, 필드 None |
| 20 | judge | prediction "" | LLM 호출 0, abstained True, correct False |
| 21 | judge | CostCapExceeded | 전파 |
| 22 | write_report | 정상 | `.<run_id>.tmp` 없음, 최종 디렉터리에 summary.json·per_question.csv·run_meta.json, CSV 헤더 = PER_QUESTION_FIELDS |
| 23 | write_report | 최종 디렉터리 존재 | FileExistsError, 기존 파일 불변 |
| 24 | write_report | rename 직전 예외(monkeypatch os.rename) | 최종 디렉터리 미생성 |
| 25 | run_evaluation 6그룹 | 모든 가짜 주입, groups 전부 | summary.groups 키 6개, measurement_mode·entity_normalization(E/F만 true)·iteration_budget(E single/F iterative)·notes 존재, schema_version 1 |
| 26 | run_evaluation | 모델 로드 순서 | loader 호출 [None, adapter] 정확히 2회(QWEN_FT·E·F가 어댑터 모델 공유), release_model이 베이스에 1회 |
| 27 | run_evaluation | judge 비용 분리 | groups.A.cost_usd에 채점 호출 미포함, judge_cost_usd 별도 합 |
| 28 | run_evaluation | 3번째 LLM 호출에서 CostCapExceeded | 예외 전파, 최종 리포트 디렉터리 없음 |
| 29 | run_evaluation | QWEN_FT generate 연속 5회 예외 | 그룹 중단, 리포트 없음 |
| 30 | run_evaluation | vram_probe=None | peak_vram_mb.inference 값 null |
| 31 | cmd_eval 사전 검사 | groups=QWEN_FT, 어댑터·train-run-id 없음 | exit 2, LLM 호출 0, GPU 락 미획득 |
| 32 | cmd_eval 사전 검사 | `.tmp` 잔존 | exit 2 |
| 33 | GPU 락 | groups=A만 / groups=E 포함(락 함수 monkeypatch) | 락 미호출 / 첫 LLM 호출 전에 락 호출 |
| 34 | 결정성 | 같은 입력 2회 실행(시간 함수 고정) | per_question.csv 동일(latency 열 제외) |

`@pytest.mark.gpu`(기본 제외, 선택): `test_eval_qwen_base_real` — 실제 13 로더로 QWEN_BASE 2문항, peak_vram_mb 값 존재. OpenAI 호출 없음(QWEN_BASE만).

실행: `pytest tests/test_evaluation.py -q` → PASS, `pytest -q` 전체 재통과.

## ② HITL (사용자 확인 — 실제 실행은 22에서)
비용·GPU가 드는 실제 평가는 22 smoke에서 처음 수행한다. 이 작업에서는 비용 없는 확인만 한다.

| 단계 | 명령 | 확인 | 기대 |
|---|---|---|---|
| 1 | `footmemo eval --help` | 인자 | groups/adapter/train-run-id/run-id/limit/config |
| 2 | Memory 서버 기동 상태에서 `footmemo eval --groups QWEN_BASE --limit 2` | 락 | 즉시 종료 + 소유 PID, API 비용 0 |
| 3 | Memory 서버 중지 후 `footmemo eval --groups QWEN_BASE --limit 3` (GPU만, OpenAI 0원 — 단, 채점이 gpt-4o-mini를 쓰므로 **채점 비용 소액 발생** → 실행 전 사용자 승인) | 리포트 | `reports/eval/<run_id>/summary.json` 생성, peak_vram_mb.inference.QWEN_BASE 실측값 |
| 4 | 관리자 `/admin/experiments` | 표시 | 3의 run이 보이고 다른 그룹 N/A |
| 5 | 실행 중 Ctrl+C | 원자성 | 최종 디렉터리 없음, `.tmp`만 존재 → 다음 실행이 `.tmp` 잔존으로 exit 2 → 사용자가 확인 후 삭제 |
