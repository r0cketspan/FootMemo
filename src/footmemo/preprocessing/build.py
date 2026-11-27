# -*- coding: utf-8 -*-
"""Fjelstul CSV → Canonical SQLite 빌드·검증·리포트 — `footmemo build-canonical` CLI(FR-02~04, D18).

원칙: 스키마 검사 → 메모리 적재 → tmp DB 작성 → 무결성 검증 → 원자적 교체 순서. 스키마 불일치·
검증 실패 시 기존 canonical.sqlite·entity_names.json 은 그대로 두고 tmp 도 남기지 않는다(arch 9장).
대상은 2002~2022 남자 대회만(여자 대회는 tournament_name 으로 제외). 목표 수치(64경기 등)는
하드코딩하지 않는다 — 실측값은 리포트로 남겨 HITL 이 대조한다.
DDL 은 고정 문자열(pandas.to_sql 금지 — 스키마를 코드로 고정). pandas 는 CSV 읽기에만 쓴다.
"""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from footmemo.canonical.db import connect_ro
from footmemo.canonical.queries import tournament_counts
from footmemo.common.io import atomic_path, atomic_write_json
from footmemo.common.paths import get_paths
from footmemo.common.runmeta import collect_run_meta, utc_now_iso, write_run_meta
from footmemo.ingestion.fetch import CSV_SUBDIR
from footmemo.preprocessing.export_names import export_entity_names
from footmemo.preprocessing.schema_map import TABLE_MAP, SchemaMismatchError, check_schema

logger = logging.getLogger(__name__)

TARGET_YEARS: tuple[int, ...] = (2002, 2006, 2010, 2014, 2018, 2022)
ETL_SCHEMA_VERSION = 1
NOT_APPLICABLE = "not applicable"
MEN_MARKER = "Men's"

