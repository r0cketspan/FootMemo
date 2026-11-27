# 06-canonical-etl — Canonical SQLite 구축·조회·이름 목록 (spec)

- 트랙 D / 의존: 05 / 브랜치: `task/06-canonical-etl`
- 관련 ID: FR-02, FR-03, FR-04, D18, D22, A5, A9, U-11
- 원본 스키마 근거: 05 사전 실측(커밋 `35a8667f…`, `data-csv/*.csv` 헤더를 직접 확인). 아래 컬럼명은 그 헤더 그대로다.
- 구현 순서(FR-02): `--years 2022`로 먼저 통과시킨 뒤 기본값(6개 대회)으로 확장.
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 파일
| 파일 | 역할 |
|---|---|
| `src/footmemo/preprocessing/__init__.py`, `src/footmemo/canonical/__init__.py` | **추가(목록 외)**: 빈 패키지 파일 |
| `src/footmemo/preprocessing/schema_map.py` | 원본→Canonical 매핑, 필수 컬럼 검사 |
| `src/footmemo/preprocessing/build.py` | ETL, 검증, 원자적 교체, 리포트, CLI `build-canonical` |
| `src/footmemo/preprocessing/export_names.py` | `entity_names.json` |
| `src/footmemo/canonical/db.py` | 읽기 전용 연결 |
| `src/footmemo/canonical/queries.py` | 공용 사실 조회 + 문서 ID 규약 + 성적 라벨 |
| `src/footmemo/cli.py` (수정) | `"footmemo.preprocessing.build"` 추가 |
| `tests/fixtures/raw_mini/*.csv` | 소형 원본 fixture(test.md 1장) |
| `tests/test_canonical.py` | 테스트 |

의존: pandas(읽기), 표준 `sqlite3`. `canonical`은 `executive`·`memory`·`entities`에서 import 금지(02 R2).

## 2. `schema_map.py`
```python
@dataclass(frozen=True)
class SourceTable:
    csv: str                          # 예: "matches.csv"
    columns: Mapping[str, str]        # 원본 컬럼 → Canonical 컬럼 (같은 이름이면 같은 문자열)

TABLE_MAP: Mapping[str, SourceTable]  # Canonical 테이블명 → 원본 (3장 표 그대로)
REQUIRED_COLUMNS: Mapping[str, frozenset[str]]  # csv 파일명 → 필요한 원본 컬럼 (TABLE_MAP 에서 파생 + 필터용 tournament_id/tournament_name)

class SchemaMismatchError(Exception):
    exit_code = 1
    missing: dict[str, list[str]]     # {"goals.csv": ["own_goal"], "x.csv": ["<file missing>"]}
    # str: "원본 스키마 불일치:\n  goals.csv: own_goal\n  …"

def check_schema(csv_dir: Path) -> dict[str, list[str]]: ...   # 헤더만 읽음(csv 모듈). 문제 없으면 {}
```
- `set(REQUIRED_COLUMNS) == set(footmemo.ingestion.fetch.REQUIRED_CSV_FILES)` (테스트로 고정).

## 3. Canonical 스키마 (`canonical.sqlite`)
SQLite 전용 파일(D18: Canonical = SQLite, NFR-15 이식성 대상 아님). 모든 테이블 `STRICT` 미사용(호환 단순화), FK 선언 + 빌드 후 `PRAGMA foreign_key_check` 0건 검증.
값 정규화: 원본 문자열 `"not applicable"` → NULL. `0/1` 플래그 → INTEGER 0/1. 숫자 문자열 → INTEGER. 날짜는 `YYYY-MM-DD` 텍스트 그대로.

