# 06-canonical-etl — 테스트 설계

프레임워크: pytest. 네트워크 0. 입력 = `tests/fixtures/raw_mini/*.csv`(아래 1장), 출력 = 격리 루트(`get_paths()`).

## 1. fixture `tests/fixtures/raw_mini/` (14개 CSV, 값은 가공 — 실제 기록과 무관)
- **헤더 행은 05 취득본 `data/raw/worldcup/data-csv/<file>` 첫 줄을 그대로 복사**(컬럼 전체·순서 동일). 행 값은 아래 시나리오만 채우고 테스트에 쓰지 않는 컬럼은 원본 형식에 맞는 임의 값(`not applicable`, `0` 등).
- CSV 인용: 쉼표 포함 값(`"Korea, Japan"` 등)은 큰따옴표. 인코딩 UTF-8.

| CSV | 행(핵심 값만) |
|---|---|
| tournaments | WC-1998 `1998 FIFA Men's World Cup` 1998 host France winner France / WC-2018 `2018 FIFA Men's World Cup` host Russia winner France / WC-2019 `2019 FIFA Women's World Cup` 2019 / WC-2022 `2022 FIFA Men's World Cup` host Qatar winner Argentina |
| teams | T-03 Argentina ARG / T-30 France FRA / T-17 Croatia HRV / T-44 Japan JPN / T-11 Brazil BRA |
| qualified_teams | 2018: T-30 final, T-17 final / 2022: T-03 final, T-30 final, T-17 third-place match, T-44 round of 16 / 1998: T-11 final, T-30 final / 2019: T-30 group stage |
| tournament_standings | 2018: 1 T-30, 2 T-17 / 2022: 1 T-03, 2 T-30, 3 T-17 / 1998: 1 T-30, 2 T-11 |
| players | P-F1 Antoine Griezmann, P-F2 Kylian Mbappé, P-F3 Kingsley Coman, P-C1 Mario Mandžukić, P-C2 Ivan Perišić, P-C3 Nikola Vlašić, P-A1 Lionel Messi, P-A2 Paulo Dybala, **P-A3 Juan Pérez**, P-J1 Daizen Maeda, P-J2 Takumi Minamino, **P-J3 Juan Pérez**(동명이인), **P-J4 given_name=`not applicable` family_name=`Hulk`**, P-B9 Ronaldo Nazário(1998 전용) |
| managers | M-01 Lionel Scaloni(Argentina), M-02 Didier Deschamps(France), M-03 Zlatko Dalić(Croatia), M-04 Hajime Moriyasu(Japan), M-09 Mário Zagallo(Brazil, 1998 전용) |
| manager_appointments | 2018: T-30 M-02, T-17 M-03 / 2022: T-03 M-01, T-30 M-02, T-17 M-03, T-44 M-04 / 1998: T-11 M-09 |
| squads | 2018: T-30 {P-F1 #7, P-F2 #10}, T-17 {P-C1 #17, P-C2 #4} / 2022: T-03 {P-A1 #10, P-A2 #21, P-A3 #22}, T-30 {P-F2 #10, P-F3 #20}, T-17 {P-C2 #4, P-C3 #13}, T-44 {P-J1 #25, P-J2 #10, P-J3 #3, P-J4 #9} / 1998: T-11 {P-B9 #9} |
| matches | M-2018-64 final 2018-07-15 France(T-30) vs Croatia(T-17) 4–2, extra_time 0, penalty_shootout 0, home_team_win 1 / M-2022-64 final 2022-12-18 Argentina vs France 3–3, extra_time 1, penalty_shootout 1, penalties 4–2, home_team_win 1 / M-2022-50 round of 16 2022-12-05 Japan vs Croatia 1–1, extra_time 1, penalty_shootout 1, penalties 1–3, away_team_win 1 / M-1998-64 final Brazil vs France / M-2019-01 (여자) |
| goals | M-2018-64: G-1 team T-30, player P-C1, player_team T-17, own_goal 1, 18' / G-2 team T-30 P-F1 penalty 1, 38' / G-3 team T-17 P-C2, 28' — M-2022-64: G-4 T-03 P-A1 penalty 1, 23' / G-5 T-30 P-F2 penalty 1, 80' / G-6 T-30 P-F2, 81' — M-2022-50: G-7 T-44 P-J1, 43' / G-8 T-17 P-C2, 55' — M-1998-64: G-9 T-30 (1998) |
| penalty_kicks | M-2022-64: PK-1 T-30 P-F2 converted 1 / PK-2 T-03 P-A1 1 / PK-3 T-30 P-F3 0 / PK-4 T-03 P-A2 1 — M-2022-50: PK-5 T-44 P-J2 0 / PK-6 T-17 P-C3 1 |
| player_appearances | M-2018-64: P-F1, P-F2, P-C1, P-C2 starter / M-2022-64: P-A1, P-F2 starter, P-F3, P-A2 substitute / M-2022-50: P-J1, P-J2, P-C2, P-C3 starter (P-A3·P-J3·P-J4는 출전 없음 = 등록만) |
| awards | A-1 Golden Ball / A-4 Golden Boot / A-8 Best Young Player |
| award_winners | 2018 A-1 P-C2 T-17 / 2022 A-1 P-A1 T-03 / 2022 A-4 P-F2 T-30 |

fixture `source_meta = {"commit": "35a8667f518b07469182ae16d35574dd0e7a00fb", "repo_url": "https://github.com/jfjelstul/worldcup.git"}`. 기본 빌드 = `build_canonical(csv_dir=fixture, out_path=get_paths().canonical_db, source_meta=…)` (years 기본값; fixture에 없는 2002~2014는 "연도별 matches ≥ 1" 검증에 걸리므로 **기본 빌드 테스트는 `years=(2018, 2022)`로 호출**).

## 2. 단위테스트 (tests/test_canonical.py)

### 스키마 검사
| # | 케이스 | 기대 |
|---|---|---|
| S1 | fixture 정상 | `check_schema(fixture) == {}` |
| S2 | 컬럼 누락 | tmp에 fixture 복사 후 goals.csv 헤더에서 `own_goal` 제거 | `{"goals.csv": ["own_goal"]}` |
| S3 | 파일 누락 | squads.csv 삭제 | `{"squads.csv": ["<file missing>"]}` |
| S4 | 불일치 시 종료·이전 파일 유지 | 정상 빌드 1회 → canonical·entity_names sha256 기록 → S2 디렉터리로 빌드 | SchemaMismatchError(메시지에 `goals.csv: own_goal`), 두 파일 sha256 불변, processed 디렉터리에 tmp 없음 |
| S5 | 상수 정합 | `set(REQUIRED_COLUMNS) == set(fetch.REQUIRED_CSV_FILES)` | 참 |

### 빌드·정규화 (years=(2018,2022))
| # | 케이스 | 기대 |
|---|---|---|
| B1 | 필터 | tournaments = {WC-2018, WC-2022}; teams = {T-03,T-30,T-17,T-44}(T-11 제외); matches 3행(M-1998-64, M-2019-01 없음) |
| B2 | 선수·감독 필터 | players 13명(P-B9 제외), managers 4명(M-09 제외), awards 2개(A-8 제외) |
| B3 | full_name | P-J4 → `Hulk`, given_name NULL; P-A1 → `Lionel Messi` |
| B4 | 득점 유형 구분 | `goals` 8행; own_goal=1 1행(G-1, team T-30 ≠ player_team T-17); penalty=1 3행; `shootout_kicks` 6행·converted 합 4; goals 테이블에 PK-* 없음 |
| B5 | 등록 vs 출전 | P-A3: `squad`에 있음, `player_appearance_summary(P-A3) == {"matches":0,"starts":0,"sub_appearances":0}`; P-F3: `{"matches":1,"starts":0,"sub_appearances":1}` |
| B6 | winner_team_id | M-2022-64 → T-03(승부차기 승), M-2022-50 → T-17, M-2018-64 → T-30 |
| B7 | dataset_meta | `dataset_version == "fjelstul-35a8667-etl1-y2018_2022"`, `source_commit` 일치, `years == "2018,2022"`, `built_at` 끝 Z |
| B8 | 결정성 | 같은 입력 두 번 빌드 → entity_names.json 바이트 동일, 모든 테이블 `SELECT * ORDER BY` 결과 동일 |
| B9 | --years 2022 | `years=(2022,)` → tournaments 1행, dataset_version 접미사 `-y2022` |
| B10 | 산출물 | `canonical_report.json`, `run_meta.json`(command `build-canonical`) 존재 |
| B11 | 검증 실패 시 보존 | 정상 빌드 → `validate_database`를 monkeypatch로 BuildValidationError → 재빌드 | 예외, 기존 canonical sha256 불변, tmp 없음 |
| B12 | 기본 years 검증 | fixture에 years 기본값(6개) | BuildValidationError(2002 경기 0건) — 하드코딩 64 없이 "≥1" 규칙 동작 확인 |

### 읽기 전용
| # | 케이스 | 기대 |
|---|---|---|
| R1 | 쓰기 실패 | `connect_ro(db).execute("INSERT INTO awards VALUES('A-x','x','x')")` | `sqlite3.OperationalError` |
| R2 | 없는 파일 | `connect_ro(tmp/"none.sqlite")` | FileNotFoundError, 메시지 `build-canonical` |
| R3 | Row → dict | `get_tournament(conn,"WC-2022")["winner"] == "Argentina"` |

### 조회 함수
| # | 입력 | 기대 |
|---|---|---|
| Q1 | `team_result(conn,"WC-2022","T-03")` | `{"code":"champion","label_ko":"우승"}` |
| Q2 | 같은 대회 T-30 / T-17 / T-44 | runner_up 준우승 / third_place 3위 / round_of_16 16강 |
| Q3 | `team_result(conn,"WC-2018","T-44")` | None |
| Q4 | `top_scorers(conn,"WC-2022")` | `[(P-F2,2),(P-J1 Daizen Maeda,1),(P-C2 Ivan Perišić,1),(P-A1 Lionel Messi,1)]` 순(goals desc, player_name) |
| Q5 | `top_scorers(conn,"WC-2018")` | P-F1 1, P-C2 1 (P-C1 자책골 제외) |
| Q6 | `match_goals(conn,"M-2018-64")` | goal_id 순서 G-1(18'), G-3(28'), G-2(38') — minute 정렬 |
| Q7 | `match_shootout(conn,"M-2022-64")` | 4행 kick_id 순 |
| Q8 | `find_players_by_name(conn,"juan pérez")` | 2행(P-A3, P-J3) |
| Q9 | `award_winners(conn, tournament_id="WC-2022")` | 2행: Golden Ball P-A1, Golden Boot P-F2 (award_id 순) |
| Q10 | `team_managers(conn,"WC-2022","T-30")` | `[{"manager_id":"M-02","manager_name":"Didier Deschamps",…}]` |
| Q11 | `manager_tournaments(conn,"M-02")` | 2018, 2022 |
| Q12 | `tournament_counts(conn)` | 2018: matches 1, goals_in_play 3, own_goals 1, penalty_goals 1, shootout_kicks 0, shootout_converted 0, squad_players 4, appearances 4 / 2022: 2, 5, 0, 2, 6, 4, 11, 8 |
| Q13 | `final_match(conn,"WC-2022")["match_id"]` | `M-2022-64` |
| Q14 | `player_tournaments(conn,"P-F2")` | 2018 T-30 #10, 2022 T-30 #10 |
| Q15 | `document_id("team","WC-2022","T-03")` / `("player","P-A1")` | `team:WC-2022:T-03` / `player:P-A1` |
| Q16 | `document_id("team","WC-2022")`, `document_id("x","1")` | ValueError |
| Q17 | 알 수 없는 performance | tournament_teams 값을 `"semi-finals"`로 바꾼(standings 없는) 테스트 DB | ValueError |

### 이름 목록
| # | 케이스 | 기대 |
|---|---|---|
| N1 | 형식 | 최상위 키 `{"schema_version","dataset_version","entities"}`; 모든 엔티티 키 == `{"id","type","name"}` (사실 필드 없음) |
| N2 | 건수 | tournament 2, team 4, player 13, manager 4, award 2 |
| N3 | 동명이인 | `Juan Pérez` 2개 id 모두 포함; 반환 `duplicate_names["player"] == 1` |
| N4 | 정렬 | type 순서 ENTITY_TYPES, 같은 type 안 (name, id) 오름차순 |
| N5 | 필터 | `Ronaldo Nazário`, `Brazil`, `Best Young Player` 없음 |

### CLI
| # | 케이스 | 기대 |
|---|---|---|
| C1 | SOURCE.json 없음 | `main(["build-canonical"])` → 1, stderr `fetch-data` |
| C2 | years 인자 | `parse_args(["build-canonical","--years","2022,2018"])` → years `(2018, 2022)`; `"1998"` → SystemExit 2 |

## 3. HITL (사용자 직접 실행, 05 완료 후)

### H1. 2022 우선
```bash
.venv/bin/footmemo build-canonical --years 2022
```
- 기대(에이전트 사전 실측 참고값, 커밋 35a8667): 2022 경기 64, 경기 중 득점 172, 승부차기 킥 41. 다르면 그대로 보고.

### H2. 6개 대회
```bash
.venv/bin/footmemo build-canonical
cat data/processed/canonical_report.json | head -60
```
- 기대 참고값(사전 실측, csv 모듈 집계):

| 연도 | 경기 | 경기 중 득점(자책 포함) | 승부차기 킥 |
|---|---|---|---|
| 2002 | 64 | 161 | 19 |
| 2006 | 64 | 147 | 33 |
| 2010 | 64 | 145 | 18 |
| 2014 | 64 | 171 | 36 |
| 2018 | 64 | 169 | 39 |
| 2022 | 64 | 172 | 41 |
| 합계 | 384 | 965 (자책 28, PK 86) | 186 |
- 엔티티 참고값: player 3,445, 동명 선수 이름 12, manager 145, team 62(qualified 기준), award 8 이하.
- 확인 포인트: 출력 표가 위와 일치하는지, `data/processed/entity_names.json` 존재, U-11 실측값(중복 이름 수)을 보고서에 기록.

### H3. 읽기 전용 확인
```bash
.venv/bin/python -c "from footmemo.canonical.db import connect_ro; c=connect_ro(); c.execute('DELETE FROM awards')"
```
- 기대: `sqlite3.OperationalError: attempt to write a readonly database`.

### H4. 재실행 결정성
```bash
sha256sum data/processed/entity_names.json; .venv/bin/footmemo build-canonical; sha256sum data/processed/entity_names.json
```
- 기대: 두 해시 동일.
