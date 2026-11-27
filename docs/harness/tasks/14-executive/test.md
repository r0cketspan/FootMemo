# 14-executive — 테스트 설계

## ① 단위테스트 (pytest, `tests/test_executive.py`)
- 테스트 파일 안 `ScriptedLLM`: `chat(**kw)`·`chat_json(**kw)` 호출(메서드명·kwargs)을 기록하고 응답 큐에서 하나씩 꺼낸다 — dict → `LLMResult(text=json.dumps(d), data=d, input_tokens=100, output_tokens=50, cost_usd=0.0001, usage_id=1, model="gpt-4o-mini", latency_ms=1, attempts=1)`, 문자열 → 같은 형식에 `data=None`(chat용), 예외 인스턴스 → raise. 큐가 비면 AssertionError.
- 실제 `configs/`(yaml·프롬프트)가 필요한 테스트는 fixture `configs_copy`: `shutil.copytree(repo_root/"configs", isolated_root/"configs")` 후 사용(02 conftest의 격리 루트에는 configs가 없음, 원본은 읽기만).
- Memory는 `FakeMemoryClient`(src 제공). 시간은 `FakeClock`(호출마다 지정 증가, `advance(sec)`); FakeMemoryClient의 `sleep`을 `clock.advance`로 주입.
- 이름 목록 fixture: Argentina(team), France(team), Croatia(team), Lionel Messi(player), Kylian Mbappé(player), Luka Modrić(player), Didier Deschamps(manager), 동명이인 `Ronaldo`(player P-1, P-2).
- 기본 설정: 실제 `configs/executive.yaml` 로드 후 필요한 값만 `dataclasses.replace`.

### 스냅
| # | 대상 | 입력/조건 | 기대 |
|---|---|---|---|
| 1 | `snap("Lionel Messi","player")` | — | matched, score 100 |
| 2 | `snap("lionel messi")` / `snap("Luka Modric")` | — | matched, canonical 원표기(`Luka Modrić`) |
| 3 | `snap("Kylian Mbape","player")`(오타) | — | matched `Kylian Mbappé`, score ≥ threshold |
| 4 | `snap("Brazil","team")`(목록에 없음) | — | matched False, candidates 기록 |
| 5 | `snap("Ronaldo")` | — | matched, `entity_ids == ("P-1","P-2")` |
| 6 | `snap("")` | — | matched False, score 0 |
| 7 | type_hint 필터 | `snap("France","player")` | 선수 목록에서만 검색 → 미매칭 |
| 8 | `apply_snaps` | 질의 `"kylian mbape의 2022년 골 수는?"` + 3번 결과 | `"Kylian Mbappé의 2022년 골 수는?"` |
| 9 | `load_entity_names` | `entities` 키 없음 / 항목 `name` 누락 | `ValueError`; 정상 06 형식(`{"schema_version":1,"dataset_version":…,"entities":[…]}`)은 로드 |

### HttpMemoryClient (httpx `MockTransport`, 네트워크 없음)
| # | 응답 | 기대 |
|---|---|---|
| 10 | 200 `{"answer":"Argentina","model_version":"v"}` | `MemoryQueryResponse` |
| 11 | `httpx.ConnectError` | `MemoryUnavailable("connect_error")` |
| 12 | `httpx.ReadTimeout` | `MemoryUnavailable("timeout")` |
| 13 | 500 `{"detail":"cuda_oom"}` | `MemoryUnavailable("http_500")` |
| 14 | 200 `{"foo":1}` | `MemoryUnavailable("bad_response")` |
| 15 | health 200 ok / ConnectError | True / False(예외 없음) |
| 16 | 요청 본문 | JSON `{"question": …}`, 경로 `/api/v1/memory/query`, timeout 전달 |

### Executive 루프 — 정상·모드
| # | 시나리오 | 입력/조건 | 기대 |
|---|---|---|---|
| 17 | F 정상: plan(`entities:[France…]`, `sub_queries:["2018년 FIFA 남자 월드컵 우승국은?"]`) → Memory "France" → judge(`sufficient:false, next:["France의 2022년 월드컵 최종 성적은?"]`) → Memory "준우승" → judge(sufficient true) → synth "프랑스는 2018년 우승, 2022년 준우승했습니다." | — | status answered, memory_calls 2, iterations 2, trace kinds 순서 `entity_plan, entity_snap, sub_query, memory_answer, judge, sub_query, memory_answer, judge, final`, step_no 1..9 연속 |
| 18 | E(single) 같은 plan에 sub_queries 2개 | — | Memory 호출 1회(첫 질의만), judge 호출 없음(LLM 호출 = plan + synth 2회), iterations 1 |
| 19 | 하위 질의 상한 | plan sub_queries 5개, max_sub_queries_per_round 3 | 1라운드 Memory 3회 |
| 20 | 중복 질의 | judge next가 이미 물은 질의(공백만 다름) | 재호출 없음 |
| 21 | 엔티티 미매칭 trace | plan entities `[{"name":"Brazil","type":"team"}]` | `entity_snap.payload.unmatched == ["Brazil"]`, 질의는 원문 그대로 Memory로 전달, status answered |
| 22 | snapper None | — | `entity_snap.payload.skipped == True` |
| 23 | 토큰·비용 합계 | 17 시나리오 | input_tokens = 100×LLM 호출 수, cost 합 일치, `executive_model`, `prompt_version="v1"`, `memory_model_version="fake-memory"` |
| 24 | purpose | 모든 LLM 호출 | `purpose == "executive"`, plan/judge는 `chat_json`(schema_name `executive_plan`/`executive_judge`), synth는 `chat`, 모두 `deadline` 전달 |