| Canonical 테이블 | 원본 CSV | 컬럼(Canonical ← 원본) | 키 |
|---|---|---|---|
| `tournaments` | tournaments.csv | tournament_id, year, tournament_name, start_date, end_date, host_country, winner(=원본 winner 팀명), count_teams | PK tournament_id |
| `teams` | teams.csv | team_id, team_name, team_code, confederation_code | PK team_id. 대상 대회 `qualified_teams`에 나온 팀만 |
| `tournament_teams` | qualified_teams.csv | tournament_id, team_id, count_matches, performance(원본 문자열) | PK(tournament_id, team_id) |
| `tournament_standings` | tournament_standings.csv | tournament_id, position, team_id | PK(tournament_id, position) |
| `players` | players.csv | player_id, given_name, family_name, full_name(파생), birth_date | PK. 대상 대회 `squads`에 나온 선수만(실측: 대상 대회의 출전·득점·승부차기·수상 선수는 모두 squads에 포함) |
| `managers` | managers.csv | manager_id, given_name, family_name, full_name(파생), country_name | PK. 대상 대회 `manager_appointments`에 나온 감독만 |
| `manager_appointments` | manager_appointments.csv | tournament_id, team_id, manager_id | PK(tournament_id, team_id, manager_id) |
| `squads` (등록) | squads.csv | tournament_id, team_id, player_id, shirt_number, position_name, position_code | PK(tournament_id, team_id, player_id) |
| `matches` | matches.csv | match_id, tournament_id, match_name, stage_name, group_name, match_date, stadium_name, city_name, home_team_id, away_team_id, home_team_score, away_team_score, extra_time, penalty_shootout, home_team_score_penalties, away_team_score_penalties, result, winner_team_id(파생) | PK match_id |
| `player_appearances` (출전) | player_appearances.csv | match_id, team_id, player_id, starter, substitute, position_code | PK(match_id, player_id) |
| `goals` (경기 중 득점) | goals.csv | goal_id, match_id, team_id(득점이 인정된 팀), player_id, player_team_id(선수 소속팀), minute_label, minute_regulation, minute_stoppage, match_period, own_goal, penalty | PK goal_id |
| `shootout_kicks` (승부차기) | penalty_kicks.csv | kick_id(←penalty_kick_id), match_id, team_id, player_id, converted | PK kick_id |
| `awards` | awards.csv | award_id, award_name, award_description | PK. 대상 대회 `award_winners`에 나온 상만 |
| `award_winners` | award_winners.csv | tournament_id, award_id, player_id, team_id, shared | PK(tournament_id, award_id, player_id) |
| `dataset_meta` | (생성) | key TEXT PK, value TEXT | |

FR-03 구분: 승부차기 = `shootout_kicks`(별도 테이블, `goals`에 섞이지 않음), 경기 중 득점 = `goals`(PK 포함 `penalty=1`), 자책골 = `goals.own_goal=1`(`team_id` ≠ `player_team_id`), 등록 = `squads`, 출전 = `player_appearances`.

파생 규칙:
- `full_name`: `given_name`이 NULL(원본 `not applicable`)이면 `family_name`, 아니면 `f"{given_name} {family_name}"`. (실측: 대상 선수 3,445명 중 136명이 given_name 없음 — 예: 단일 이름 선수)
- `winner_team_id`: `home_team_win=1` → home, `away_team_win=1` → away, 그 외(무승부) NULL. 승부차기 승자도 원본이 win=1로 표기(실측: 2022 결승 `result=home team win, penalty_shootout=1`).
- 대상 필터: `tournament_id ∈ {f"WC-{y}" for y in years}` **그리고** `tournament_name`에 `"Men's"` 포함(같은 연도 여자 대회 ID와 구분 — 원본에 여자 대회 포함 실측). `tournament_name` 컬럼이 없는 CSV(players, teams, managers, awards)는 위 "나온 ~만" 규칙으로 필터.

`dataset_meta` 키(고정): `dataset_version`, `source_commit`, `source_repo_url`, `etl_schema_version`, `years`(쉼표 구분), `built_at`(UTC ISO 'Z').
- `ETL_SCHEMA_VERSION = 1` (build.py 상수, 스키마 변경 시 증가)
- `dataset_version = f"fjelstul-{source_commit[:7]}-etl{ETL_SCHEMA_VERSION}"` + (years가 기본 6개가 아니면) `f"-y{'_'.join(years)}"`. 예: `fjelstul-35a8667-etl1`. **07 문서 front matter, 08~11 산출물이 이 값을 그대로 기록.**

인덱스: `matches(tournament_id)`, `goals(match_id)`, `goals(player_id)`, `shootout_kicks(match_id)`, `squads(player_id)`, `player_appearances(player_id)`, `award_winners(player_id)`, `manager_appointments(manager_id)`.

