# 16-verification — 테스트 설계

## ① 단위테스트 (pytest, `tests/test_verification.py`)
- DB: `make_engine(f"sqlite:///{tmp_path}/app.db")` + `Base.metadata.create_all` + `make_session_factory`(03). 세션 팩토리를 함수 인자로 주입. 02 conftest `isolated_root`로 경로·env 격리.
- LLM: 테스트 파일 안 `ScriptedLLM`(14와 동일 방식 — `chat_json` 응답은 dict → `LLMResult(data=dict…)`).
- 근거: 06 `raw_mini` fixture로 `build_canonical`(entity_names 포함), 07 `build_documents`로 `data/documents/`(index.json 포함) 생성 — 09 test와 같은 세션 fixture 방식. 아래 예시 이름(Argentina 등)은 fixture에 있는 실제 이름·연도로 바꿔 쓰고, 기대값은 `resolve_relation` 결과로 계산.
- OpenAI·GPU·네트워크 없음.
- 실제 `configs/`(yaml·프롬프트)가 필요한 테스트는 fixture `configs_copy`: `shutil.copytree(repo_root/"configs", isolated_root/"configs")` 후 사용(02 conftest의 격리 루트에는 configs가 없음, 원본은 읽기만).

### 근거 검색
| # | 대상 | 입력/조건 | 기대 |
|---|---|---|---|
| 1 | question `{y}년 FIFA 월드컵 우승국은?`, answer `{winner}가 우승했습니다.`, trace 없음 | — | entities ∋ winner, years `[y]`, facts에 `tournament.winner{year:y}`(answers == RESOLVERS 값)와 `team.result{year:y, team_id}` 포함, documents에 `tournament:WC-{y}`·`team:WC-{y}:{team_id}`(index.json에 있는 것만) |
| 2 | trace `entity_snap` matched 선수 이름 + 질문에 연도 없음 | — | entities ∋ 선수, `player.goals_in_tournament` 사실이 출전 대회 연도들로 확장, `max_facts` 이하, documents ∋ `player:{id}` |
| 3 | `max_docs=1`, `max_chars=10` | — | 문서 1개, excerpt 길이 ≤10 |
| 4 | 엔티티·연도 없음 | — | `is_empty()` True, 예외 없음 |
| 5 | 결정성 | 같은 입력 2회 | `to_json()` 동일 |
| 6 | `to_json` 형식 | — | 5절 키(`entities, years, documents[document_id,entity_type,chars], facts[relation_key,subject,group_id,answers,source_ids]`), 문서 본문 미포함 |

### 판정 파싱
| # | 입력 data | 기대 |
|---|---|---|
| 7 | `{"label":"정답","rationale":"r","evidence_refs":["fact:x"]}` | `("correct","r",["fact:x"])` |
| 8 | `오답`/`근거없음`/`부분정답` | `incorrect`/`unsupported`/`partial` (**4종 전부**) |
| 9 | `"근거 없음"`, `" 정답 "` | `unsupported`, `correct` |
| 10 | 코드 그대로 `"partial"` | `partial` |
| 11 | label `"애매함"` / rationale 빈 문자열 / evidence_refs가 문자열 | 각 `VerifierParseError` (JSON 불가는 04 `LLMResponseFormatError` 경로 — 19번) |
| 12 | evidence_refs에 `"http://x"` 섞임 | `doc:`·`fact:` 형식만 남음 |
| 13 | `verify_answer` 호출 인자 | purpose `verify`, `chat_json`·`schema_name="verdict"`·`json_schema == VERDICT_SCHEMA`, `ref_type="chat_log"`, `ref_id=str(id)`, user 메시지에 `fact:<group_id>`·document_id 포함 |

