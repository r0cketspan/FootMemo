# 10-generator-qa — 테스트 설계

## ① 단위테스트 (pytest, `tests/test_generator.py`)
- OpenAI 호출 없음. 테스트 파일 안에 `FakeLLM`을 둔다: `chat_json(*, purpose, messages, json_schema, schema_name, **kw)` 호출을 리스트에 기록하고, 응답 큐(또는 `ref_id`=job_id 매핑)에서 dict를 꺼내 `LLMResult(text=json.dumps(d), data=d, input_tokens=100, output_tokens=50, cost_usd=0.0001, usage_id=1, model="fake", latency_ms=1, attempts=1)` 반환. 큐 항목이 예외 인스턴스면 raise(`LLMResponseFormatError(result=…)`, `LLMCallError`, `CostCapExceeded`).
- 경로는 02 conftest `isolated_root`(autouse)가 격리.
- 실제 `configs/`(yaml·프롬프트)가 필요한 테스트는 fixture `configs_copy`: `shutil.copytree(repo_root/"configs", isolated_root/"configs")` 후 사용(02 conftest의 격리 루트에는 configs가 없음, 원본은 읽기만).
- Canonical·이름 목록·테스트 그룹은 09 test와 같은 방식: 06 `raw_mini` fixture로 `build_canonical`, 08 `build_test_set`/`write_test_set` → `load_test_groups`. 문서는 07 `build_documents`(fixture Canonical) 결과의 `index.json`. 아래 예시 이름(Argentina 등)은 fixture에 있는 실제 이름으로 바꿔 쓴다(fixture에 있으면 그대로).
- 프롬프트는 실제 `configs/prompts/generator/v1.md`를 로드(섹션 존재 검증 겸).