## 4. `build.py`
```python
TARGET_YEARS: tuple[int, ...] = (2002, 2006, 2010, 2014, 2018, 2022)
ETL_SCHEMA_VERSION = 1

@dataclass(frozen=True)
class BuildReport:
    dataset_version: str
    years: tuple[int, ...]
    per_tournament: list[dict]     # queries.tournament_counts 결과
    entity_counts: dict[str, int]  # export_names 결과 counts
    duplicate_names: dict[str, int]
    def to_dict(self) -> dict: ...

class BuildValidationError(Exception):
    exit_code = 1

def load_sources(csv_dir: Path, years: Sequence[int]) -> dict[str, pd.DataFrame]: ...
    # pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8") → 필터 → 컬럼 선택·rename → 정규화
def write_database(tables: Mapping[str, pd.DataFrame], db_path: Path, meta: Mapping[str, str]) -> None: ...
    # sqlite3 로 DDL(CREATE TABLE … 고정 문자열) 실행 후 executemany INSERT. pandas.to_sql 사용 금지(스키마 고정을 위해)
def validate_database(db_path: Path, years: Sequence[int]) -> None: ...
def build_canonical(*, csv_dir: Path, out_path: Path, source_meta: Mapping[str, Any],
                    years: Sequence[int] = TARGET_YEARS) -> BuildReport: ...
def register(subparsers) -> None: ...    # build-canonical [--years 2022[,2018…]]
def run(args) -> int: ...
```
`build_canonical` 흐름:
1. `check_schema(csv_dir)` → 비어 있지 않으면 `SchemaMismatchError` (어떤 파일도 쓰지 않음).
2. `load_sources` → 메모리 DataFrame.
3. `with atomic_path(out_path) as tmp:` (02) `write_database(tables, tmp, meta)` → `validate_database(tmp, years)`. 검증 예외 시 tmp 삭제, **기존 `canonical.sqlite` 유지**(arch 9장).
4. 교체 후 `export_entity_names(connect_ro(out_path), paths.entity_names)`(원자적).
5. 리포트: `atomic_write_json(paths.processed/"canonical_report.json", report.to_dict())`, 실행 메타 `write_run_meta(paths.processed, collect_run_meta(command="build-canonical", data_files=[source_json], extra={"years": years, "dataset_version": …}))`.
- `source_meta` = `SOURCE.json` 로드 결과(`commit`, `repo_url` 사용). CLI는 `paths.source_json` 없으면 `"먼저 footmemo fetch-data"` 오류(exit 1).
- `csv_dir` = `paths.raw_repo / "data-csv"`.

`validate_database` (하나라도 실패 → BuildValidationError, 메시지에 항목):
- `PRAGMA foreign_key_check` 0행 (FK: matches→tournaments/teams, goals→matches/teams/players, shootout_kicks→matches/teams/players, squads→tournaments/teams/players, player_appearances→matches/teams/players, award_winners→tournaments/awards/players/teams, manager_appointments→tournaments/teams/managers, tournament_teams→tournaments/teams, tournament_standings→tournaments/teams).
- 각 대상 연도: `tournaments` 1행, `matches` ≥ 1, `tournament_teams` ≥ 2.
- `goals.own_goal=1` 행은 `team_id != player_team_id`, `own_goal=0` 행은 같음.
- `matches.penalty_shootout=1` 이면 `home/away_team_score_penalties` NOT NULL 이고 `winner_team_id` NOT NULL.
- 목표 수치(64경기 등)는 하드코딩하지 않는다 — HITL에서 실측값 확인.

CLI 출력(`run`): 대회별 표(연도, 경기, 경기 중 득점, 자책골, PK 득점, 승부차기 킥 수/성공 수, 등록 선수, 출전 기록), 엔티티 유형별 건수, 유형별 중복 이름 수, `dataset_version`, 출력 경로. 반환 0.

## 5. `export_names.py`
```python
ENTITY_TYPES = ("tournament", "team", "player", "manager", "award")
def build_entity_names(conn: sqlite3.Connection) -> dict: ...
def export_entity_names(conn: sqlite3.Connection, out_path: Path) -> dict: ...
    # build → atomic_write_json(out_path, doc, indent=2). 반환: {"counts": {type: n}, "duplicate_names": {type: n}}
```
`entity_names.json` 형식(14 entities 스냅의 입력 계약 — 키 고정):
```json
{
  "schema_version": 1,
  "dataset_version": "fjelstul-35a8667-etl1",
  "entities": [
    {"id": "WC-2022", "type": "tournament", "name": "2022 FIFA Men's World Cup"},
    {"id": "T-03", "type": "team", "name": "Argentina"},
    {"id": "P-xxxxx", "type": "player", "name": "Lionel Messi"},
    {"id": "M-xxx", "type": "manager", "name": "Lionel Scaloni"},
    {"id": "A-1", "type": "award", "name": "Golden Ball"}
  ]
}
```
- 엔티티 객체 키는 **정확히 `id`, `type`, `name` 3개**(사실·관계 필드 금지 — FR-04 예외 조건).
- 정렬: `(type 순서는 ENTITY_TYPES, name, id)`. 결정적 출력(같은 DB → 같은 바이트). `atomic_write_json(indent=2, sort_keys=False)`.
- 이름: tournament=`tournament_name`, team=`team_name`, player/manager=`full_name`, award=`award_name`. 대상 대회에 나온 엔티티만(3장 필터 결과 그대로).
- 동명이인(같은 type, 같은 name, 다른 id)은 모두 포함(스냅 측 14가 처리, U-11). 중복 이름 수 = 2개 이상 id를 가진 name의 개수.
- 사전 실측(참고, csv 모듈 계산): 대상 선수 3,445명, 동명 선수 이름 12개, 감독 145명.