# 테이블 생성 순서 = 참조되는 쪽 먼저(가독성용; 적재 중엔 FK 미강제, 검증에서 foreign_key_check)
DDL: Mapping[str, str] = {
    "tournaments": """CREATE TABLE tournaments (
        tournament_id TEXT PRIMARY KEY, year INTEGER NOT NULL, tournament_name TEXT NOT NULL,
        start_date TEXT, end_date TEXT, host_country TEXT, winner TEXT, count_teams INTEGER)""",
    "teams": """CREATE TABLE teams (
        team_id TEXT PRIMARY KEY, team_name TEXT NOT NULL, team_code TEXT, confederation_code TEXT)""",
    "players": """CREATE TABLE players (
        player_id TEXT PRIMARY KEY, given_name TEXT, family_name TEXT, full_name TEXT NOT NULL,
        birth_date TEXT)""",
    "managers": """CREATE TABLE managers (
        manager_id TEXT PRIMARY KEY, given_name TEXT, family_name TEXT, full_name TEXT NOT NULL,
        country_name TEXT)""",
    "awards": """CREATE TABLE awards (
        award_id TEXT PRIMARY KEY, award_name TEXT NOT NULL, award_description TEXT)""",
    "tournament_teams": """CREATE TABLE tournament_teams (
        tournament_id TEXT NOT NULL REFERENCES tournaments(tournament_id),
        team_id TEXT NOT NULL REFERENCES teams(team_id),
        count_matches INTEGER, performance TEXT,
        PRIMARY KEY (tournament_id, team_id))""",
    "tournament_standings": """CREATE TABLE tournament_standings (
        tournament_id TEXT NOT NULL REFERENCES tournaments(tournament_id),
        position INTEGER NOT NULL,
        team_id TEXT NOT NULL REFERENCES teams(team_id),
        PRIMARY KEY (tournament_id, position))""",
    "manager_appointments": """CREATE TABLE manager_appointments (
        tournament_id TEXT NOT NULL REFERENCES tournaments(tournament_id),
        team_id TEXT NOT NULL REFERENCES teams(team_id),
        manager_id TEXT NOT NULL REFERENCES managers(manager_id),
        PRIMARY KEY (tournament_id, team_id, manager_id))""",
    "squads": """CREATE TABLE squads (
        tournament_id TEXT NOT NULL REFERENCES tournaments(tournament_id),
        team_id TEXT NOT NULL REFERENCES teams(team_id),
        player_id TEXT NOT NULL REFERENCES players(player_id),
        shirt_number INTEGER, position_name TEXT, position_code TEXT,
        PRIMARY KEY (tournament_id, team_id, player_id))""",
    "matches": """CREATE TABLE matches (
        match_id TEXT PRIMARY KEY,
        tournament_id TEXT NOT NULL REFERENCES tournaments(tournament_id),
        match_name TEXT, stage_name TEXT, group_name TEXT, match_date TEXT, stadium_name TEXT,
        city_name TEXT,
        home_team_id TEXT NOT NULL REFERENCES teams(team_id),
        away_team_id TEXT NOT NULL REFERENCES teams(team_id),
        home_team_score INTEGER, away_team_score INTEGER, extra_time INTEGER, penalty_shootout INTEGER,
        home_team_score_penalties INTEGER, away_team_score_penalties INTEGER, result TEXT,
        winner_team_id TEXT REFERENCES teams(team_id))""",
    "player_appearances": """CREATE TABLE player_appearances (
        match_id TEXT NOT NULL REFERENCES matches(match_id),
        team_id TEXT NOT NULL REFERENCES teams(team_id),
        player_id TEXT NOT NULL REFERENCES players(player_id),
        starter INTEGER, substitute INTEGER, position_code TEXT,
        PRIMARY KEY (match_id, player_id))""",
    "goals": """CREATE TABLE goals (
        goal_id TEXT PRIMARY KEY,
        match_id TEXT NOT NULL REFERENCES matches(match_id),
        team_id TEXT NOT NULL REFERENCES teams(team_id),
        player_id TEXT REFERENCES players(player_id),
        player_team_id TEXT REFERENCES teams(team_id),
        minute_label TEXT, minute_regulation INTEGER, minute_stoppage INTEGER, match_period TEXT,
        own_goal INTEGER NOT NULL, penalty INTEGER NOT NULL)""",
    "shootout_kicks": """CREATE TABLE shootout_kicks (
        kick_id TEXT PRIMARY KEY,
        match_id TEXT NOT NULL REFERENCES matches(match_id),
        team_id TEXT NOT NULL REFERENCES teams(team_id),
        player_id TEXT REFERENCES players(player_id),
        converted INTEGER NOT NULL)""",
    "award_winners": """CREATE TABLE award_winners (
        tournament_id TEXT NOT NULL REFERENCES tournaments(tournament_id),
        award_id TEXT NOT NULL REFERENCES awards(award_id),
        player_id TEXT NOT NULL REFERENCES players(player_id),
        team_id TEXT REFERENCES teams(team_id),
        shared INTEGER,
        PRIMARY KEY (tournament_id, award_id, player_id))""",
    "dataset_meta": "CREATE TABLE dataset_meta (key TEXT PRIMARY KEY, value TEXT)",
}
INDEXES = (
    "CREATE INDEX ix_matches_tournament ON matches(tournament_id)",
    "CREATE INDEX ix_goals_match ON goals(match_id)",
    "CREATE INDEX ix_goals_player ON goals(player_id)",
    "CREATE INDEX ix_shootout_match ON shootout_kicks(match_id)",
    "CREATE INDEX ix_squads_player ON squads(player_id)",
    "CREATE INDEX ix_appearances_player ON player_appearances(player_id)",
    "CREATE INDEX ix_award_winners_player ON award_winners(player_id)",
    "CREATE INDEX ix_manager_appointments_manager ON manager_appointments(manager_id)",
)
# 원본 숫자 문자열 → INTEGER 로 바꿀 Canonical 컬럼
INTEGER_COLUMNS: Mapping[str, frozenset[str]] = {
    "tournaments": frozenset({"year", "count_teams"}),
    "tournament_teams": frozenset({"count_matches"}),
    "tournament_standings": frozenset({"position"}),
    "squads": frozenset({"shirt_number"}),
    "matches": frozenset({"home_team_score", "away_team_score", "extra_time", "penalty_shootout",
                          "home_team_score_penalties", "away_team_score_penalties"}),
    "player_appearances": frozenset({"starter", "substitute"}),
    "goals": frozenset({"minute_regulation", "minute_stoppage", "own_goal", "penalty"}),
    "shootout_kicks": frozenset({"converted"}),
    "award_winners": frozenset({"shared"}),
}
META_KEYS = ("dataset_version", "source_commit", "source_repo_url", "etl_schema_version", "years", "built_at")