| # | 대상 | 입력 | 기대 |
|---|---|---|---|
| 1 | `load_prompts("v1")` | 실제 파일 | 5개 키(system, paraphrase, consolidation, entity_surfacing, cross_document) |
| 2 | `load_prompts` | `## paraphrase` 없는 tmp 파일 | `ValueError` |
| 3 | `plan_jobs` 결정성 | SQL QA 10건, seed 42 두 번 | 동일 job_id 리스트 |
| 4 | `plan_jobs` paraphrase | SQL QA 10건 | `para:<부모 group_id>` 작업 10개, n_items=2 |
| 4b | `flatten_kept` 계획 밖 제외 | results에 계획에 없는 job 1줄 추가 | 그 작업 항목 미포함 |
| 5 | `plan_jobs` 차단 제외 | TestGroups.blocked_hop_sets = {winner{y1}·runner_up{y2} hop group 집합} | 그 hop 집합의 `xdoc:` 작업 없음 |
| 6 | `plan_jobs` surfacing 고유성 | (2022, France, 8골) 유일 / 같은 팀·연도·골수 2명 추가 | 유일한 쪽만 `surf:` 작업 |
| 7 | `validate_items` | `{"items":[{"question":"q","answer":"a"}]}` | 1항목 |
| 8 | `validate_items` 내용 | `{"items":[]}`, `{"items":[{"question":"  ","answer":"a"}]}` | 각 `GenOutputError` |
| 9 | `validate_items` 초과 | n_items=2에 3항목 | 2항목 |
| 10 | `check_item` 정상 변형 | 부모 `Argentina의 2022년 월드컵 최종 성적은?`, 변형 `2022년 대회에서 Argentina는 어떤 성적을 거뒀나?` | 사유 `[]`, `verified=True`, group_id=부모, answer=부모 answer |
| 11 | `check_item` **영문 고유명사 누락** | 변형 `2022년 아르헨티나의 최종 성적은?` | `missing_name:Argentina` 포함 → 폐기 |
| 12 | `check_item` 지시어 | `그 대회에서 Argentina의 성적은?` | `referential` |
| 13 | `check_item` 부모와 동일 | 공백만 다른 질문 | `same_as_parent` |
| 14 | `check_item` 관계형 오답 | cross_document(winner{y1}, runner_up{y2}) 답에서 winner 이름을 다른 팀으로 교체 | `missing_atom:<winner>` 포함 |
| 15 | `check_item` 관계형 그룹 | 정상 consolidation 항목 | `relation_key == "compose.consolidation"`, `group_id == make_group_id("compose.consolidation:"+"+".join(sorted(hop gids)), {})`, `hops` 08 형식, qa_type `consolidation` |
| 15b | 변형 상속 | 정상 paraphrase 항목 | `relation_key`·`subject`·`group_id`·`hops`·`answers` == 부모 |
| 15c | 테스트 차단 | 부모 group_id를 TestGroups.group_ids에 넣음 | `test_blocked` |
| 16 | `check_item` 연도 오류 | 관계형 답에 `2014년` 삽입 | `foreign_year:2014` |
| 17 | `run_jobs` 정상 흐름 | 작업 3개, FakeLLM 정상 응답 | results 3줄(status ok), FakeLLM 호출 3회, purpose 모두 `qa_gen`, `json_schema == ITEMS_SCHEMA`, `ref_id == job_id` |
| 18 | `run_jobs` **재개 시 중복 호출 없음** | 17 이후 같은 작업으로 다시 `load_done_job_ids`+`run_jobs` | FakeLLM 추가 호출 0 |
| 19 | 깨진 마지막 줄 | results 마지막 줄을 절반 잘라 저장 후 재실행 | 그 작업 1개만 재호출 |
| 20 | `run_jobs` invalid | `LLMResponseFormatError` 또는 `{"items":[]}` | status `invalid` 기록, 재실행 시 호출 안 함; `retry_invalid=True`면 재호출하고 마지막 줄이 우선 |
| 21 | `run_jobs` API 오류 | 2번째 작업에서 `LLMCallError` | 그 작업 미기록, 나머지 진행 |
| 22 | `run_jobs` 연속 오류 중단 | max_consecutive_errors=2, 연속 2회 오류 | `StopReason.api_errors`, 이후 호출 없음 |
| 23 | `run_jobs` 하드캡 | 1번째 성공, 2번째 `CostCapExceeded` | 즉시 중단, results 1줄 보존, `StopReason.cost_cap` |
| 24 | `flatten_kept` | 같은 job_id 2줄(invalid 후 ok) | 마지막 줄의 kept만, id 정렬 |
| 25 | 출력 스키마 | flatten 결과 각 행 | 09 형식 6필드 + `origin="generator"`, `gen_kind`, `parent_ids`, `relation_key`, `subject`, `hops`, `answers`, `group_id`, `prompt_version` |
| 26 | `render_messages` | source_ids 2개가 index.json에 존재 | `$doc_excerpts`에 문서 ≤2개, 각 ≤1500자; JSON 중괄호가 있는 프롬프트도 치환 오류 없음 |
| 27 | `run(--dry-run)` | 격리 루트, FakeLLM 주입, token_counter·pricing 실제(`estimate_input_tokens`는 tiktoken 다운로드가 필요할 수 있어 monkeypatch로 `len(str)//4` 대체) | 호출 0회, 파일 미생성, 종료 코드 0 |
| 28 | `run(--stage generator)` | sql_qa.jsonl 없음 | 반환 2 |
| 29 | import 규칙 | `generator.py` 소스 | `import openai` 없음(02 AST 테스트가 강제 — 여기서는 생략 가능) |

## ② HITL
전제: 09 완료(`sql_qa.jsonl`), 07 문서 생성, **실호출은 22에서만**(이 작업 단계에서는 dry-run까지).

| 단계 | 명령/행동 | 확인 포인트 | 기대 결과 |
|---|---|---|---|
| 1 | `footmemo gen-qa --stage generator --scale smoke --dry-run` | 작업 수(kind별), 예상 토큰·비용 | 호출 0, 예상 비용이 $1 미만 수준(값은 실측 아님, 단가 설정값 기반) |
| 2 | `ls data/reflection_qa/` | dry-run 부작용 | 새 파일 없음 |
| 3 | `configs/prompts/generator/v1.md` 열람 | 규칙(영문 고유명사 유지·독립 질문·JSON만) | 5개 섹션 존재 |
| 4 | (22에서) `footmemo gen-qa --stage generator --scale smoke` 실행 중 Ctrl+C → 재실행 | 재개 | 재실행 로그의 "건너뜀 N" = 중단 전 완료 작업 수, `footmemo cost report`의 qa_gen 증가분이 중복 없이 자연스러움 |
| 5 | (22에서) `shuf -n 10 data/reflection_qa/generator_qa.jsonl` | 표현 다양성, 영문 고유명사 유지 | 한국어 본문 + 영문 이름, 지시어 없음 |
| 6 | (22에서) `generator.run_meta.json` | 폐기 사유별 개수 | `missing_name`·`missing_atom` 비율 확인(높으면 프롬프트 v2 검토) |
