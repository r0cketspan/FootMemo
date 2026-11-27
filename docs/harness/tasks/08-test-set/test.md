# 08-test-set — 테스트 설계

프레임워크: pytest. 입력 = 06 fixture Canonical(`years=(2018,2022)`, 모듈 scope `canonical_conn`), 설정은 dict로 직접 주입(실제 yaml 로드는 별도 케이스). 네트워크·GPU 0.

## ① 단위테스트 (tests/test_test_set.py)

### 그룹 규약
| # | 입력 | 기대 |
|---|---|---|
| G1 | `canonical_subject({"year":2022,"team_id":"T-03"})` vs 키 순서 반대 | 둘 다 `{"team_id":"T-03","year":2022}` |
| G2 | `make_group_id("tournament.winner", {"year":2022})` | `"g_" + sha1("tournament.winner|{\"year\":2022}").hexdigest()[:16]` (테스트에서 hashlib로 직접 계산해 비교), 길이 18 |
| G3 | relation 다르면 | `make_group_id("tournament.runner_up", {"year":2022}) != G2` |
| G4 | 허용 외 키/값 | `{"name":"x"}`, `{"year":2022.0}` | ValueError |
| G5 | is_blocked | groups(group_ids={a}, blocked_hop_sets={{h1,h2}}) → `is_blocked(g, a)` True; `is_blocked(g, z, [h2,h1])` True; `is_blocked(g, z, [h1])` False; `is_blocked(g, z)` False |

### 설정
| # | 케이스 | 기대 |
|---|---|---|
| C1 | 실제 파일 | `load_qa_config(repo_root/"configs/qa_generation.yaml")` → scale `smoke`, seed 42, sizes.smoke.test 60, qa_type_weights 합 1.0, test_set.type_weights 4키 |
| C2 | 합 오류 | type_weights single 0.5로 변경한 tmp yaml | ConfigError |
| C3 | scale 오류 | `scale: medium` | ConfigError |

### 배분·선택
| # | 입력 | 기대 |
|---|---|---|
| A1 | `allocate(60, {single:.35, obscure:.25, multi_hop:.30, out_of_scope:.10})` | `{single:21, obscure:15, multi_hop:18, out_of_scope:6}` |
| A2 | `allocate(10, 같은 weights)` | 합 10; floor = 3,2,3,1 (=9) → 남은 1은 소수부 최대 type. 기대 `{single:4, obscure:2, multi_hop:3, out_of_scope:1}` (소수부 .5 single, .5 obscure 동률 → TEST_TYPES 순서로 single) |
| A3 | `allocate(500, 같은)` | `{175,125,150,50}` |
| A4 | 부족 | candidates single 2개, quota 5 | 2개 선택, report shortfall single 3 |

### fixture 생성 결과(`build_test_set(conn, scale="smoke", cfg=…)`, sizes.smoke.test=60)
| # | 확인 | 기대 |
|---|---|---|
| F1 | 스키마 | 모든 항목 키 집합 == spec 5장 키 집합; `id` `test_smoke_0001`부터 연속; `group_id` 전체 유일 |
| F2 | qa_type 매핑 | obscure 항목의 qa_type == `single`, 나머지 qa_type == test_type |
| F3 | 정답이 SQL 결과와 일치 | 모든 answerable 항목 `verify_item(conn, item) is True` |
| F4 | 대표 항목 | S_TOURNAMENT_WINNER{2022} answer `Argentina`; S_TOURNAMENT_HOST{2018} answers `["Russia"]`; S_PLAYER_GOALS{2022,P-F2} answer `"2"`; S_AWARD_WINNER{2022,A-4} `Kylian Mbappé` — 후보 목록(`enumerate_candidates`)에 존재 확인 |
| F5 | 다단계 | M_WINNER_NEXT_RESULT{2018} → `준우승`(France 2022), hops 2개(`tournament.winner{2018}`, `team.result{2022,T-30}`), hop group_id 각각 make_group_id 결과; M_WINNER_VS_RUNNER_UP{2018,2022} → `예`; M_GOLDEN_BALL_TEAM_RESULT{2018} → `준우승`(P-C2 Croatia); M_TEAM_MANAGER_COUNTRY{2022,T-44} → fixture 감독 국적 `Japan` |
| F6 | obscure 등록만 | O_PLAYER_APPEARANCES 후보에 {2022, P-J4} 존재, answer `"0"`; O_PLAYER_TEAM{2022,P-J4} → `Japan` |
| F7 | 동명이인 제외 | 어떤 후보의 subject에도 `P-A3`, `P-J3` 없음 |
| F8 | 범위 밖 | out_of_scope 항목: `answerable False`, `answer "알 수 없음"`, `answers []`, `source_ids []`, oos_kind ∈ {pre_2002, post_2022, womens}; pre_2002·post_2022 항목 year ∉ [2002, 2022], womens 항목 year ∈ WOMENS_YEARS |
| F9 | 고유명사 영문 | 모든 question에 한글 고유명사 사전(`아르헨티나`,`프랑스`,`크로아티아`,`일본`,`메시`,`음바페`) 미포함, 팀 질문은 `Argentina` 등 영문 포함 |
| F10 | shortfall 기록 | O_GROUP_MATCH_WINNER 후보 0(fixture에 조별리그 경기 없음) → report `candidates_by_type`·`shortfall`에 반영, 예외 없음 |
| F11 | source_ids 규약 | 각 source_id가 06 `document_id` 형식 정규식 `^(tournament|team|player|match|manager|award):` 및 team은 `team:WC-\d{4}:T-` |
| F12 | 결정성 | 두 번 build → 항목 리스트 동일(직렬화 바이트 동일) |
| F13 | seed 영향 | seed 43 → 선택 순서/구성이 다를 수 있음(후보가 quota보다 많은 type에서 group_id 목록이 다름을 확인; 후보 ≤ quota인 type은 같음) |
| F14 | smoke ⊆ full | 같은 conn·seed로 test 10(smoke)·30(full) 설정 → smoke group_ids ⊆ full group_ids |