# ─────────────────────────────────────────────
# 빌드 결과 리포트
# - canonical_report.json 과 CLI 출력의 원천
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class BuildReport:
    """빌드 결과(버전·대회별 집계·엔티티 건수·중복 이름 수)."""
    dataset_version: str
    years: tuple[int, ...]
    per_tournament: list[dict]
    entity_counts: dict[str, int]
    duplicate_names: dict[str, int]

    # ─────────────────────────────────────────────
    # JSON 직렬화용 dict
    # ─────────────────────────────────────────────
    def to_dict(self) -> dict:
        """JSON 으로 쓸 수 있는 dict 로 변환한다(years 는 list)."""
        data = asdict(self)
        data["years"] = list(self.years)
        return data


# ─────────────────────────────────────────────
# Canonical 무결성 검증 실패
# - exit_code=1 → cli.main 이 메시지만 출력
# ─────────────────────────────────────────────
class BuildValidationError(Exception):
    """validate_database 검증 항목 실패."""
    exit_code = 1


# ─────────────────────────────────────────────
# dataset_version 문자열
# - 기본 6개 대회가 아니면 -y<연도_…> 접미사 (부분 빌드가 전체 빌드로 오인되지 않게)
# ─────────────────────────────────────────────
def dataset_version(source_commit: str, years: Sequence[int]) -> str:
    """`fjelstul-<커밋7>-etl<N>[-y…]` 를 만든다. 07·08~11 산출물이 이 값을 그대로 기록한다."""
    version = f"fjelstul-{source_commit[:7]}-etl{ETL_SCHEMA_VERSION}"
    if tuple(years) != TARGET_YEARS:
        version += "-y" + "_".join(str(y) for y in years)
    return version


# ─────────────────────────────────────────────
# 원본 CSV 읽기
# - 전부 문자열, 'NA' 등 자동 결측 변환 끔 (원본 문자열 그대로 받아 정규화는 직접)
# ─────────────────────────────────────────────
def _read_csv(csv_dir: Path, name: str) -> pd.DataFrame:
    """원본 CSV 를 문자열 DataFrame 으로 읽는다."""
    return pd.read_csv(Path(csv_dir) / name, dtype=str, keep_default_na=False, encoding="utf-8")


# ─────────────────────────────────────────────
# 대상 대회 행 필터
# - tournament_id ∈ 대상 그리고 tournament_name 에 "Men's" (같은 해 여자 대회 제외)
# ─────────────────────────────────────────────
def _filter_target(df: pd.DataFrame, tournament_ids: set[str]) -> pd.DataFrame:
    """대상 남자 대회 행만 남긴다."""
    mask = df["tournament_id"].isin(tournament_ids) & df["tournament_name"].str.contains(MEN_MARKER, regex=False)
    return df[mask]


# ─────────────────────────────────────────────
# 컬럼 선택·이름 변경·값 정규화
# - "not applicable" → None, INTEGER 컬럼은 int (그 외 문자열이면 ValueError 로 즉시 노출)
# - object dtype 유지 — None 이 NaN 으로 바뀌지 않게
# ─────────────────────────────────────────────
def _project(df: pd.DataFrame, table: str) -> pd.DataFrame:
    """TABLE_MAP 매핑대로 컬럼을 고르고 값을 정규화한다."""
    columns = TABLE_MAP[table].columns
    int_cols = INTEGER_COLUMNS.get(table, frozenset())
    out = {}
    for src, dst in columns.items():
        values = [None if v == NOT_APPLICABLE else v for v in df[src].tolist()]
        if dst in int_cols:
            values = [None if v is None else int(v) for v in values]
        out[dst] = pd.Series(values, dtype=object)
    return pd.DataFrame(out)