### runner
| # | 시나리오 | 입력/조건 | 기대 |
|---|---|---|---|
| 14 | `enqueue` answered chat | — | True, 행 status pending; 두 번째 호출도 행 1개 |
| 15 | `enqueue` uncertain(memory_unavailable) | — | False, 행 없음 |
| 16 | `enqueue` uncertain(iteration_limit) | — | True |
| 17 | **pending→done** | LLM 응답 정답 JSON | 반환 `done`, ai_label `correct`, ai_rationale, evidence JSON, ai_prompt_version `v1`, ai_verified_at 설정, error None |
| 18 | **failed: OpenAI** | `LLMCallError` | `failed`, error `openai_error: …`, ai_label None |
| 19 | failed: 파싱 | `LLMResponseFormatError` 또는 `{"label":"애매함",…}` | `failed`, error `parse_error: …` |
| 20 | failed: 캡 | `CostCapExceeded` | `failed`, error `cost_cap` |
| 21 | failed: 근거 예외 | `collect_evidence`가 RuntimeError(monkeypatch) | `failed`, error `evidence: …`, LLM 호출 0 |
| 22 | 예외 비전파 | 세션 팩토리 자체가 예외 | `run_verification`이 예외를 던지지 않음(반환 `failed` 또는 로그) |
| 23 | done 재실행 | 17 후 다시 run | LLM 호출 0, `done` |
| 24 | **관리자 라벨 보존** | 행에 admin_label `incorrect`, admin_note 설정 후 run(failed였던 것) | 성공 후 admin_label·admin_note·admin_user_id·reviewed_at 불변 |
| 25 | 동시 완료 방지 | run 도중(LLM 호출 시점 콜백에서) 다른 세션이 status done으로 커밋 | 나중 결과가 덮어쓰지 않음 |
| 26 | `select_pending` | chat 5개: 행 없음(answered) / pending / failed / done / uncertain(memory_unavailable, 행 없음) | 앞 3개 id만, 오름차순 |
| 27 | **CLI 재실행** | 18의 failed 상태에서 `verify_pending()` + 정상 LLM | `{"done":1,...}`, 행 done |
| 28 | `verify_pending` 캡 중단 | 첫 건 cost_cap | 다음 건 미실행, `cmd_verify` 반환 4 |
| 29 | `cmd_verify --chat-id` | done인 id | 반환 0, LLM 호출 0 |

### 채팅 경로 무영향 (15 앱 사용)
| # | 시나리오 | 입력/조건 | 기대 |
|---|---|---|---|
| 30 | `POST /api/v1/chat` 정상 + 검증 LLM 정상 | — | 응답 200(15와 동일 계약), 응답 후 DB verification done(TestClient는 BackgroundTasks를 응답 후 동기 실행) |
| 31 | **검증 실패해도 채팅 정상** | 검증 LLM이 `LLMCallError` | 채팅 응답 200·본문 동일, verification `failed` |
| 32 | enqueue 예외 | `enqueue`를 RuntimeError로 monkeypatch | 채팅 응답 200, verification 행 없음, 이후 `select_pending`에 그 chat 포함 |
| 33 | uncertain 채팅 | Memory 다운 | 응답 200, verification 행 없음, 검증 LLM 호출 0 |

## ② HITL
전제: 15 HITL 환경(API·Memory·키), 06·07 산출물 존재.

| 단계 | 명령/행동 | 확인 포인트 | 기대 |
|---|---|---|---|
| 1 | 채팅 1회(curl, 15 HITL 3) | 몇 초 후 `sqlite3 data/app/app.db "select chat_log_id,status,ai_label,error from verifications order by id desc limit 3;"` | 새 행 `done` + 라벨 4종 중 하나(또는 `failed` + error) |
| 2 | `select evidence from verifications where chat_log_id=<id>;` | 근거 | entities·facts에 질문 관련 사실(예: relation_key `tournament.winner`, subject `{"year":2022}`) |
| 3 | 채팅 응답 직후 API 프로세스를 Ctrl+C로 중지(검증 완료 전) → `select status from verifications order by id desc limit 1;` | 유실 재현 | `pending` 잔존(타이밍상 이미 `done`이면 '재현 안 됨'으로 기록, 억지로 만들지 않음). `.env`·원본 DB를 수동 조작하지 않음 |
| 4 | `footmemo verify --pending` | 재실행 | failed/pending이 done으로, 종료 코드 0 |
| 5 | `footmemo cost report` | 사용처 | `verify` 사용처 비용 증가 |
| 6 | Memory 다운 상태 채팅 | 비대상 | verifications 행 생기지 않음 |
