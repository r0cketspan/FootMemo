# -*- coding: utf-8 -*-
"""Canonical 공용 사실 조회 + 문서 ID 규약 + 팀 성적 라벨 — 07·08·09·16·21 이 공용으로 쓴다(FR-04).

원칙: 원시 SQL 은 이 모듈 안에만 둔다. 다른 작업은 필요한 조회를 여기 함수로 추가하되 기존 함수의
시그니처·반환 키는 바꾸지 않는다(06 spec 7장). 모든 함수는 connect_ro 연결을 받고 dict / list[dict]
를 고정 정렬로 반환한다(없으면 None / []). 표준 sqlite3 만 의존.
"""
from __future__ import annotations

import sqlite3
from typing import Any

DOCUMENT_KINDS = {"tournament": 1, "team": 2, "player": 1, "match": 1, "manager": 1, "award": 1}

RESULT_CODES = ("champion", "runner_up", "third_place", "fourth_place", "quarter_finals", "round_of_16",
                "group_stage")
RESULT_LABELS_KO = {"champion": "우승", "runner_up": "준우승", "third_place": "3위", "fourth_place": "4위",
                    "quarter_finals": "8강", "round_of_16": "16강", "group_stage": "조별리그"}
_STANDING_CODES = {1: "champion", 2: "runner_up", 3: "third_place", 4: "fourth_place"}
_PERFORMANCE_CODES = {"quarter-finals": "quarter_finals", "round of 16": "round_of_16",
                      "group stage": "group_stage"}

_TOURNAMENT_COLS = ("SELECT tournament_id, year, tournament_name, start_date, end_date, host_country, "
                    "winner, count_teams FROM tournaments")
_MATCH_COLS = """
SELECT m.match_id, m.tournament_id, m.match_name, m.stage_name, m.group_name, m.match_date,
       m.stadium_name, m.city_name, m.home_team_id, ht.team_name AS home_team_name,
       m.away_team_id, at.team_name AS away_team_name, m.home_team_score, m.away_team_score,
       m.extra_time, m.penalty_shootout, m.home_team_score_penalties, m.away_team_score_penalties,
       m.winner_team_id
FROM matches m
LEFT JOIN teams ht ON ht.team_id = m.home_team_id
LEFT JOIN teams at ON at.team_id = m.away_team_id
"""
_GOAL_COLS = """
SELECT g.goal_id, g.team_id, t.team_name, g.player_id, p.full_name AS player_name, g.player_team_id,
       g.minute_label, g.minute_regulation, g.minute_stoppage, g.match_period, g.own_goal, g.penalty
"""
_GOAL_ORDER = "g.minute_regulation, g.minute_stoppage, g.goal_id"