# ─────────────────────────────────────────────
# full_name 파생
# - given_name 없으면(원본 not applicable → None) family_name 단독 (단일 이름 선수, 06 spec 3장)
# ─────────────────────────────────────────────
def _full_names(df: pd.DataFrame) -> list[str]:
    """given_name·family_name 으로 full_name 목록을 만든다."""
    return [family if given is None else f"{given} {family}"
            for given, family in zip(df["given_name"], df["family_name"])]


# ─────────────────────────────────────────────
# 원본 적재 + 필터 + 정규화
# - tournament_name 없는 CSV(teams·players·managers·awards)는 대상 대회에 나온 ID 만
# - winner_team_id: home/away_team_win=1 쪽, 무승부 NULL (승부차기 승자도 원본 win=1)
# ─────────────────────────────────────────────
def load_sources(csv_dir: Path, years: Sequence[int]) -> dict[str, pd.DataFrame]:
    """원본 CSV 를 읽어 Canonical 테이블별 DataFrame 으로 만든다(메모리, 파일 쓰기 없음)."""
    tournament_ids = {f"WC-{y}" for y in years}
    raw: dict[str, pd.DataFrame] = {}
    for table, source in TABLE_MAP.items():
        df = _read_csv(csv_dir, source.csv)
        if "tournament_name" in df.columns:
            df = _filter_target(df, tournament_ids)
        raw[table] = df.reset_index(drop=True)

    keep = {
        "teams": ("team_id", set(raw["tournament_teams"]["team_id"])),
        "players": ("player_id", set(raw["squads"]["player_id"])),
        "managers": ("manager_id", set(raw["manager_appointments"]["manager_id"])),
        "awards": ("award_id", set(raw["award_winners"]["award_id"])),
    }
    for table, (column, ids) in keep.items():
        raw[table] = raw[table][raw[table][column].isin(ids)].reset_index(drop=True)

    tables = {table: _project(df, table) for table, df in raw.items()}
    for table in ("players", "managers"):
        tables[table].insert(3, "full_name", pd.Series(_full_names(tables[table]), dtype=object))
    matches = raw["matches"]
    tables["matches"]["winner_team_id"] = pd.Series(
        [home if hw == "1" else away if aw == "1" else None
         for home, away, hw, aw in zip(matches["home_team_id"], matches["away_team_id"],
                                       matches["home_team_win"], matches["away_team_win"])],
        dtype=object)
    return tables


# ─────────────────────────────────────────────
# SQLite 파일 작성
# - 고정 DDL → executemany INSERT → 인덱스 → dataset_meta
# - 적재 중 FK 미강제 (위반은 validate_database 가 목록으로 보고)
# ─────────────────────────────────────────────
def write_database(tables: Mapping[str, pd.DataFrame], db_path: Path, meta: Mapping[str, str]) -> None:
    """DataFrame 들을 고정 스키마 SQLite 로 쓴다.

    pandas.to_sql 은 dtype 추론으로 스키마가 입력에 따라 달라지므로 쓰지 않는다.
    """
    with closing(sqlite3.connect(str(db_path))) as conn:
        for ddl in DDL.values():
            conn.execute(ddl)
        for table, df in tables.items():
            cols = list(df.columns)
            sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
            conn.executemany(sql, df.itertuples(index=False, name=None))
        for index in INDEXES:
            conn.execute(index)
        conn.executemany("INSERT INTO dataset_meta (key, value) VALUES (?, ?)",
                         [(key, str(meta[key])) for key in META_KEYS])
        conn.commit()