## 6. `canonical/db.py`
```python
def connect_ro(path: Path | None = None) -> sqlite3.Connection: ...
    # path 기본 get_paths().canonical_db. 파일 없으면 FileNotFoundError("canonical.sqlite 없음: footmemo build-canonical")
    # sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False); row_factory = sqlite3.Row
    # 쓰기 시도 → sqlite3.OperationalError (readonly)
```

## 7. `canonical/queries.py` — 공용 사실 조회 (07·08·09·16·21 공용)
모든 함수 첫 인자 `conn: sqlite3.Connection`(connect_ro 결과), 반환은 `dict`/`list[dict]`(sqlite3.Row → dict), 정렬 고정. 없으면 `None`/`[]`. **원시 SQL은 이 모듈 안에만 둔다**(다른 작업은 필요한 조회를 여기에 함수로 추가 — 기존 함수 시그니처·반환 키 변경 금지).

문서 ID 규약(07 문서, 08 `source_ids`, 16 근거, 21 Oracle H 공용):
```python
def document_id(kind: str, *keys: str) -> str: ...
# tournament:WC-2022 | team:WC-2022:T-03 | player:P-xxxxx | match:M-2022-64 | manager:M-xxx | award:WC-2022
# kind ∉ {"tournament","team","player","match","manager","award"} 또는 keys 개수 불일치(team=2, 나머지=1) → ValueError
```
팀 최종 성적(코드·한국어 라벨 단일 출처):
```python
RESULT_CODES = ("champion", "runner_up", "third_place", "fourth_place", "quarter_finals", "round_of_16", "group_stage")
RESULT_LABELS_KO = {"champion": "우승", "runner_up": "준우승", "third_place": "3위", "fourth_place": "4위",
                    "quarter_finals": "8강", "round_of_16": "16강", "group_stage": "조별리그"}
def team_result(conn, tournament_id: str, team_id: str) -> dict | None: ...
# standings position 1~4 → champion/runner_up/third_place/fourth_place 우선,
# 아니면 tournament_teams.performance: "quarter-finals"→quarter_finals, "round of 16"→round_of_16, "group stage"→group_stage.
# 원본 performance 실측값(대상 6개 대회): group stage / round of 16 / quarter-finals / final / third-place match.
# final·third-place match 는 standings 1~4위로 먼저 처리되므로, standings 없이 이 값이 오면 ValueError.
# 그 외 문자열 → ValueError(알 수 없는 performance). 반환 {"code", "label_ko"}. 팀이 대회에 없으면 None
```
조회 함수(반환 키 고정):
| 함수 | 반환 |
|---|---|
| `dataset_meta(conn) -> dict[str,str]` | dataset_meta 전체 |
| `list_tournaments(conn)` | `[{tournament_id, year, tournament_name, start_date, end_date, host_country, winner, count_teams}]` year 오름차순 |
| `get_tournament(conn, tournament_id)` | 위 dict 또는 None |
| `tournament_by_year(conn, year: int)` | 위 dict 또는 None |
| `tournament_standings(conn, tournament_id)` | `[{position, team_id, team_name}]` position 순 |
| `tournament_teams(conn, tournament_id)` | `[{team_id, team_name, team_code, performance, count_matches}]` team_name 순 |
| `list_matches(conn, tournament_id=None, team_id=None, stage_name=None)` | `[{match_id, tournament_id, match_name, stage_name, group_name, match_date, stadium_name, city_name, home_team_id, home_team_name, away_team_id, away_team_name, home_team_score, away_team_score, extra_time, penalty_shootout, home_team_score_penalties, away_team_score_penalties, winner_team_id}]` (match_date, match_id) 순 |
| `get_match(conn, match_id)` | 위 dict 또는 None |
| `final_match(conn, tournament_id)` | stage_name='final' 경기 dict 또는 None |
| `match_goals(conn, match_id)` | `[{goal_id, team_id, team_name, player_id, player_name, player_team_id, minute_label, minute_regulation, minute_stoppage, match_period, own_goal, penalty}]` (minute_regulation, minute_stoppage, goal_id) 순 |
| `match_shootout(conn, match_id)` | `[{kick_id, team_id, team_name, player_id, player_name, converted}]` kick_id 순 |
| `get_team(conn, team_id)` | `{team_id, team_name, team_code, confederation_code}` |
| `find_teams_by_name(conn, name)` | 정확 일치(대소문자 무시) 목록 |
| `squad(conn, tournament_id, team_id)` | `[{player_id, player_name, shirt_number, position_name, position_code}]` (shirt_number, player_name) 순 |
| `get_player(conn, player_id)` | `{player_id, given_name, family_name, full_name, birth_date}` |
| `find_players_by_name(conn, full_name)` | 정확 일치(대소문자 무시) 목록(동명이인 복수) |
| `player_tournaments(conn, player_id)` | `[{tournament_id, year, team_id, team_name, shirt_number, position_name}]` year 순 |
| `player_appearance_summary(conn, player_id, tournament_id=None)` | `{matches, starts, sub_appearances}` |
| `player_goals(conn, player_id, tournament_id=None, include_own_goals=False)` | match_goals 행 + `match_id, tournament_id` |
| `top_scorers(conn, tournament_id, limit=10)` | `[{player_id, player_name, team_id, team_name, goals}]` 자책골 제외, (goals desc, player_name, player_id) |
| `award_winners(conn, tournament_id=None, award_id=None)` | `[{tournament_id, year, award_id, award_name, player_id, player_name, team_id, team_name, shared}]` (year, award_id, player_name) |
| `team_managers(conn, tournament_id, team_id)` | `[{manager_id, manager_name, country_name}]` |
| `manager_tournaments(conn, manager_id)` | `[{tournament_id, year, team_id, team_name}]` |
| `tournament_counts(conn)` | `[{tournament_id, year, matches, goals_in_play, own_goals, penalty_goals, shootout_kicks, shootout_converted, squad_players, appearances}]` year 순 (CLI·리포트·HITL) |
| `entity_counts(conn)` | `{tournament, team, player, manager, award}` 건수 |

