# 09-sql-qa — 테스트 설계

## ① 단위테스트 (pytest, `tests/test_sql_qa.py`)
- 기본: 06의 `tests/fixtures/raw_mini/*.csv`로 `build_canonical(csv_dir=…, out_path=tmp, source_meta=…)`(06 4장)을 세션 fixture로 한 번 실행해 실제 Canonical·`entity_names.json`을 만든다 → 06 스키마·08 RESOLVERS와 실물로 정합. 02 conftest `isolated_root`로 경로 격리.
- 테스트 그룹: 08 `build_test_set` + `write_test_set`(fixture Canonical, scale smoke)으로 `test_groups_smoke.json` 생성 후 `load_test_groups`.
- 값 단언은 fixture 내용에 의존하지 않게 **RESOLVERS 결과를 기대값으로** 쓴다(하드코딩 최소화). 오답 주입은 기대값에서 다른 팀 이름으로 바꿔 만든다.
- `configs_copy` fixture(`repo_root/configs` → 격리 루트 복사)로 `qa_generation.yaml` 제공.

| # | 대상 | 입력 | 기대 |
|---|---|---|---|
| 1 | `resolve_answers` 08 key | `tournament.winner`, fixture 첫 대회 year | `RESOLVERS` 결과와 동일 |
| 2 | `resolve_answers` 09 key | `tournament.finalists{year}` | `sorted(winner ∪ runner_up)` |
| 3 | `resolve_answers` 없는 key | `"foo.bar"` | `KeyError` |
| 4 | `resolve_relation` | `team.result{year, team_id}` | group_id == `make_group_id(...)`, source_ids == `["team:WC-{y}:{team_id}"]`, allowed_names ∋ team_name |
| 5 | `find_entity_mentions` | `"Brazil의 성적과 <fixture 선수명>의 골"`(Brazil 미등록 가정 시 index에서 제거) | 선수명만 |
| 6 | `find_entity_mentions` 악센트 | 악센트 제거·소문자 버전 이름 | 원표기 반환 |
| 7 | `verify_qa` 정답 | Q_TOURNAMENT_WINNER 생성 QA | ok |
| 8 | `verify_qa` **오답 주입** | 7의 answer를 runner_up 이름으로 교체 | `missing_atom:<winner>`, `foreign_name:<runner_up>` |
| 9 | `verify_qa` 연도 오류 | 질문 연도를 다른 대회 연도로 | `foreign_year:<y>` |
| 10 | `verify_qa` 숫자 경계 | Q_PLAYER_GOALS 답 `"1{n}골"` | `missing_atom:<n>` |
| 11 | `verify_qa` 라벨 경계 | team.result 정답 `우승`인데 답 `준우승입니다.` | `missing_atom:우승` |
| 12 | `verify_qa` 예/아니오 | compare 정답 `예`, 답 `아니오, …` | `missing_atom:예` |
| 13 | `verify_qa` 범위 밖 | `out_of_scope.tournament.winner{1998}`, 답 `Brazil입니다.` | `not_refusal` |
| 14 | `verify_qa` 범위 밖 연도 오류 | 같은 relation, year = fixture 대회 연도 | `in_scope_year` |
| 15 | `verify_qa` 결합형 | Q_WINNER_VS_RUNNER_UP 생성 QA | ok; hop 하나의 이름 삭제 시 `missing_atom` |
| 16 | `type_targets` | `(100, 08 기본 weights)` | `{single:35, consolidation:25, inverse:15, multi_hop:20, out_of_scope:5}` |
| 17 | `type_targets` | `(7, 같은 weights)` | 합 7, 결정적 |
| 18 | `build_sql_qa` | total=20 | accepted 전부 `verified=True`, 6필드 + `group_id, relation_key, subject, hops, answers` 존재, rejected 0 |
| 19 | `build_sql_qa` **테스트 차단** | 08 test_groups 사용 | accepted 어떤 행도 `is_blocked` 아님; 테스트와 같은 relation+subject 후보는 excluded `test_blocked` |
| 20 | `build_sql_qa` hop 집합 차단 | 테스트 `blocked_hop_sets`에 Q_WINNER_VS_RUNNER_UP의 hop 집합을 넣은 TestGroups | 그 QA excluded |
| 21 | **08 키 정합** | accepted 중 08 어휘 relation의 행 | `group_id == make_group_id(relation_key, subject)`이고 08 테스트 항목과 같은 relation+subject면 group_id가 08 값과 동일 |
| 22 | 유형 비중 | weights `{single:1.0, 나머지 0}` | 전부 single |
| 23 | 부족분 | total=10000 | shortfall>0, 예외 없음 |
| 24 | 결정성 | 같은 입력 2회 | accepted 동일(id·순서) |
| 25 | `write_outputs` | 격리 루트 | 3개 jsonl + run_meta, `atomic_write_jsonl` 사용 |
| 26 | `run_sql_stage` 입력 누락 | test_groups 없음 | 반환 2, 출력 없음 |

## ② HITL
전제: 06 `build-canonical`, 08 `define-tests` 완료.

| 단계 | 명령/행동 | 확인 | 기대 |
|---|---|---|---|
| 1 | `python -m footmemo.synthesis.sql_qa --scale smoke` | 요약 | 유형별 목표/실제/부족, `rejected=0`, 종료 0 |
| 2 | `wc -l data/reflection_qa/sql_qa*.jsonl` | 줄 수 | `sql_qa.jsonl` ≈ 150, rejected 0줄 |
| 3 | `shuf -n 10 data/reflection_qa/sql_qa.jsonl` | 표현 | 한국어 + 영문 고유명사, 독립 질문 |
| 4 | 3건을 `sqlite3 'file:data/processed/canonical.sqlite?mode=ro'`로 대조 | 사실 | 일치 |
| 5 | `head data/reflection_qa/sql_qa.excluded.jsonl` | 차단 | `test_blocked` 행의 relation+subject가 `data/splits/test_smoke.jsonl`에 존재 |
| 6 | 재실행 후 `sha256sum` 비교 | 결정성 | 동일 |