### Executive 루프 — **uncertain 6사유 재현**
| # | 사유 | 재현 | 기대 |
|---|---|---|---|
| 25 | memory_unavailable | `FakeMemoryClient(fail="connect_error")` | status uncertain, 사유 memory_unavailable, answer == 고정 문구, trace 마지막 `error`{stage:"memory"}, synth 호출 없음 |
| 26 | timeout | FakeClock: plan 후 `advance(59)` (Memory delay 59s) → 다음 호출 전 remaining < 2 | uncertain(timeout), 그 시점까지 trace 보존 |
| 27 | timeout(LLM) | judge 호출 시 clock을 마감 1초 전으로 옮긴 뒤 `LLMCallError` | uncertain(timeout) |
| 28 | iteration_limit | judge 3회 모두 sufficient false + next 존재 | iterations 3, memory_calls 3, synth 호출됨(limit_note 포함), uncertain(iteration_limit), answer = synth 결과(고정 문구 아님) |
| 29 | cost_cap | plan에서 `CostCapExceeded` | uncertain(cost_cap), Memory 호출 0 |
| 30 | cost_cap(중간) | synth에서 `CostCapExceeded` | uncertain(cost_cap), 이전 trace 유지 |
| 31 | openai_error | 마감 여유가 충분한 상태에서 plan이 `LLMCallError` | uncertain(openai_error) |
| 32 | executive_parse_error | plan이 `LLMResponseFormatError(result=…text="not json")` 2회 | LLM 호출 2회(재요청 메시지에 원문 포함), uncertain(executive_parse_error) |
| 33 | 파싱 1회 실패 후 성공 | plan `{"entities":[],"sub_queries":[]}`(내용 위반) → 정상 dict | answered, trace `entity_plan.payload.raw_retry == True` |
| 34 | judge 파싱 2회 실패 | — | uncertain(executive_parse_error) |
| 35 | judge next 빈 배열 + sufficient false | 1라운드 | 종합 후 uncertain(iteration_limit) (6절 해석) |
| 36 | 예상 밖 예외 | Memory fake가 `ZeroDivisionError` | `run()`에서 예외 전파(사유로 삼키지 않음) |

### 파서·설정
| # | 대상 | 기대 |
|---|---|---|
| 37 | `parse_plan` | sub_queries 빈 배열/entities 타입 오류 → `PlanParseError` |
| 38 | `parse_judge` | sufficient 누락 → `PlanParseError` |
| 39 | `ExecutiveConfig.from_dict` | 모르는 키 → `ValueError` |
| 40 | `load_executive_prompts("v1")` | 4개 섹션 |

## ② HITL
전제: 06 `entity_names.json` 존재. OpenAI 실호출은 15·22 단계에서(이 작업 자체는 단위테스트로 완료).

| 단계 | 행동 | 확인 포인트 | 기대 |
|---|---|---|---|
| 1 | `python -c "from footmemo.entities.snap import *; ..."`로 실제 이름 목록에서 `snap("Mbappe")`, `snap("Korea")`, `snap("Son Heung-min")` 등 10개 시도 | 점수 분포 | 임계값 88에서 오매칭(다른 사람으로 스냅)이 있는지 기록 → U-11 결과로 임계값 조정 제안 |
| 2 | 이름 목록의 중복 이름 수 확인(06이 기록한 값과 대조) | 동명이인 | `entity_ids` 2개 이상 사례 확인 |
| 3 | (15 이후, 키 기입 후) 웹에서 질문 `2018년 월드컵 우승국은 다음 월드컵에서 어떤 성적을 기록했나?` | trace | 하위 질의 2개 이상, 고유명사 영문, 최종 답 한국어 |
| 4 | Memory 서버 중지 상태에서 같은 질문 | 사유 | `uncertain(memory_unavailable)` + 고정 문구 |
