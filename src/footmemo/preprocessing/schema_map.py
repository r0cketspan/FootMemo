# -*- coding: utf-8 -*-
"""원본 CSV → Canonical 테이블 매핑과 필수 컬럼 검사 — build.py(06 ETL)가 쓴다.

원칙: 원본 컬럼명은 Fjelstul 커밋 35a8667 의 data-csv 헤더 그대로 둔다(06 spec 3장).
check_schema 는 헤더만 읽고(csv 모듈) 아무 파일도 쓰지 않는다 — 불일치면 빌드 전에 멈춰
기존 canonical.sqlite 를 보존한다(arch 9장). 표준 라이브러리만 의존.
"""
from __future__ import annotations

import csv
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


# ─────────────────────────────────────────────
# 원본 CSV 한 개와 컬럼 매핑
# - columns: 원본 컬럼 → Canonical 컬럼 (같은 이름이면 같은 문자열)
# - 파생 컬럼(full_name, winner_team_id)은 여기 넣지 않는다 — build.py 가 계산
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class SourceTable:
    """Canonical 테이블 하나의 원본 CSV 와 컬럼 매핑."""
    csv: str
    columns: Mapping[str, str]


# ─────────────────────────────────────────────
# 같은 이름 매핑 헬퍼
# ─────────────────────────────────────────────
def _same(*names: str) -> dict[str, str]:
    """원본·Canonical 컬럼명이 같은 매핑을 만든다."""
    return {name: name for name in names}


TABLE_MAP: Mapping[str, SourceTable] = {
    "tournaments": SourceTable("tournaments.csv", _same(
        "tournament_id", "year", "tournament_name", "start_date", "end_date", "host_country", "winner",
        "count_teams")),
    "teams": SourceTable("teams.csv", _same("team_id", "team_name", "team_code", "confederation_code")),
    "tournament_teams": SourceTable("qualified_teams.csv", _same(
        "tournament_id", "team_id", "count_matches", "performance")),
    "tournament_standings": SourceTable("tournament_standings.csv", _same(
        "tournament_id", "position", "team_id")),
    "players": SourceTable("players.csv", _same("player_id", "given_name", "family_name", "birth_date")),
    "managers": SourceTable("managers.csv", _same(
        "manager_id", "given_name", "family_name", "country_name")),
    "manager_appointments": SourceTable("manager_appointments.csv", _same(
        "tournament_id", "team_id", "manager_id")),
    "squads": SourceTable("squads.csv", _same(
        "tournament_id", "team_id", "player_id", "shirt_number", "position_name", "position_code")),
    "matches": SourceTable("matches.csv", _same(
        "match_id", "tournament_id", "match_name", "stage_name", "group_name", "match_date",
        "stadium_name", "city_name", "home_team_id", "away_team_id", "home_team_score", "away_team_score",
        "extra_time", "penalty_shootout", "home_team_score_penalties", "away_team_score_penalties",
        "result")),
    "player_appearances": SourceTable("player_appearances.csv", _same(
        "match_id", "team_id", "player_id", "starter", "substitute", "position_code")),
    "goals": SourceTable("goals.csv", _same(
        "goal_id", "match_id", "team_id", "player_id", "player_team_id", "minute_label",
        "minute_regulation", "minute_stoppage", "match_period", "own_goal", "penalty")),
    "shootout_kicks": SourceTable("penalty_kicks.csv", {
        "penalty_kick_id": "kick_id", **_same("match_id", "team_id", "player_id", "converted")}),
    "awards": SourceTable("awards.csv", _same("award_id", "award_name", "award_description")),
    "award_winners": SourceTable("award_winners.csv", _same(
        "tournament_id", "award_id", "player_id", "team_id", "shared")),
}

# 대상 대회 필터용(tournament_id ∈ 대상 + tournament_name 에 "Men's"). players·teams·managers·awards 는
# 이 컬럼이 없어 "대상 대회에 나온 것만" 규칙으로 거른다(06 spec 3장).
FILTER_COLUMNS = ("tournament_id", "tournament_name")
_FILTERED_CSVS = frozenset({
    "tournaments.csv", "qualified_teams.csv", "tournament_standings.csv", "manager_appointments.csv",
    "squads.csv", "matches.csv", "player_appearances.csv", "goals.csv", "penalty_kicks.csv",
    "award_winners.csv",
})
# 파생 컬럼 계산에 필요한 원본 컬럼(winner_team_id ← home/away_team_win)
_DERIVATION_COLUMNS = {"matches.csv": ("home_team_win", "away_team_win")}
MISSING_FILE = "<file missing>"


# ─────────────────────────────────────────────
# CSV 별 필수 원본 컬럼 계산
# - TABLE_MAP 매핑 키 + 필터 컬럼 + 파생 입력 컬럼
# ─────────────────────────────────────────────
def _required_columns() -> dict[str, frozenset[str]]:
    """TABLE_MAP 에서 CSV 파일명 → 필요한 원본 컬럼 집합을 만든다."""
    required: dict[str, set[str]] = {}
    for source in TABLE_MAP.values():
        cols = required.setdefault(source.csv, set())
        cols.update(source.columns)
        if source.csv in _FILTERED_CSVS:
            cols.update(FILTER_COLUMNS)
        cols.update(_DERIVATION_COLUMNS.get(source.csv, ()))
    return {name: frozenset(cols) for name, cols in required.items()}


REQUIRED_COLUMNS: Mapping[str, frozenset[str]] = _required_columns()


# ─────────────────────────────────────────────
# 원본 스키마 불일치 예외
# - exit_code=1 → cli.main 이 메시지만 출력
# - missing 에 누락 전부를 담는다 (첫 누락에서 멈추지 않음, 06 spec 8장)
# ─────────────────────────────────────────────
class SchemaMismatchError(Exception):
    """필수 CSV 파일·컬럼 누락."""
    exit_code = 1

    # ─────────────────────────────────────────────
    # 누락 목록 보관 + 사람용 메시지 구성
    # ─────────────────────────────────────────────
    def __init__(self, missing: Mapping[str, list[str]]) -> None:
        """누락 목록으로 예외를 만든다."""
        self.missing = dict(missing)
        lines = [f"  {name}: {', '.join(cols)}" for name, cols in sorted(self.missing.items())]
        super().__init__("원본 스키마 불일치:\n" + "\n".join(lines))


# ─────────────────────────────────────────────
# 필수 CSV·컬럼 존재 검사
# - 헤더 한 줄만 읽는다 (대용량 본문 미로드)
# - utf-8-sig 로 읽어 BOM 이 있어도 첫 컬럼명이 깨지지 않게
# ─────────────────────────────────────────────
def check_schema(csv_dir: Path) -> dict[str, list[str]]:
    """누락된 파일·컬럼을 {csv: [누락 컬럼…]} 로 반환한다. 문제 없으면 {}.

    파일이 없으면 [MISSING_FILE] 하나만 기록한다(컬럼 나열은 의미 없음).
    """
    missing: dict[str, list[str]] = {}
    for name in sorted(REQUIRED_COLUMNS):
        path = Path(csv_dir) / name
        if not path.is_file():
            missing[name] = [MISSING_FILE]
            continue
        with open(path, newline="", encoding="utf-8-sig") as f:
            header = next(csv.reader(f), [])
        absent = sorted(REQUIRED_COLUMNS[name] - set(header))
        if absent:
            missing[name] = absent
    return missing