# ─────────────────────────────────────────────
# Canonical 무결성 검증
# - FK 위반 0, 연도별 대회 1·경기 ≥1·참가팀 ≥2, 자책골 팀 정합, 승부차기 경기 정합
# - 실패 항목을 모두 모아 한 번에 보고
# ─────────────────────────────────────────────
def validate_database(db_path: Path, years: Sequence[int]) -> None:
    """검증 항목 중 하나라도 실패하면 BuildValidationError(항목 목록)."""
    problems: list[str] = []
    with closing(sqlite3.connect(str(db_path))) as conn:
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            tables = sorted({row[0] for row in fk})
            problems.append(f"FK 위반 {len(fk)}건 ({', '.join(tables)})")
        for year in years:
            tid = f"WC-{year}"
            n_tour = conn.execute("SELECT COUNT(*) FROM tournaments WHERE tournament_id = ?", (tid,)).fetchone()[0]
            n_match = conn.execute("SELECT COUNT(*) FROM matches WHERE tournament_id = ?", (tid,)).fetchone()[0]
            n_team = conn.execute("SELECT COUNT(*) FROM tournament_teams WHERE tournament_id = ?",
                                  (tid,)).fetchone()[0]
            if n_tour != 1:
                problems.append(f"{year} 대회 {n_tour}건 (1 기대)")
            if n_match < 1:
                problems.append(f"{year} 경기 0건")
            if n_team < 2:
                problems.append(f"{year} 참가팀 {n_team}건 (≥2 기대)")
        bad_own = conn.execute("""SELECT COUNT(*) FROM goals WHERE
            (own_goal = 1 AND team_id = player_team_id) OR (own_goal = 0 AND team_id != player_team_id)
            """).fetchone()[0]
        if bad_own:
            problems.append(f"자책골 팀 불일치 {bad_own}건")
        bad_so = conn.execute("""SELECT COUNT(*) FROM matches WHERE penalty_shootout = 1 AND
            (home_team_score_penalties IS NULL OR away_team_score_penalties IS NULL OR winner_team_id IS NULL)
            """).fetchone()[0]
        if bad_so:
            problems.append(f"승부차기 경기 점수·승자 누락 {bad_so}건")
    if problems:
        raise BuildValidationError("Canonical 검증 실패:\n" + "\n".join(f"  - {p}" for p in problems))


# ─────────────────────────────────────────────
# Canonical 빌드 전체 흐름
# - 스키마 불일치 → 아무 파일도 쓰지 않고 SchemaMismatchError
# - tmp DB 작성·검증 후에만 교체 (검증 실패 시 기존 파일 유지, tmp 삭제)
# - entity_names 실패는 canonical 교체 후라 재실행으로 복구(멱등, 06 spec 9장)
# ─────────────────────────────────────────────
def build_canonical(*, csv_dir: Path, out_path: Path, source_meta: Mapping[str, Any],
                    years: Sequence[int] = TARGET_YEARS) -> BuildReport:
    """원본 CSV 로 Canonical SQLite·entity_names.json·리포트·실행 메타를 만든다."""
    paths = get_paths()
    missing = check_schema(csv_dir)
    if missing:
        raise SchemaMismatchError(missing)
    years = tuple(sorted({int(y) for y in years}))
    tables = load_sources(csv_dir, years)
    version = dataset_version(source_meta["commit"], years)
    meta = {"dataset_version": version, "source_commit": source_meta["commit"],
            "source_repo_url": source_meta["repo_url"], "etl_schema_version": str(ETL_SCHEMA_VERSION),
            "years": ",".join(str(y) for y in years), "built_at": utc_now_iso()}

    with atomic_path(Path(out_path)) as tmp:
        write_database(tables, tmp, meta)
        validate_database(tmp, years)

    with closing(connect_ro(out_path)) as conn:
        names = export_entity_names(conn, paths.entity_names)
        per_tournament = tournament_counts(conn)
    report = BuildReport(dataset_version=version, years=years, per_tournament=per_tournament,
                         entity_counts=names["counts"], duplicate_names=names["duplicate_names"])
    atomic_write_json(paths.processed / "canonical_report.json", report.to_dict())
    write_run_meta(paths.processed, collect_run_meta(
        command="build-canonical", data_files=[paths.source_json],
        extra={"years": list(years), "dataset_version": version}))
    logger.info("Canonical 빌드 완료: %s", version)
    return report