## 8. 엣지케이스
| 상황 | 기대 |
|---|---|
| 필수 CSV/컬럼 누락 | SchemaMismatchError(누락 목록 전부), 기존 canonical.sqlite·entity_names.json 불변 |
| 검증 실패 | BuildValidationError, 기존 파일 불변, tmp 없음 |
| `--years 2022` | 2022만, dataset_version 접미사 `-y2022` |
| `--years 1998` | argparse type 함수가 거부(`대상 연도는 2002~2022 중 4년 간격`) → exit 2 |
| 여자 대회(같은 해) | 제외 |
| given_name `not applicable` | NULL, full_name=family_name |
| 동명이인 | 둘 다 포함, duplicate_names 집계 |
| connect_ro로 INSERT | sqlite3.OperationalError |
| canonical.sqlite 없음 | connect_ro FileNotFoundError(안내 문구) |

## 9. 실패 모드와 복구
| 실패 | 감지 | 복구 |
|---|---|---|
| Fjelstul 컬럼 변경 | check_schema | CLI 종료 + 누락 목록, 이전 canonical 유지(arch 9장). schema_map 수정 후 재실행 |
| 데이터 무결성 위반 | validate_database | 위와 동일 |
| entity_names 쓰기 실패 | 예외 | canonical은 이미 교체됨 → 재실행으로 재생성(멱등) |
| 이 작업은 신규 산출물 | — | 롤백 = 이전 `canonical.sqlite`가 필요하면 재빌드(원본 커밋 고정이라 결정적) |

## 10. 완료 기준 (DoD)
- [ ] `pytest tests/test_canonical.py` 통과(fixture만, 네트워크 0).
- [ ] (HITL, 05 이후) `footmemo build-canonical` 성공, 6개 대회 경기·득점 수 표 출력, `data/processed/{canonical.sqlite, entity_names.json, canonical_report.json, run_meta.json}` 생성.
- [ ] 보고서에 엔티티 유형별 건수·중복 이름 수 실측값 기록(U-11). 에이전트 사전 실측과 다르면 차이를 그대로 보고(NFR-13).