### 출력·덮어쓰기
| # | 케이스 | 기대 |
|---|---|---|
| W1 | 최초 기록 | `data/splits/test_smoke.jsonl`, `test_groups_smoke.json`, `test_smoke.jsonl.run_meta.json` 생성; groups `count` == 행 수, `group_ids` 정렬 |
| W2 | blocked_hop_sets | multi_hop 항목 수와 같은 개수(중복 hop 집합은 1개로), 각 원소가 그 항목 hops group_id 집합 |
| W3 | 동일 재실행 | 파일 mtime 불변, 로그 `변경 없음` |
| W4 | 다른 내용 + force 없음 | seed 변경 후 실행 → `TestSetExistsError`, 기존 파일 불변 |
| W5 | force | `.prev` 2개 생성(이전 내용), 새 파일 교체 |
| W6 | load_test_groups | W1 후 `load_test_groups("smoke")` → group_ids == jsonl group_id 집합; 없는 scale → FileNotFoundError(`define-tests`) |
| W7 | run_meta | `extra.selected_by_type` 합 == 행 수, `config_files[0].path == "configs/qa_generation.yaml"`(격리 루트에 복사한 경우) |
| W8 | CLI | Canonical 없는 격리 루트 `main(["define-tests"])` → 1; `parse_args(["define-tests","--scale","full","--force"])` 정상 |

## ② HITL (사용자 직접 실행, 06 이후)

### H1. smoke 테스트 셋 정의
```bash
.venv/bin/footmemo define-tests
wc -l data/splits/test_smoke.jsonl
.venv/bin/python -c "import json; r=json.load(open('data/splits/test_smoke.jsonl.run_meta.json')); print(r['extra']['selected_by_type'], r['extra']['shortfall'])"
```
- 기대: 60행, `{'single': 21, 'obscure': 15, 'multi_hop': 18, 'out_of_scope': 6}`, shortfall 비어 있음(부족하면 그대로 보고).

### H2. 정답 전수 재검증
```bash
.venv/bin/python - <<'PY'
from footmemo.canonical.db import connect_ro
from footmemo.common.io import read_jsonl
from footmemo.synthesis.test_set import verify_item
c = connect_ro(); items = read_jsonl("data/splits/test_smoke.jsonl")
bad = [i["id"] for i in items if i["answerable"] and not verify_item(c, i)]
print(len(items), "bad", bad)
PY
```
- 기대: `bad []`.

### H3. 눈으로 품질 확인(사용자 판단)
```bash
.venv/bin/python -c "import json; [print(d['test_type'], '|', d['question'], '→', d['answer']) for d in map(json.loads, open('data/splits/test_smoke.jsonl'))]" | head -60
```
- 확인 포인트: 질문이 자연스러운 한국어 + 영문 고유명사인지, 모호한 질문(동명이인, 복수 정답인데 단수형 질문)이 없는지, obscure가 실제로 덜 알려진 내용인지, 범위 밖 질문 정의(데이터셋 밖 = "알 수 없음")가 의도와 맞는지. 문제 있으면 템플릿 수정 → `--force` 재정의(이후 QA 생성 전이어야 함).

### H4. 재실행 결정성
```bash
sha256sum data/splits/test_smoke.jsonl; .venv/bin/footmemo define-tests; sha256sum data/splits/test_smoke.jsonl
```
- 기대: 해시 동일, `변경 없음`.