# ─────────────────────────────────────────────
# --years 인자 파서
# - 쉼표 구분, 정렬·중복 제거, TARGET_YEARS 밖이면 argparse 오류(exit 2)
# ─────────────────────────────────────────────
def parse_years(text: str) -> tuple[int, ...]:
    """'2022,2018' → (2018, 2022)."""
    try:
        years = {int(part) for part in text.split(",") if part.strip()}
    except ValueError:
        years = set()
    if not years or not years <= set(TARGET_YEARS):
        raise argparse.ArgumentTypeError(f"대상 연도는 2002~2022 중 4년 간격: {text!r}")
    return tuple(sorted(years))


# ─────────────────────────────────────────────
# `build-canonical` 서브커맨드 등록
# ─────────────────────────────────────────────
def register(subparsers) -> None:
    """build-canonical 서브커맨드를 등록한다."""
    parser = subparsers.add_parser("build-canonical", help="원본 CSV → Canonical SQLite·entity_names.json")
    parser.add_argument("--years", type=parse_years, default=TARGET_YEARS,
                        help="쉼표 구분 대상 연도 (기본: 2002,2006,2010,2014,2018,2022)")
    parser.set_defaults(func=run)


# ─────────────────────────────────────────────
# 리포트 표 출력
# - 합계 행은 HITL 기대값(06 test.md H2 합계)과 바로 대조하기 위함
# ─────────────────────────────────────────────
def _print_report(report: BuildReport, out_path: Path) -> None:
    """대회별 표·엔티티 건수·중복 이름 수·버전·경로를 출력한다."""
    keys = ("matches", "goals_in_play", "own_goals", "penalty_goals", "shootout_kicks", "shootout_converted",
            "squad_players", "appearances")
    print("연도   경기  경기중득점  자책골  PK득점  승부차기(킥/성공)  등록선수  출전기록")
    totals = dict.fromkeys(keys, 0)
    for row in report.per_tournament:
        for key in keys:
            totals[key] += row[key]
    for label, row in [*((str(r["year"]), r) for r in report.per_tournament), ("합계", totals)]:
        print(f"{label:<6} {row['matches']:>4} {row['goals_in_play']:>10} {row['own_goals']:>7} "
              f"{row['penalty_goals']:>7} {row['shootout_kicks']:>10}/{row['shootout_converted']:<8} "
              f"{row['squad_players']:>8} {row['appearances']:>9}")
    print("엔티티 건수: " + ", ".join(f"{k} {v}" for k, v in report.entity_counts.items()))
    print("중복 이름 수: " + ", ".join(f"{k} {v}" for k, v in report.duplicate_names.items()))
    print(f"dataset_version: {report.dataset_version}")
    print(f"출력: {out_path}")


# ─────────────────────────────────────────────
# `build-canonical` 실행
# - SOURCE.json 없으면 fetch-data 안내 후 1
# - SchemaMismatchError·BuildValidationError 는 cli.main 이 exit 1 로 처리
# ─────────────────────────────────────────────
def run(args) -> int:
    """SOURCE.json 을 읽어 빌드하고 결과 표를 출력한다."""
    paths = get_paths()
    if not paths.source_json.is_file():
        print("오류: data/raw/SOURCE.json 없음 — 먼저 footmemo fetch-data 실행", file=sys.stderr)
        return 1
    source_meta = json.loads(paths.source_json.read_text(encoding="utf-8"))
    report = build_canonical(csv_dir=paths.raw_repo / CSV_SUBDIR, out_path=paths.canonical_db,
                             source_meta=source_meta, years=args.years)
    _print_report(report, paths.canonical_db)
    return 0