# ─────────────────────────────────────────────
# 여러 행 조회 → list[dict]
# ─────────────────────────────────────────────
def _all(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    """SQL 결과 전체를 dict 목록으로 반환한다."""
    return [dict(row) for row in conn.execute(sql, params).fetchall()]


# ─────────────────────────────────────────────
# 한 행 조회 → dict | None
# ─────────────────────────────────────────────
def _one(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> dict | None:
    """SQL 첫 행을 dict 로 반환한다. 없으면 None."""
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row is not None else None


# ─────────────────────────────────────────────
# 대소문자 무시 이름 비교 키
# - SQLite lower() 는 ASCII 만 처리 → 비ASCII 이름(Pérez, Ö…)을 위해 파이썬 casefold 사용
# ─────────────────────────────────────────────
def _fold(name: str | None) -> str:
    """이름 비교용 casefold 키."""
    return (name or "").casefold()


# ─────────────────────────────────────────────
# 문서 ID 규약 (07 문서·08 source_ids·16 근거·21 Oracle H 공용)
# - team 은 (tournament_id, team_id) 2개, 나머지는 1개
# - award 키는 tournament_id (대회별 수상 문서)
# ─────────────────────────────────────────────
def document_id(kind: str, *keys: str) -> str:
    """`kind:key[:key]` 형식 문서 ID 를 만든다.

    알 수 없는 kind 나 키 개수 불일치는 ValueError — 잘못된 ID 가 조용히 퍼지지 않게.
    """
    expected = DOCUMENT_KINDS.get(kind)
    if expected is None:
        raise ValueError(f"알 수 없는 문서 종류: {kind!r}")
    if len(keys) != expected or not all(keys):
        raise ValueError(f"{kind} 문서 ID 는 키 {expected}개 필요: {keys!r}")
    return ":".join((kind, *keys))


# ─────────────────────────────────────────────
# 팀 최종 성적 (코드·한국어 라벨 단일 출처)
# - standings 1~4위 우선, 아니면 tournament_teams.performance 매핑
# - final·third-place match 가 standings 없이 오면 데이터 모순 → ValueError
# ─────────────────────────────────────────────
def team_result(conn: sqlite3.Connection, tournament_id: str, team_id: str) -> dict | None:
    """팀의 대회 최종 성적 {code, label_ko} 를 반환한다. 팀이 대회에 없으면 None.

    알 수 없는 performance 문자열은 추측해 매핑하지 않고 ValueError(원본 변경 감지).
    """
    team = _one(conn, "SELECT performance FROM tournament_teams WHERE tournament_id = ? AND team_id = ?",
                (tournament_id, team_id))
    if team is None:
        return None
    standing = _one(conn, "SELECT position FROM tournament_standings WHERE tournament_id = ? AND team_id = ?",
                    (tournament_id, team_id))
    if standing is not None and standing["position"] in _STANDING_CODES:
        code = _STANDING_CODES[standing["position"]]
    else:
        code = _PERFORMANCE_CODES.get(team["performance"])
        if code is None:
            raise ValueError(f"알 수 없는 performance(standings 없음): {team['performance']!r} "
                             f"({tournament_id}, {team_id})")
    return {"code": code, "label_ko": RESULT_LABELS_KO[code]}


# ─────────────────────────────────────────────
# dataset_meta 전체
# ─────────────────────────────────────────────
def dataset_meta(conn: sqlite3.Connection) -> dict[str, str]:
    """dataset_meta 테이블을 {key: value} 로 반환한다."""
    return {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM dataset_meta ORDER BY key")}


# ─────────────────────────────────────────────
# 대회 목록 (year 오름차순)
# ─────────────────────────────────────────────
def list_tournaments(conn: sqlite3.Connection) -> list[dict]:
    """모든 대회를 연도순으로 반환한다."""
    return _all(conn, _TOURNAMENT_COLS + " ORDER BY year, tournament_id")


# ─────────────────────────────────────────────
# 대회 하나 (ID)
# ─────────────────────────────────────────────
def get_tournament(conn: sqlite3.Connection, tournament_id: str) -> dict | None:
    """tournament_id 로 대회를 조회한다."""
    return _one(conn, _TOURNAMENT_COLS + " WHERE tournament_id = ?", (tournament_id,))


# ─────────────────────────────────────────────
# 대회 하나 (연도)
# ─────────────────────────────────────────────
def tournament_by_year(conn: sqlite3.Connection, year: int) -> dict | None:
    """연도로 대회를 조회한다(Canonical 에는 남자 대회만 있음)."""
    return _one(conn, _TOURNAMENT_COLS + " WHERE year = ?", (int(year),))


# ─────────────────────────────────────────────
# 대회 최종 순위 (position 순)
# ─────────────────────────────────────────────
def tournament_standings(conn: sqlite3.Connection, tournament_id: str) -> list[dict]:
    """대회 1~4위 순위를 반환한다."""
    return _all(conn, """
        SELECT s.position, s.team_id, t.team_name FROM tournament_standings s
        LEFT JOIN teams t ON t.team_id = s.team_id
        WHERE s.tournament_id = ? ORDER BY s.position""", (tournament_id,))


# ─────────────────────────────────────────────
# 대회 참가팀 (team_name 순)
# ─────────────────────────────────────────────
def tournament_teams(conn: sqlite3.Connection, tournament_id: str) -> list[dict]:
    """대회 참가팀과 원본 performance·경기 수를 반환한다."""
    return _all(conn, """
        SELECT tt.team_id, t.team_name, t.team_code, tt.performance, tt.count_matches
        FROM tournament_teams tt LEFT JOIN teams t ON t.team_id = tt.team_id
        WHERE tt.tournament_id = ? ORDER BY t.team_name, tt.team_id""", (tournament_id,))


# ─────────────────────────────────────────────
# 경기 목록 (선택 필터: 대회·팀·단계)
# - team_id 는 홈·원정 어느 쪽이든 일치
# ─────────────────────────────────────────────
def list_matches(conn: sqlite3.Connection, tournament_id: str | None = None, team_id: str | None = None,
                 stage_name: str | None = None) -> list[dict]:
    """조건에 맞는 경기를 (match_date, match_id) 순으로 반환한다."""
    where, params = [], []
    if tournament_id is not None:
        where.append("m.tournament_id = ?")
        params.append(tournament_id)
    if team_id is not None:
        where.append("(m.home_team_id = ? OR m.away_team_id = ?)")
        params.extend([team_id, team_id])
    if stage_name is not None:
        where.append("m.stage_name = ?")
        params.append(stage_name)
    sql = _MATCH_COLS + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY m.match_date, m.match_id"
    return _all(conn, sql, tuple(params))


# ─────────────────────────────────────────────
# 경기 하나
# ─────────────────────────────────────────────
def get_match(conn: sqlite3.Connection, match_id: str) -> dict | None:
    """match_id 로 경기를 조회한다."""
    return _one(conn, _MATCH_COLS + " WHERE m.match_id = ?", (match_id,))


# ─────────────────────────────────────────────
# 결승전
# ─────────────────────────────────────────────
def final_match(conn: sqlite3.Connection, tournament_id: str) -> dict | None:
    """대회의 stage_name='final' 경기를 반환한다."""
    matches = list_matches(conn, tournament_id=tournament_id, stage_name="final")
    return matches[0] if matches else None


# ─────────────────────────────────────────────
# 경기 중 득점 (승부차기 제외, 시간순)
# ─────────────────────────────────────────────
def match_goals(conn: sqlite3.Connection, match_id: str) -> list[dict]:
    """경기 중 득점(자책골·PK 포함)을 시간순으로 반환한다."""
    return _all(conn, _GOAL_COLS + f"""
        FROM goals g LEFT JOIN teams t ON t.team_id = g.team_id
        LEFT JOIN players p ON p.player_id = g.player_id
        WHERE g.match_id = ? ORDER BY {_GOAL_ORDER}""", (match_id,))


# ─────────────────────────────────────────────
# 승부차기 킥 (kick_id 순)
# ─────────────────────────────────────────────
def match_shootout(conn: sqlite3.Connection, match_id: str) -> list[dict]:
    """승부차기 킥을 순서대로 반환한다(FR-03: goals 와 별도)."""
    return _all(conn, """
        SELECT k.kick_id, k.team_id, t.team_name, k.player_id, p.full_name AS player_name, k.converted
        FROM shootout_kicks k LEFT JOIN teams t ON t.team_id = k.team_id
        LEFT JOIN players p ON p.player_id = k.player_id
        WHERE k.match_id = ? ORDER BY k.kick_id""", (match_id,))


# ─────────────────────────────────────────────
# 팀 하나
# ─────────────────────────────────────────────
def get_team(conn: sqlite3.Connection, team_id: str) -> dict | None:
    """team_id 로 팀을 조회한다."""
    return _one(conn, "SELECT team_id, team_name, team_code, confederation_code FROM teams WHERE team_id = ?",
                (team_id,))


# ─────────────────────────────────────────────
# 팀 이름 정확 일치 검색 (대소문자 무시)
# ─────────────────────────────────────────────
def find_teams_by_name(conn: sqlite3.Connection, name: str) -> list[dict]:
    """이름이 정확히 같은(대소문자 무시) 팀 목록을 반환한다."""
    rows = _all(conn, "SELECT team_id, team_name, team_code, confederation_code FROM teams ORDER BY team_id")
    return [row for row in rows if _fold(row["team_name"]) == _fold(name)]


# ─────────────────────────────────────────────
# 대회 스쿼드 (등록 선수)
# ─────────────────────────────────────────────
def squad(conn: sqlite3.Connection, tournament_id: str, team_id: str) -> list[dict]:
    """대회·팀 등록 선수를 (shirt_number, player_name) 순으로 반환한다."""
    return _all(conn, """
        SELECT s.player_id, p.full_name AS player_name, s.shirt_number, s.position_name, s.position_code
        FROM squads s LEFT JOIN players p ON p.player_id = s.player_id
        WHERE s.tournament_id = ? AND s.team_id = ?
        ORDER BY s.shirt_number, p.full_name, s.player_id""", (tournament_id, team_id))


# ─────────────────────────────────────────────
# 선수 하나
# ─────────────────────────────────────────────
def get_player(conn: sqlite3.Connection, player_id: str) -> dict | None:
    """player_id 로 선수를 조회한다."""
    return _one(conn, "SELECT player_id, given_name, family_name, full_name, birth_date FROM players "
                      "WHERE player_id = ?", (player_id,))


# ─────────────────────────────────────────────
# 선수 이름 정확 일치 검색 (대소문자 무시)
# - 동명이인은 모두 반환 (U-11)
# ─────────────────────────────────────────────
def find_players_by_name(conn: sqlite3.Connection, full_name: str) -> list[dict]:
    """full_name 이 정확히 같은(대소문자 무시) 선수 목록을 반환한다."""
    rows = _all(conn, "SELECT player_id, given_name, family_name, full_name, birth_date FROM players "
                      "ORDER BY player_id")
    return [row for row in rows if _fold(row["full_name"]) == _fold(full_name)]


# ─────────────────────────────────────────────
# 선수의 출전 대회 (등록 기준, year 순)
# ─────────────────────────────────────────────
def player_tournaments(conn: sqlite3.Connection, player_id: str) -> list[dict]:
    """선수가 등록된 대회·팀·등번호를 연도순으로 반환한다."""
    return _all(conn, """
        SELECT s.tournament_id, tr.year, s.team_id, t.team_name, s.shirt_number, s.position_name
        FROM squads s JOIN tournaments tr ON tr.tournament_id = s.tournament_id
        LEFT JOIN teams t ON t.team_id = s.team_id
        WHERE s.player_id = ? ORDER BY tr.year, s.team_id""", (player_id,))


# ─────────────────────────────────────────────
# 선수 출전 요약 (출전 기록 기준, 등록만 하면 0)
# ─────────────────────────────────────────────
def player_appearance_summary(conn: sqlite3.Connection, player_id: str,
                              tournament_id: str | None = None) -> dict:
    """출전 경기 수·선발 수·교체 출전 수를 반환한다."""
    sql = """
        SELECT COUNT(*) AS matches, COALESCE(SUM(a.starter), 0) AS starts,
               COALESCE(SUM(a.substitute), 0) AS sub_appearances
        FROM player_appearances a JOIN matches m ON m.match_id = a.match_id
        WHERE a.player_id = ?"""
    params: tuple = (player_id,)
    if tournament_id is not None:
        sql += " AND m.tournament_id = ?"
        params += (tournament_id,)
    return _one(conn, sql, params)


# ─────────────────────────────────────────────
# 선수 득점 목록
# - 기본은 자책골 제외 (자책골은 상대 팀 득점으로 인정되므로)
# ─────────────────────────────────────────────
def player_goals(conn: sqlite3.Connection, player_id: str, tournament_id: str | None = None,
                 include_own_goals: bool = False) -> list[dict]:
    """선수의 경기 중 득점을 (경기일, 경기, 시간) 순으로 반환한다."""
    sql = _GOAL_COLS + """, g.match_id, m.tournament_id
        FROM goals g JOIN matches m ON m.match_id = g.match_id
        LEFT JOIN teams t ON t.team_id = g.team_id
        LEFT JOIN players p ON p.player_id = g.player_id
        WHERE g.player_id = ?"""
    params: tuple = (player_id,)
    if tournament_id is not None:
        sql += " AND m.tournament_id = ?"
        params += (tournament_id,)
    if not include_own_goals:
        sql += " AND g.own_goal = 0"
    return _all(conn, sql + f" ORDER BY m.match_date, g.match_id, {_GOAL_ORDER}", params)


# ─────────────────────────────────────────────
# 대회 득점 순위
# - 자책골 제외, (goals desc, player_name, player_id)
# ─────────────────────────────────────────────
def top_scorers(conn: sqlite3.Connection, tournament_id: str, limit: int = 10) -> list[dict]:
    """대회 득점 상위 선수를 반환한다."""
    return _all(conn, """
        SELECT g.player_id, p.full_name AS player_name, g.player_team_id AS team_id, t.team_name,
               COUNT(*) AS goals
        FROM goals g JOIN matches m ON m.match_id = g.match_id
        LEFT JOIN players p ON p.player_id = g.player_id
        LEFT JOIN teams t ON t.team_id = g.player_team_id
        WHERE m.tournament_id = ? AND g.own_goal = 0
        GROUP BY g.player_id, g.player_team_id
        ORDER BY goals DESC, player_name, g.player_id LIMIT ?""", (tournament_id, int(limit)))


# ─────────────────────────────────────────────
# 수상자 목록 (선택 필터: 대회·상)
# ─────────────────────────────────────────────
def award_winners(conn: sqlite3.Connection, tournament_id: str | None = None,
                  award_id: str | None = None) -> list[dict]:
    """수상자를 (year, award_id, player_name) 순으로 반환한다."""
    where, params = [], []
    if tournament_id is not None:
        where.append("w.tournament_id = ?")
        params.append(tournament_id)
    if award_id is not None:
        where.append("w.award_id = ?")
        params.append(award_id)
    sql = """
        SELECT w.tournament_id, tr.year, w.award_id, a.award_name, w.player_id, p.full_name AS player_name,
               w.team_id, t.team_name, w.shared
        FROM award_winners w JOIN tournaments tr ON tr.tournament_id = w.tournament_id
        LEFT JOIN awards a ON a.award_id = w.award_id
        LEFT JOIN players p ON p.player_id = w.player_id
        LEFT JOIN teams t ON t.team_id = w.team_id"""
    if where:
        sql += " WHERE " + " AND ".join(where)
    return _all(conn, sql + " ORDER BY tr.year, w.award_id, player_name, w.player_id", tuple(params))


# ─────────────────────────────────────────────
# 대회·팀 감독
# ─────────────────────────────────────────────
def team_managers(conn: sqlite3.Connection, tournament_id: str, team_id: str) -> list[dict]:
    """대회·팀의 감독 목록을 반환한다(공동 감독 가능)."""
    return _all(conn, """
        SELECT ma.manager_id, mg.full_name AS manager_name, mg.country_name
        FROM manager_appointments ma LEFT JOIN managers mg ON mg.manager_id = ma.manager_id
        WHERE ma.tournament_id = ? AND ma.team_id = ?
        ORDER BY manager_name, ma.manager_id""", (tournament_id, team_id))


# ─────────────────────────────────────────────
# 감독의 대회 이력 (year 순)
# ─────────────────────────────────────────────
def manager_tournaments(conn: sqlite3.Connection, manager_id: str) -> list[dict]:
    """감독이 맡은 대회·팀을 연도순으로 반환한다."""
    return _all(conn, """
        SELECT ma.tournament_id, tr.year, ma.team_id, t.team_name
        FROM manager_appointments ma JOIN tournaments tr ON tr.tournament_id = ma.tournament_id
        LEFT JOIN teams t ON t.team_id = ma.team_id
        WHERE ma.manager_id = ? ORDER BY tr.year, ma.team_id""", (manager_id,))


# ─────────────────────────────────────────────
# 대회별 집계 (CLI·리포트·HITL 대조용)
# - goals_in_play 는 자책골·PK 포함, 승부차기 제외 (FR-03)
# ─────────────────────────────────────────────
def tournament_counts(conn: sqlite3.Connection) -> list[dict]:
    """대회별 경기·득점·승부차기·등록·출전 건수를 연도순으로 반환한다."""
    return _all(conn, """
        SELECT tr.tournament_id, tr.year,
          (SELECT COUNT(*) FROM matches m WHERE m.tournament_id = tr.tournament_id) AS matches,
          (SELECT COUNT(*) FROM goals g JOIN matches m ON m.match_id = g.match_id
             WHERE m.tournament_id = tr.tournament_id) AS goals_in_play,
          (SELECT COUNT(*) FROM goals g JOIN matches m ON m.match_id = g.match_id
             WHERE m.tournament_id = tr.tournament_id AND g.own_goal = 1) AS own_goals,
          (SELECT COUNT(*) FROM goals g JOIN matches m ON m.match_id = g.match_id
             WHERE m.tournament_id = tr.tournament_id AND g.penalty = 1) AS penalty_goals,
          (SELECT COUNT(*) FROM shootout_kicks k JOIN matches m ON m.match_id = k.match_id
             WHERE m.tournament_id = tr.tournament_id) AS shootout_kicks,
          (SELECT COALESCE(SUM(k.converted), 0) FROM shootout_kicks k JOIN matches m ON m.match_id = k.match_id
             WHERE m.tournament_id = tr.tournament_id) AS shootout_converted,
          (SELECT COUNT(*) FROM squads s WHERE s.tournament_id = tr.tournament_id) AS squad_players,
          (SELECT COUNT(*) FROM player_appearances a JOIN matches m ON m.match_id = a.match_id
             WHERE m.tournament_id = tr.tournament_id) AS appearances
        FROM tournaments tr ORDER BY tr.year, tr.tournament_id""")


# ─────────────────────────────────────────────
# 엔티티 유형별 건수
# ─────────────────────────────────────────────
def entity_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """tournament·team·player·manager·award 건수를 반환한다."""
    tables: dict[str, Any] = {"tournament": "tournaments", "team": "teams", "player": "players",
                              "manager": "managers", "award": "awards"}
    return {kind: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for kind, table in tables.items()}


# ─────────────────────────────────────────────
# 선수 전체 목록 (player_id 순) — 07 추가
# - 07 player 문서 대상 = players 전 행 (07 spec 4장)
# ─────────────────────────────────────────────
def list_players(conn: sqlite3.Connection) -> list[dict]:
    """모든 선수를 player_id 순으로 반환한다(get_player 와 같은 키)."""
    return _all(conn, "SELECT player_id, given_name, family_name, full_name, birth_date FROM players "
                      "ORDER BY player_id")


# ─────────────────────────────────────────────
# 감독 전체 목록 (manager_id 순) — 07 추가
# ─────────────────────────────────────────────
def list_managers(conn: sqlite3.Connection) -> list[dict]:
    """모든 감독을 manager_id 순으로 반환한다."""
    return _all(conn, "SELECT manager_id, given_name, family_name, full_name, country_name FROM managers "
                      "ORDER BY manager_id")


# ─────────────────────────────────────────────
# 선수 출전 기록 행 (경기일 순) — 07 추가
# - 07 문서 source_record_ids(player_appearances:match_id:player_id) 용
# ─────────────────────────────────────────────
def player_appearances(conn: sqlite3.Connection, player_id: str) -> list[dict]:
    """선수의 출전 기록을 (match_date, match_id) 순으로 반환한다."""
    return _all(conn, """
        SELECT a.match_id, m.tournament_id, a.team_id, a.starter, a.substitute
        FROM player_appearances a JOIN matches m ON m.match_id = a.match_id
        WHERE a.player_id = ? ORDER BY m.match_date, a.match_id""", (player_id,))


# ─────────────────────────────────────────────
# 선수 승부차기 킥 (경기일·kick_id 순) — 07 추가
# - 승부차기는 goals 와 별도 (FR-03)
# ─────────────────────────────────────────────
def player_shootout_kicks(conn: sqlite3.Connection, player_id: str) -> list[dict]:
    """선수의 승부차기 킥을 경기·대회 정보와 함께 반환한다."""
    return _all(conn, """
        SELECT k.kick_id, k.match_id, m.tournament_id, tr.tournament_name, m.match_date,
               ht.team_name AS home_team_name, at.team_name AS away_team_name,
               k.team_id, t.team_name, k.converted
        FROM shootout_kicks k JOIN matches m ON m.match_id = k.match_id
        JOIN tournaments tr ON tr.tournament_id = m.tournament_id
        LEFT JOIN teams t ON t.team_id = k.team_id
        LEFT JOIN teams ht ON ht.team_id = m.home_team_id
        LEFT JOIN teams at ON at.team_id = m.away_team_id
        WHERE k.player_id = ? ORDER BY m.match_date, k.match_id, k.kick_id""", (player_id,))
