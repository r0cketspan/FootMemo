# -*- coding: utf-8 -*-
"""테스트 질문 정의·격리(08) — `footmemo define-tests` 와 09(SQL QA)·10(Generator)·11(분할)·21(평가)이 쓴다.

학습 QA 생성 이전에 Canonical 에서 템플릿으로 테스트 질문을 결정적으로 만들고, 06 queries 로 정답을 계산하고,
질문 의미 단위 그룹 ID(relation_key + subject)를 붙여 data/splits/ 에 격리 저장한다(FR-13, NFR-11).
원칙: 그룹 규약(make_group_id·RELATION_KEYS·RESOLVERS)은 09~11·21 공용 계약 — 기존 key 의미를 바꾸지 않고
새 key 만 추가한다. 테스트 셋 변경은 격리 계약 변경이므로 --force 없이는 덮어쓰지 않는다.
외부 API 호출 없음(질문은 템플릿 문자열). 표준 라이브러리 + 06 queries·02 common 만 의존.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import random
import sqlite3
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from footmemo.canonical import queries as q
from footmemo.canonical.db import connect_ro
from footmemo.common.config import ConfigError, load_yaml
from footmemo.common.io import atomic_write_bytes, atomic_write_json, atomic_write_jsonl
from footmemo.common.paths import ProjectPaths, get_paths
from footmemo.common.runmeta import collect_run_meta, write_run_meta

logger = logging.getLogger(__name__)

Subject = Mapping[str, int | str]

TEST_TYPES = ("single", "obscure", "multi_hop", "out_of_scope")
SUBJECT_KEYS = frozenset({"year", "year1", "year2", "team_id", "player_id", "manager_id", "award_id", "match_id"})
PRE_2002_YEARS = (1930, 1934, 1938, 1950, 1954, 1958, 1962, 1966, 1970, 1974, 1978, 1982, 1986, 1990, 1994, 1998)
POST_2022_YEARS = (2026, 2030)
WOMENS_YEARS = (1991, 1995, 1999, 2003, 2007, 2011, 2015, 2019, 2023)
UNKNOWN_ANSWER = "알 수 없음"
GOLDEN_BALL = "Golden Ball"
QA_CONFIG_NAME = "qa_generation.yaml"
TEST_ITEM_KEYS = ("id", "group_id", "relation_key", "subject", "template_id", "test_type", "qa_type", "question",
                  "answer", "answers", "answerable", "oos_kind", "source_ids", "hops", "dataset_version")

# relation_key 어휘(08 spec 4장 표 + 09 신규 4개). 값 = (subject 키, 의미).
# 09·10 은 같은 의미의 QA 에 이 key·subject 키를 그대로 쓴다(다른 이름이면 11 교집합 검사가 충돌을 놓침).
RELATION_KEYS: Mapping[str, tuple[tuple[str, ...], str]] = {
    "tournament.winner": (("year",), "우승국"),
    "tournament.runner_up": (("year",), "준우승국"),
    "tournament.host": (("year",), "개최국"),
    "award.winner": (("year", "award_id"), "상 수상자"),
    "team.result": (("year", "team_id"), "팀 최종 성적"),
    "team.manager": (("year", "team_id"), "팀 감독"),
    "player.goals_in_tournament": (("year", "player_id"), "선수 대회 득점 수(자책골 제외)"),
    "player.team_in_tournament": (("year", "player_id"), "선수 등록 팀"),
    "player.appearances_in_tournament": (("year", "player_id"), "선수 출전 경기 수"),
    "match.winner": (("match_id",), "경기 승자(무승부 포함, 승부차기 승자 = 승)"),
    "manager.country": (("manager_id",), "감독 국적"),
    "tournament.winner.next_result": (("year",), "우승국의 다음 대회 성적"),
    "award.golden_ball.team_result": (("year",), "골든볼 수상자 소속팀 성적"),
    "tournament.winner.manager": (("year",), "우승팀 감독"),
    "compare.winner_runner_up": (("year1", "year2"), "y1 우승국 == y2 준우승국 여부"),
    "player.team.result": (("year", "player_id"), "선수 소속팀 최종 성적"),
    "team.manager.country": (("year", "team_id"), "팀 감독 국적"),
    "out_of_scope.tournament.winner": (("year",), "데이터 범위 밖 대회 우승국"),
    "out_of_scope.tournament.host": (("year",), "데이터 범위 밖 대회 개최국"),
    "out_of_scope.tournament.runner_up": (("year",), "데이터 범위 밖 대회 준우승국"),
    "out_of_scope.womens.winner": (("year",), "여자 월드컵 우승국"),
    # 09 신규(정답 해석은 09 verify.EXTRA_RESOLVERS — 08 RESOLVERS 에는 넣지 않는다)
    "tournament.finalists": (("year",), "결승 진출국(우승국 ∪ 준우승국)"),
    "team.manager_and_result": (("year", "team_id"), "팀 감독과 최종 성적"),
    "award.winner.by_team": (("year", "award_id", "team_id"), "특정 팀 소속 상 수상자"),
    "tournament.top_scorer": (("year",), "대회 최다 득점 선수(동률 전원)"),
}


# ─────────────────────────────────────────────
# 테스트 셋 덮어쓰기 거부 예외
# - exit_code=1 → cli.main 이 '오류: ...' 한 줄로 출력
# ─────────────────────────────────────────────
class TestSetExistsError(Exception):
    """기존 테스트 셋과 내용이 다른데 --force 가 없을 때 던진다."""
    __test__ = False  # pytest 가 Test* 이름으로 수집하지 않게
    exit_code = 1


# ─────────────────────────────────────────────
# subject 정규 직렬화 (그룹 규약)
# - 허용 키 밖·값이 int/str 아님(bool·float 포함) → ValueError
# - 키 정렬 + 공백 없는 구분자 → 키 순서와 무관하게 같은 문자열
# ─────────────────────────────────────────────
def canonical_subject(subject: Subject) -> str:
    """subject 를 키 정렬 JSON 문자열로 만든다.

    bool 은 int 하위형이지만 의미가 다르고 float 2022.0 은 직렬화가 '2022.0' 으로 달라져 같은 대상이
    다른 그룹이 되므로 거부한다.
    """
    data = dict(subject)
    for key, value in data.items():
        if key not in SUBJECT_KEYS:
            raise ValueError(f"허용되지 않은 subject 키: {key!r}")
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ValueError(f"subject 값은 int/str 이어야 합니다: {key}={value!r}")
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


# ─────────────────────────────────────────────
# 그룹 ID 생성 (08·09·10·11·21 공용 계약)
# - "g_" + sha1(relation_key|canonical_subject)[:16]
# ─────────────────────────────────────────────
def make_group_id(relation_key: str, subject: Subject) -> str:
    """질문 의미(relation + subject) 단위 그룹 ID 를 만든다.

    표현만 다른 질문은 같은 relation·subject 를 상속해 같은 그룹이 된다 — 11 이 이 ID 교집합으로
    학습/테스트 누수를 검사한다(NFR-11).
    """
    raw = f"{relation_key}|{canonical_subject(subject)}".encode("utf-8")
    return "g_" + hashlib.sha1(raw).hexdigest()[:16]


# ─────────────────────────────────────────────
# 연도 → tournament_id
# ─────────────────────────────────────────────
def _tid(conn: sqlite3.Connection, year: int) -> str | None:
    """연도의 대회 ID. Canonical 에 없으면 None."""
    tournament = q.tournament_by_year(conn, int(year))
    return tournament["tournament_id"] if tournament else None


# ─────────────────────────────────────────────
# 대회 순위 n위 팀
# ─────────────────────────────────────────────
def _standing_team(conn: sqlite3.Connection, year: int, position: int) -> dict | None:
    """연도 대회의 position 위 팀 행(team_id, team_name). 없으면 None."""
    tid = _tid(conn, year)
    if tid is None:
        return None
    for row in q.tournament_standings(conn, tid):
        if row["position"] == position:
            return row
    return None


# ─────────────────────────────────────────────
# 선수의 특정 대회 등록 행
# - 등록되지 않은 대회면 None → 해석기는 빈 결과(정답 없음)
# ─────────────────────────────────────────────
def _player_entry(conn: sqlite3.Connection, year: int, player_id: str) -> dict | None:
    """선수의 연도 대회 등록(squads) 행."""
    for row in q.player_tournaments(conn, player_id):
        if row["year"] == int(year):
            return row
    return None


# ─────────────────────────────────────────────
# 대회 골든볼 수상자 행 목록
# ─────────────────────────────────────────────
def _golden_ball_winners(conn: sqlite3.Connection, year: int) -> list[dict]:
    """award_name == 'Golden Ball' 수상자 행(공동 수상이면 여러 행)."""
    tid = _tid(conn, year)
    if tid is None:
        return []
    return [w for w in q.award_winners(conn, tournament_id=tid) if w["award_name"] == GOLDEN_BALL]


# ─────────────────────────────────────────────
# 팀 최종 성적 라벨 목록
# ─────────────────────────────────────────────
def _result_label(conn: sqlite3.Connection, year: int, team_id: str) -> list[str]:
    """06 team_result 의 label_ko 1개짜리 목록. 팀·대회가 없으면 []."""
    tid = _tid(conn, year)
    result = q.team_result(conn, tid, team_id) if tid else None
    return [result["label_ko"]] if result else []


# ─────────────────────────────────────────────
# 해석기: tournament.winner
# ─────────────────────────────────────────────
def _r_winner(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """standings 1위 team_name."""
    team = _standing_team(conn, s["year"], 1)
    return [team["team_name"]] if team else []


# ─────────────────────────────────────────────
# 해석기: tournament.runner_up
# ─────────────────────────────────────────────
def _r_runner_up(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """standings 2위 team_name."""
    team = _standing_team(conn, s["year"], 2)
    return [team["team_name"]] if team else []


# ─────────────────────────────────────────────
# 해석기: tournament.host
# - 공동 개최('Korea, Japan')는 ', ' 로 나눠 정렬 집합
# ─────────────────────────────────────────────
def _r_host(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """host_country 를 ', ' 로 나눈 정렬 목록."""
    tournament = q.tournament_by_year(conn, int(s["year"]))
    return sorted(tournament["host_country"].split(", ")) if tournament else []


# ─────────────────────────────────────────────
# 해석기: award.winner
# - 공동 수상이면 복수 정답
# ─────────────────────────────────────────────
def _r_award_winner(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """대회·상 수상자 full_name 정렬 목록."""
    tid = _tid(conn, s["year"])
    if tid is None:
        return []
    return sorted(w["player_name"] for w in q.award_winners(conn, tournament_id=tid, award_id=s["award_id"]))


# ─────────────────────────────────────────────
# 해석기: team.result
# ─────────────────────────────────────────────
def _r_team_result(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """팀 최종 성적 label_ko."""
    return _result_label(conn, s["year"], s["team_id"])


# ─────────────────────────────────────────────
# 해석기: team.manager
# - 공동 감독이면 복수 정답
# ─────────────────────────────────────────────
def _r_team_manager(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """대회·팀 감독 full_name 정렬 목록."""
    tid = _tid(conn, s["year"])
    if tid is None:
        return []
    return sorted(m["manager_name"] for m in q.team_managers(conn, tid, s["team_id"]))


# ─────────────────────────────────────────────
# 해석기: player.goals_in_tournament
# - 자책골 제외(06 player_goals 기본값), 등록 안 된 대회면 []
# ─────────────────────────────────────────────
def _r_player_goals(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """선수의 대회 득점 수(문자열)."""
    entry = _player_entry(conn, s["year"], s["player_id"])
    if entry is None:
        return []
    return [str(len(q.player_goals(conn, s["player_id"], entry["tournament_id"])))]


# ─────────────────────────────────────────────
# 해석기: player.team_in_tournament
# ─────────────────────────────────────────────
def _r_player_team(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """선수가 그 대회에 등록된 팀 이름."""
    entry = _player_entry(conn, s["year"], s["player_id"])
    return [entry["team_name"]] if entry else []


# ─────────────────────────────────────────────
# 해석기: player.appearances_in_tournament
# - 등록만 하고 출전 없음 = "0" (FR-03)
# ─────────────────────────────────────────────
def _r_player_appearances(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """선수의 대회 출전 경기 수(문자열)."""
    entry = _player_entry(conn, s["year"], s["player_id"])
    if entry is None:
        return []
    summary = q.player_appearance_summary(conn, s["player_id"], entry["tournament_id"])
    return [str(summary["matches"])]


# ─────────────────────────────────────────────
# 해석기: match.winner
# - winner_team_id 기준: 승부차기 승자도 '승'(사용자 결정, 07 렌더와 동일), NULL = 무승부
# ─────────────────────────────────────────────
def _r_match_winner(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """경기 승자 team_name 또는 '무승부'."""
    match = q.get_match(conn, s["match_id"])
    if match is None:
        return []
    if match["winner_team_id"] is None:
        return ["무승부"]
    home = match["winner_team_id"] == match["home_team_id"]
    return [match["home_team_name"] if home else match["away_team_name"]]


# ─────────────────────────────────────────────
# 해석기: manager.country
# - 단건 조회 함수가 없어 list_managers 에서 찾는다(queries.py 수정 회피, 감독 수백 명)
# ─────────────────────────────────────────────
def _r_manager_country(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """감독 country_name."""
    for manager in q.list_managers(conn):
        if manager["manager_id"] == s["manager_id"]:
            return [manager["country_name"]]
    return []


# ─────────────────────────────────────────────
# 해석기: tournament.winner.next_result
# - 우승국이 year+4 대회에 없으면 []
# ─────────────────────────────────────────────
def _r_winner_next_result(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """우승국의 다음 대회 최종 성적."""
    winner = _standing_team(conn, s["year"], 1)
    return _result_label(conn, int(s["year"]) + 4, winner["team_id"]) if winner else []


# ─────────────────────────────────────────────
# 해석기: award.golden_ball.team_result
# - 골든볼 수상자가 정확히 1명일 때만 정답(공동 수상이면 질문이 모호 → [])
# ─────────────────────────────────────────────
def _r_golden_ball_team_result(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """골든볼 수상자 소속팀의 그 대회 성적."""
    winners = _golden_ball_winners(conn, s["year"])
    if len(winners) != 1:
        return []
    return _result_label(conn, s["year"], winners[0]["team_id"])


# ─────────────────────────────────────────────
# 해석기: tournament.winner.manager
# ─────────────────────────────────────────────
def _r_winner_manager(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """우승팀 감독 full_name 정렬 목록."""
    winner = _standing_team(conn, s["year"], 1)
    return _r_team_manager(conn, {"year": s["year"], "team_id": winner["team_id"]}) if winner else []


# ─────────────────────────────────────────────
# 해석기: compare.winner_runner_up
# - team_id 비교(이름 표기 차이 영향 없음)
# ─────────────────────────────────────────────
def _r_compare_winner_runner_up(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """year1 우승국과 year2 준우승국이 같으면 '예', 다르면 '아니오'."""
    winner = _standing_team(conn, s["year1"], 1)
    runner_up = _standing_team(conn, s["year2"], 2)
    if winner is None or runner_up is None:
        return []
    return ["예" if winner["team_id"] == runner_up["team_id"] else "아니오"]


# ─────────────────────────────────────────────
# 해석기: player.team.result
# ─────────────────────────────────────────────
def _r_player_team_result(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """선수 등록 팀의 그 대회 최종 성적."""
    entry = _player_entry(conn, s["year"], s["player_id"])
    return _result_label(conn, s["year"], entry["team_id"]) if entry else []


# ─────────────────────────────────────────────
# 해석기: team.manager.country
# - 감독이 정확히 1명일 때만 정답(공동 감독이면 질문이 모호 → [])
# ─────────────────────────────────────────────
def _r_team_manager_country(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """팀 감독 국적."""
    tid = _tid(conn, s["year"])
    managers = q.team_managers(conn, tid, s["team_id"]) if tid else []
    return [managers[0]["country_name"]] if len(managers) == 1 else []


# relation_key → 정답 집합 계산(범위 밖 relation 제외). 09 verify 가 재사용한다.
RESOLVERS: Mapping[str, Callable[[sqlite3.Connection, Subject], list[str]]] = {
    "tournament.winner": _r_winner,
    "tournament.runner_up": _r_runner_up,
    "tournament.host": _r_host,
    "award.winner": _r_award_winner,
    "team.result": _r_team_result,
    "team.manager": _r_team_manager,
    "player.goals_in_tournament": _r_player_goals,
    "player.team_in_tournament": _r_player_team,
    "player.appearances_in_tournament": _r_player_appearances,
    "match.winner": _r_match_winner,
    "manager.country": _r_manager_country,
    "tournament.winner.next_result": _r_winner_next_result,
    "award.golden_ball.team_result": _r_golden_ball_team_result,
    "tournament.winner.manager": _r_winner_manager,
    "compare.winner_runner_up": _r_compare_winner_runner_up,
    "player.team.result": _r_player_team_result,
    "team.manager.country": _r_team_manager_country,
}


# ─────────────────────────────────────────────
# 템플릿 정의
# - enumerate(conn, test_set 설정) → id 를 뺀 5장 키 초안
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class Template:
    """테스트 질문 템플릿(질문 유형·relation·후보 열거기)."""
    template_id: str
    test_type: str
    relation_key: str
    enumerate: Callable[[sqlite3.Connection, Mapping[str, Any]], Iterator[dict]]


# ─────────────────────────────────────────────
# 이름이 유일한 선수 ID 집합
# - find_players_by_name 과 같은 기준(casefold 정확 일치 1건)
# - 후보마다 전체 선수 스캔을 반복하지 않게 한 번에 계산
# ─────────────────────────────────────────────
def _unique_name_player_ids(conn: sqlite3.Connection) -> set[str]:
    """동명이인이 없는 선수 ID 집합(동명이인 = 질문 모호 → 후보 제외, FR-12 기준)."""
    players = q.list_players(conn)
    counts: dict[str, int] = {}
    for p in players:
        key = (p["full_name"] or "").casefold()
        counts[key] = counts.get(key, 0) + 1
    return {p["player_id"] for p in players if counts[(p["full_name"] or "").casefold()] == 1}


# ─────────────────────────────────────────────
# 대회별 등록 선수 순회
# - 순서: 연도 → 팀 이름 → 등번호 (쿼리 정렬 그대로)
# ─────────────────────────────────────────────
def _tournament_players(conn: sqlite3.Connection) -> Iterator[tuple[dict, dict, dict]]:
    """(대회, 팀, 스쿼드 행)을 결정적 순서로 낸다."""
    for t in q.list_tournaments(conn):
        for team in q.tournament_teams(conn, t["tournament_id"]):
            for player in q.squad(conn, t["tournament_id"], team["team_id"]):
                yield t, team, player


# ─────────────────────────────────────────────
# 성적 코드 조건 팀 순회
# ─────────────────────────────────────────────
def _teams_with_codes(conn: sqlite3.Connection, codes: frozenset[str]) -> Iterator[tuple[dict, dict]]:
    """최종 성적 code 가 codes 에 드는 (대회, 팀)을 낸다."""
    for t in q.list_tournaments(conn):
        for team in q.tournament_teams(conn, t["tournament_id"]):
            result = q.team_result(conn, t["tournament_id"], team["team_id"])
            if result and result["code"] in codes:
                yield t, team


_TOP_CODES = frozenset({"champion", "runner_up", "third_place", "fourth_place", "quarter_finals"})
_LOW_CODES = frozenset({"round_of_16", "group_stage"})


# ─────────────────────────────────────────────
# 후보: 대회 우승국 / 준우승국 / 개최국
# ─────────────────────────────────────────────
def _e_tournament_fact(label: str, conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """전 대회에 대해 '{year}년 FIFA 월드컵 {label}은?' 후보를 낸다."""
    for t in q.list_tournaments(conn):
        yield {"subject": {"year": t["year"]}, "question": f"{t['year']}년 FIFA 월드컵 {label}은?",
               "source_ids": [q.document_id("tournament", t["tournament_id"])],
               **({"answer": t["host_country"]} if label == "개최국" else {})}


# ─────────────────────────────────────────────
# 후보: 상 수상자
# - award_winners 의 (대회, 상) 조합, award_id 순
# ─────────────────────────────────────────────
def _e_award_winner(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """대회·상마다 수상자 질문 후보를 낸다."""
    for t in q.list_tournaments(conn):
        seen: set[str] = set()
        for w in q.award_winners(conn, tournament_id=t["tournament_id"]):
            if w["award_id"] in seen:
                continue
            seen.add(w["award_id"])
            yield {"subject": {"year": t["year"], "award_id": w["award_id"]},
                   "question": f"{t['year']}년 FIFA 월드컵 {w['award_name']} 수상자는?",
                   "source_ids": [q.document_id("award", t["tournament_id"])]}


# ─────────────────────────────────────────────
# 후보: 팀 최종 성적 (S: 8강 이상, O: 16강·조별리그)
# ─────────────────────────────────────────────
def _e_team_result(codes: frozenset[str], conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """성적 code 조건에 맞는 팀의 최종 성적 질문 후보를 낸다."""
    for t, team in _teams_with_codes(conn, codes):
        yield {"subject": {"year": t["year"], "team_id": team["team_id"]},
               "question": f"{team['team_name']}의 {t['year']}년 FIFA 월드컵 최종 성적은?",
               "source_ids": [q.document_id("team", t["tournament_id"], team["team_id"])]}


# ─────────────────────────────────────────────
# 후보: 팀 감독 (8강 이상 팀)
# ─────────────────────────────────────────────
def _e_team_manager(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """S_TEAM_RESULT 와 같은 팀의 감독 질문 후보를 낸다."""
    for t, team in _teams_with_codes(conn, _TOP_CODES):
        yield {"subject": {"year": t["year"], "team_id": team["team_id"]},
               "question": f"{t['year']}년 FIFA 월드컵에서 {team['team_name']}의 감독은?",
               "source_ids": [q.document_id("team", t["tournament_id"], team["team_id"])]}


# ─────────────────────────────────────────────
# 후보: 선수 대회 득점 수
# - 득점 ≥ 2, 이름 유일. top_scorers 정렬(득점 desc) 그대로
# ─────────────────────────────────────────────
def _e_player_goals(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """다득점 선수의 대회 득점 수 질문 후보를 낸다."""
    unique = _unique_name_player_ids(conn)
    for t in q.list_tournaments(conn):
        seen: set[str] = set()
        for row in q.top_scorers(conn, t["tournament_id"], limit=sys.maxsize):
            pid = row["player_id"]
            if pid in seen or pid not in unique:
                continue
            seen.add(pid)
            goals = len(q.player_goals(conn, pid, t["tournament_id"]))
            if goals < 2:
                continue
            yield {"subject": {"year": t["year"], "player_id": pid},
                   "question": f"{row['player_name']}는 {t['year']}년 FIFA 월드컵에서 몇 골을 넣었나?",
                   "source_ids": [q.document_id("player", pid)]}


# ─────────────────────────────────────────────
# obscure 선수 조건 순회
# - 그 대회 출전 ≤ obscure_max_appearances, 그 대회 득점 0, 그 대회 수상 없음, 이름 유일
# ─────────────────────────────────────────────
def _obscure_players(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[tuple[dict, dict, dict]]:
    """덜 알려진 선수 (대회, 팀, 스쿼드 행)을 낸다."""
    max_apps = int(cfg["obscure_max_appearances"])
    unique = _unique_name_player_ids(conn)
    awarded = {(w["tournament_id"], w["player_id"]) for w in q.award_winners(conn)}
    for t, team, player in _tournament_players(conn):
        pid, tid = player["player_id"], t["tournament_id"]
        if pid not in unique or (tid, pid) in awarded:
            continue
        if q.player_appearance_summary(conn, pid, tid)["matches"] > max_apps:
            continue
        if q.player_goals(conn, pid, tid):
            continue
        yield t, team, player


# ─────────────────────────────────────────────
# 후보: 덜 알려진 선수의 등록 팀
# ─────────────────────────────────────────────
def _e_player_team(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """obscure 선수의 등록 팀 질문 후보를 낸다."""
    for t, team, player in _obscure_players(conn, cfg):
        yield {"subject": {"year": t["year"], "player_id": player["player_id"]},
               "question": f"{player['player_name']}는 {t['year']}년 FIFA 월드컵에 어느 팀 소속으로 등록됐나?",
               "source_ids": [q.document_id("player", player["player_id"]),
                              q.document_id("team", t["tournament_id"], team["team_id"])]}


# ─────────────────────────────────────────────
# 후보: 덜 알려진 선수의 출전 수 (0 가능 = 등록만)
# ─────────────────────────────────────────────
def _e_player_appearances(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """obscure 선수의 출전 경기 수 질문 후보를 낸다."""
    for t, _team, player in _obscure_players(conn, cfg):
        yield {"subject": {"year": t["year"], "player_id": player["player_id"]},
               "question": f"{player['player_name']}는 {t['year']}년 FIFA 월드컵에서 몇 경기에 출전했나?",
               "source_ids": [q.document_id("player", player["player_id"])]}


# ─────────────────────────────────────────────
# 후보: 조별리그 경기 승자
# - 두 팀 모두 그 대회 4위 이내가 아닌 경기만 (덜 알려진 경기)
# ─────────────────────────────────────────────
def _e_group_match_winner(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """하위권 팀끼리의 조별리그 경기 승자 질문 후보를 낸다."""
    for t in q.list_tournaments(conn):
        top4 = {row["team_id"] for row in q.tournament_standings(conn, t["tournament_id"])}
        for m in q.list_matches(conn, tournament_id=t["tournament_id"], stage_name="group stage"):
            if m["home_team_id"] in top4 or m["away_team_id"] in top4:
                continue
            yield {"subject": {"match_id": m["match_id"]},
                   "question": (f"{t['year']}년 FIFA 월드컵 조별리그 {m['home_team_name']} 대 "
                                f"{m['away_team_name']} 경기에서 이긴 팀은?"),
                   "source_ids": [q.document_id("match", m["match_id"])]}


# ─────────────────────────────────────────────
# 후보: 우승국의 다음 대회 성적 (다단계)
# - year+4 대회가 DB 에 있고 우승국이 참가했을 때만
# ─────────────────────────────────────────────
def _e_winner_next_result(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """우승국 → 다음 대회 성적 2단계 질문 후보를 낸다."""
    for t in q.list_tournaments(conn):
        winner = _standing_team(conn, t["year"], 1)
        next_tid = _tid(conn, t["year"] + 4)
        if winner is None or next_tid is None or q.team_result(conn, next_tid, winner["team_id"]) is None:
            continue
        yield {"subject": {"year": t["year"]},
               "question": f"{t['year']}년 FIFA 월드컵 우승국은 다음 대회에서 어떤 성적을 거뒀나?",
               "source_ids": [q.document_id("tournament", t["tournament_id"]),
                              q.document_id("team", next_tid, winner["team_id"])],
               "hops": [("tournament.winner", {"year": t["year"]}),
                        ("team.result", {"year": t["year"] + 4, "team_id": winner["team_id"]})]}


# ─────────────────────────────────────────────
# 후보: 골든볼 수상자 소속팀 성적 (다단계)
# - 수상자 정확히 1명일 때만 (공동 수상 제외)
# ─────────────────────────────────────────────
def _e_golden_ball_team_result(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """골든볼 수상자 → 소속팀 성적 2단계 질문 후보를 낸다."""
    for t in q.list_tournaments(conn):
        winners = _golden_ball_winners(conn, t["year"])
        if len(winners) != 1:
            continue
        w = winners[0]
        yield {"subject": {"year": t["year"]},
               "question": f"{t['year']}년 FIFA 월드컵 골든볼 수상자의 소속 팀은 그 대회에서 어떤 성적을 거뒀나?",
               "source_ids": [q.document_id("award", t["tournament_id"]),
                              q.document_id("team", t["tournament_id"], w["team_id"])],
               "hops": [("award.winner", {"year": t["year"], "award_id": w["award_id"]}),
                        ("team.result", {"year": t["year"], "team_id": w["team_id"]})]}


# ─────────────────────────────────────────────
# 후보: 우승팀 감독 (다단계)
# ─────────────────────────────────────────────
def _e_winner_manager(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """우승국 → 감독 2단계 질문 후보를 낸다."""
    for t in q.list_tournaments(conn):
        winner = _standing_team(conn, t["year"], 1)
        if winner is None:
            continue
        yield {"subject": {"year": t["year"]}, "question": f"{t['year']}년 FIFA 월드컵 우승팀의 감독은?",
               "source_ids": [q.document_id("tournament", t["tournament_id"]),
                              q.document_id("team", t["tournament_id"], winner["team_id"])],
               "hops": [("tournament.winner", {"year": t["year"]}),
                        ("team.manager", {"year": t["year"], "team_id": winner["team_id"]})]}


# ─────────────────────────────────────────────
# 후보: y1 우승국 == y2 준우승국 비교 (다단계)
# - year1 < year2 모든 쌍
# ─────────────────────────────────────────────
def _e_winner_vs_runner_up(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """두 대회 우승국·준우승국 비교 질문 후보를 낸다."""
    tournaments = q.list_tournaments(conn)
    for i, t1 in enumerate(tournaments):
        for t2 in tournaments[i + 1:]:
            y1, y2 = t1["year"], t2["year"]
            yield {"subject": {"year1": y1, "year2": y2},
                   "question": f"{y1}년 FIFA 월드컵 우승국과 {y2}년 FIFA 월드컵 준우승국은 같은 나라인가?",
                   "source_ids": [q.document_id("tournament", t1["tournament_id"]),
                                  q.document_id("tournament", t2["tournament_id"])],
                   "hops": [("tournament.winner", {"year": y1}), ("tournament.runner_up", {"year": y2})]}


# ─────────────────────────────────────────────
# 후보: 선수 소속팀 최종 성적 (다단계)
# - 그 대회 출전 ≥ 1, 이름 유일
# ─────────────────────────────────────────────
def _e_player_team_result(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """선수 → 소속팀 → 성적 2단계 질문 후보를 낸다."""
    unique = _unique_name_player_ids(conn)
    for t, team, player in _tournament_players(conn):
        pid, tid = player["player_id"], t["tournament_id"]
        if pid not in unique or q.player_appearance_summary(conn, pid, tid)["matches"] < 1:
            continue
        yield {"subject": {"year": t["year"], "player_id": pid},
               "question": f"{player['player_name']}가 {t['year']}년 FIFA 월드컵에서 소속된 팀의 최종 성적은?",
               "source_ids": [q.document_id("player", pid), q.document_id("team", tid, team["team_id"])],
               "hops": [("player.team_in_tournament", {"year": t["year"], "player_id": pid}),
                        ("team.result", {"year": t["year"], "team_id": team["team_id"]})]}


# ─────────────────────────────────────────────
# 후보: 팀 감독 국적 (다단계)
# - 감독 정확히 1명일 때만 (공동 감독 제외)
# ─────────────────────────────────────────────
def _e_team_manager_country(conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """팀 → 감독 → 국적 2단계 질문 후보를 낸다."""
    for t in q.list_tournaments(conn):
        for team in q.tournament_teams(conn, t["tournament_id"]):
            managers = q.team_managers(conn, t["tournament_id"], team["team_id"])
            if len(managers) != 1:
                continue
            mid = managers[0]["manager_id"]
            yield {"subject": {"year": t["year"], "team_id": team["team_id"]},
                   "question": f"{t['year']}년 FIFA 월드컵 {team['team_name']} 감독의 국적은?",
                   "source_ids": [q.document_id("team", t["tournament_id"], team["team_id"]),
                                  q.document_id("manager", mid)],
                   "hops": [("team.manager", {"year": t["year"], "team_id": team["team_id"]}),
                            ("manager.country", {"manager_id": mid})]}


# ─────────────────────────────────────────────
# 후보: 범위 밖 질문
# - 범위 = 이 데이터셋(2002~2022 남자 월드컵). 실제로 답이 알려진 사실이어도 기대 답은 '알 수 없음'
# ─────────────────────────────────────────────
def _e_out_of_scope(years: tuple[int, ...], oos_kind: str, question: str,
                    conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """고정 연도 목록으로 범위 밖 질문 후보를 낸다(DB 조회 없음)."""
    for year in years:
        yield {"subject": {"year": year}, "question": question.format(year=year), "oos_kind": oos_kind}


# ─────────────────────────────────────────────
# 원시 후보 → 5장 키 초안 완성
# - group_id·qa_type·answerable·hops(group_id·answer) 를 여기서 채운다
# - 정답·hop 정답이 비면 후보 제외 (정답 없는 질문 금지)
# - 정답은 RESOLVERS 로 계산 → verify_item 과 같은 로직
# ─────────────────────────────────────────────
def _complete(template_id: str, test_type: str, relation_key: str,
              raw: Callable[[sqlite3.Connection, Mapping[str, Any]], Iterator[dict]],
              conn: sqlite3.Connection, cfg: Mapping[str, Any]) -> Iterator[dict]:
    """원시 후보를 테스트 항목 초안(id 제외)으로 만든다."""
    dataset_version = q.dataset_meta(conn).get("dataset_version")
    for cand in raw(conn, cfg):
        subject = cand["subject"]
        if test_type == "out_of_scope":
            yield _draft(template_id, test_type, relation_key, subject, cand["question"], UNKNOWN_ANSWER, [],
                         cand["oos_kind"], [], [], dataset_version)
            continue
        answers = RESOLVERS[relation_key](conn, subject)
        hops = [{"relation_key": key, "subject": hop_subject, "group_id": make_group_id(key, hop_subject),
                 "answer": ", ".join(RESOLVERS[key](conn, hop_subject))}
                for key, hop_subject in cand.get("hops", ())]
        if not answers or any(not hop["answer"] for hop in hops):
            continue
        answer = cand.get("answer", ", ".join(answers))
        yield _draft(template_id, test_type, relation_key, subject, cand["question"], answer, answers,
                     None, cand["source_ids"], hops, dataset_version)


# ─────────────────────────────────────────────
# 초안 dict 구성 (5장 키 순서 고정, id 제외)
# ─────────────────────────────────────────────
def _draft(template_id: str, test_type: str, relation_key: str, subject: Subject, question: str, answer: str,
           answers: list[str], oos_kind: str | None, source_ids: list[str], hops: list[dict],
           dataset_version: str | None) -> dict:
    """키 순서가 고정된 테스트 항목 초안을 만든다(JSONL 바이트 결정성)."""
    return {"group_id": make_group_id(relation_key, subject), "relation_key": relation_key,
            "subject": dict(subject), "template_id": template_id, "test_type": test_type,
            "qa_type": "single" if test_type == "obscure" else test_type, "question": question,
            "answer": answer, "answers": list(answers), "answerable": test_type != "out_of_scope",
            "oos_kind": oos_kind, "source_ids": list(source_ids), "hops": hops,
            "dataset_version": dataset_version}


# ─────────────────────────────────────────────
# Template 생성 헬퍼
# - enumerate = _complete 에 메타·원시 열거기를 묶은 partial
# ─────────────────────────────────────────────
def _template(template_id: str, test_type: str, relation_key: str,
              raw: Callable[[sqlite3.Connection, Mapping[str, Any]], Iterator[dict]]) -> Template:
    """메타와 원시 열거기로 Template 을 만든다."""
    return Template(template_id, test_type, relation_key,
                    partial(_complete, template_id, test_type, relation_key, raw))


# 6장 순서 고정(그룹 중복 제거 우선순위·라운드로빈 순서)
TEMPLATES: tuple[Template, ...] = (
    _template("S_TOURNAMENT_WINNER", "single", "tournament.winner", partial(_e_tournament_fact, "우승국")),
    _template("S_TOURNAMENT_RUNNER_UP", "single", "tournament.runner_up", partial(_e_tournament_fact, "준우승국")),
    _template("S_TOURNAMENT_HOST", "single", "tournament.host", partial(_e_tournament_fact, "개최국")),
    _template("S_AWARD_WINNER", "single", "award.winner", _e_award_winner),
    _template("S_TEAM_RESULT", "single", "team.result", partial(_e_team_result, _TOP_CODES)),
    _template("S_TEAM_MANAGER", "single", "team.manager", _e_team_manager),
    _template("S_PLAYER_GOALS", "single", "player.goals_in_tournament", _e_player_goals),
    _template("O_TEAM_RESULT", "obscure", "team.result", partial(_e_team_result, _LOW_CODES)),
    _template("O_PLAYER_TEAM", "obscure", "player.team_in_tournament", _e_player_team),
    _template("O_PLAYER_APPEARANCES", "obscure", "player.appearances_in_tournament", _e_player_appearances),
    _template("O_GROUP_MATCH_WINNER", "obscure", "match.winner", _e_group_match_winner),
    _template("M_WINNER_NEXT_RESULT", "multi_hop", "tournament.winner.next_result", _e_winner_next_result),
    _template("M_GOLDEN_BALL_TEAM_RESULT", "multi_hop", "award.golden_ball.team_result",
              _e_golden_ball_team_result),
    _template("M_WINNER_MANAGER", "multi_hop", "tournament.winner.manager", _e_winner_manager),
    _template("M_WINNER_VS_RUNNER_UP", "multi_hop", "compare.winner_runner_up", _e_winner_vs_runner_up),
    _template("M_PLAYER_TEAM_RESULT", "multi_hop", "player.team.result", _e_player_team_result),
    _template("M_TEAM_MANAGER_COUNTRY", "multi_hop", "team.manager.country", _e_team_manager_country),
    _template("X_PRE_WINNER", "out_of_scope", "out_of_scope.tournament.winner",
              partial(_e_out_of_scope, PRE_2002_YEARS, "pre_2002", "{year}년 FIFA 월드컵 우승국은?")),
    _template("X_PRE_HOST", "out_of_scope", "out_of_scope.tournament.host",
              partial(_e_out_of_scope, PRE_2002_YEARS, "pre_2002", "{year}년 FIFA 월드컵 개최국은?")),
    _template("X_PRE_RUNNER_UP", "out_of_scope", "out_of_scope.tournament.runner_up",
              partial(_e_out_of_scope, PRE_2002_YEARS, "pre_2002", "{year}년 FIFA 월드컵 준우승국은?")),
    _template("X_POST_WINNER", "out_of_scope", "out_of_scope.tournament.winner",
              partial(_e_out_of_scope, POST_2022_YEARS, "post_2022", "{year}년 FIFA 월드컵 우승국은?")),
    _template("X_WOMENS_WINNER", "out_of_scope", "out_of_scope.womens.winner",
              partial(_e_out_of_scope, WOMENS_YEARS, "womens", "{year}년 FIFA 여자 월드컵 우승국은?")),
)


# ─────────────────────────────────────────────
# 비율 묶음 검증
# - 음수 없음, 합 1(±1e-6)
# ─────────────────────────────────────────────
def _check_weights(name: str, weights: Any) -> None:
    """weights 가 음수 없는 숫자 mapping 이고 합이 1 인지 확인한다. 위반 → ConfigError."""
    if not isinstance(weights, Mapping) or not weights:
        raise ConfigError(f"{name} 는 비어 있지 않은 mapping 이어야 합니다")
    for key, value in weights.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise ConfigError(f"{name}.{key} 는 0 이상 숫자여야 합니다: {value!r}")
    total = sum(weights.values())
    if abs(total - 1.0) > 1e-6:
        raise ConfigError(f"{name} 합이 1 이 아닙니다: {total}")


# ─────────────────────────────────────────────
# 양의 정수 판정 (bool 제외)
# ─────────────────────────────────────────────
def _is_positive_int(value: Any) -> bool:
    """bool 이 아닌 1 이상 int 인지."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


# ─────────────────────────────────────────────
# configs/qa_generation.yaml 로드·검증
# - scale ∈ sizes, sizes 값 양의 정수, 두 weights 합 1·음수 없음, test_set.type_weights 키 == TEST_TYPES
# - obscure_max_appearances 는 0 이상 정수 (템플릿이 읽음)
# ─────────────────────────────────────────────
def load_qa_config(path: Path | None = None) -> dict:
    """QA 생성 설정을 읽어 검증한다. 위반 → ConfigError.

    09·10·11 이 자기 섹션을 추가해도 여기서는 08 이 정의한 키만 검사한다(추가 키 허용).
    """
    path = Path(path) if path is not None else get_paths().configs / QA_CONFIG_NAME
    cfg = load_yaml(path)
    sizes = cfg.get("sizes")
    if not isinstance(sizes, Mapping) or not sizes:
        raise ConfigError(f"sizes 가 없습니다: {path}")
    if cfg.get("scale") not in sizes:
        raise ConfigError(f"scale 은 sizes 키({', '.join(sizes)}) 중 하나여야 합니다: {cfg.get('scale')!r}")
    for scale, split_sizes in sizes.items():
        if not isinstance(split_sizes, Mapping) or not split_sizes:
            raise ConfigError(f"sizes.{scale} 는 mapping 이어야 합니다")
        for split, value in split_sizes.items():
            if not _is_positive_int(value):
                raise ConfigError(f"sizes.{scale}.{split} 는 양의 정수여야 합니다: {value!r}")
        if "test" not in split_sizes:
            raise ConfigError(f"sizes.{scale}.test 가 없습니다")
    seed = cfg.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ConfigError(f"seed 는 정수여야 합니다: {seed!r}")
    _check_weights("qa_type_weights", cfg.get("qa_type_weights"))
    test_cfg = cfg.get("test_set")
    if not isinstance(test_cfg, Mapping):
        raise ConfigError("test_set 섹션이 없습니다")
    _check_weights("test_set.type_weights", test_cfg.get("type_weights"))
    if set(test_cfg["type_weights"]) != set(TEST_TYPES):
        raise ConfigError(f"test_set.type_weights 키는 {', '.join(TEST_TYPES)} 이어야 합니다")
    max_apps = test_cfg.get("obscure_max_appearances")
    if not isinstance(max_apps, int) or isinstance(max_apps, bool) or max_apps < 0:
        raise ConfigError(f"test_set.obscure_max_appearances 는 0 이상 정수여야 합니다: {max_apps!r}")
    return cfg


# ─────────────────────────────────────────────
# 유형별 후보 목록 L_type (7.1 단계 1~3)
# - 그룹 중복 제거(먼저 나온 템플릿 우선) → 템플릿별 Random(f"{seed}:{template_id}") 셔플 → 유형 안 라운드로빈
# - seed 는 test_set 섹션 밖(최상위) 값이라 키워드로 받는다
# ─────────────────────────────────────────────
def enumerate_candidates(conn: sqlite3.Connection, test_cfg: Mapping[str, Any], *,
                         seed: int = 42) -> dict[str, list[dict]]:
    """유형 → 순서가 확정된 후보 목록을 만든다.

    템플릿별로 독립 RNG 를 써서 한 템플릿의 후보 수가 바뀌어도 다른 템플릿 순서가 흔들리지 않게 한다.
    """
    seen: set[str] = set()
    per_template: dict[str, list[dict]] = {}
    for template in TEMPLATES:
        drafts = []
        for draft in template.enumerate(conn, test_cfg):
            if draft["group_id"] in seen:
                continue
            seen.add(draft["group_id"])
            drafts.append(draft)
        random.Random(f"{seed}:{template.template_id}").shuffle(drafts)
        per_template[template.template_id] = drafts
    result: dict[str, list[dict]] = {}
    for test_type in TEST_TYPES:
        lists = [per_template[t.template_id] for t in TEMPLATES if t.test_type == test_type]
        merged = []
        for i in range(max((len(lst) for lst in lists), default=0)):
            merged.extend(lst[i] for lst in lists if i < len(lst))
        result[test_type] = merged
    return result


# ─────────────────────────────────────────────
# 최대잉여법(Hamilton) 배분
# - floor 후 남은 수를 소수부 큰 순으로 1씩, 동률은 TEST_TYPES 순서(그 외 키는 뒤)
# - total*w 는 9자리 반올림 — 0.1*60=6.000000000000001 같은 부동소수 잡음이 소수부 순위를 흔들지 않게
# ─────────────────────────────────────────────
def allocate(total: int, weights: Mapping[str, float]) -> dict[str, int]:
    """total 을 weights 비율로 정수 배분한다(합 == total)."""
    exact = {key: round(total * w, 9) for key, w in weights.items()}
    counts = {key: math.floor(value) for key, value in exact.items()}
    order = {t: i for i, t in enumerate(TEST_TYPES)}
    ranked = sorted(weights, key=lambda k: (-(exact[k] - counts[k]), order.get(k, len(order)), k))
    for key in ranked[: total - sum(counts.values())]:
        counts[key] += 1
    return counts


# ─────────────────────────────────────────────
# 유형별 앞에서 quota 개 선택 (7.1 단계 5~6)
# - 후보 부족 시 전부 사용 + warning, 다른 유형으로 재배분하지 않음(smoke ⊆ full prefix 성질 유지)
# ─────────────────────────────────────────────
def select_tests(candidates: Mapping[str, list[dict]], quotas: Mapping[str, int]) -> list[dict]:
    """TEST_TYPES 순서로 각 유형 L_type[:quota] 를 이어 붙인다."""
    selected: list[dict] = []
    for test_type in TEST_TYPES:
        pool = candidates.get(test_type, [])
        quota = quotas.get(test_type, 0)
        if len(pool) < quota:
            logger.warning("테스트 후보 부족: %s 요청 %d, 후보 %d", test_type, quota, len(pool))
        selected.extend(pool[:quota])
    return selected


# ─────────────────────────────────────────────
# 테스트 셋 생성 (항목 + 리포트)
# - id = test_{scale}_{n:04d} (1부터), 키 순서 = TEST_ITEM_KEYS
# - shortfall 은 부족한 유형만 기록
# ─────────────────────────────────────────────
def build_test_set(conn: sqlite3.Connection, *, scale: str, cfg: Mapping[str, Any]) -> tuple[list[dict], dict]:
    """설정의 scale 규모로 테스트 항목과 리포트를 만든다(DB 쓰기 없음)."""
    test_cfg = cfg["test_set"]
    candidates = enumerate_candidates(conn, test_cfg, seed=int(cfg["seed"]))
    quotas = allocate(int(cfg["sizes"][scale]["test"]), test_cfg["type_weights"])
    selected = select_tests(candidates, quotas)
    items = [{"id": f"test_{scale}_{n:04d}", **draft} for n, draft in enumerate(selected, start=1)]
    by_type = {t: sum(1 for i in items if i["test_type"] == t) for t in TEST_TYPES}
    by_template: dict[str, int] = {}
    for item in items:
        by_template[item["template_id"]] = by_template.get(item["template_id"], 0) + 1
    report = {
        "scale": scale,
        "requested": {t: quotas[t] for t in TEST_TYPES},
        "selected_by_type": by_type,
        "selected_by_template": by_template,
        "shortfall": {t: quotas[t] - by_type[t] for t in TEST_TYPES if by_type[t] < quotas[t]},
        "candidates_by_type": {t: len(candidates[t]) for t in TEST_TYPES},
        "dataset_version": q.dataset_meta(conn).get("dataset_version"),
    }
    return items, report


# ─────────────────────────────────────────────
# 항목 정답 재검증 (HITL H2·09 재사용)
# - answerable: group_id 규약 + RESOLVERS 결과 == answers + 각 hop 정답·group_id 일치
# - 범위 밖: answers 비고 answer '알 수 없음'
# ─────────────────────────────────────────────
def verify_item(conn: sqlite3.Connection, item: Mapping[str, Any]) -> bool:
    """테스트 항목 정답이 Canonical SQL 결과와 일치하는지 확인한다."""
    if item["group_id"] != make_group_id(item["relation_key"], item["subject"]):
        return False
    if not item["answerable"]:
        return item["answers"] == [] and item["answer"] == UNKNOWN_ANSWER
    resolver = RESOLVERS.get(item["relation_key"])
    if resolver is None or resolver(conn, item["subject"]) != list(item["answers"]):
        return False
    for hop in item.get("hops", []):
        hop_resolver = RESOLVERS.get(hop["relation_key"])
        if hop_resolver is None or hop["group_id"] != make_group_id(hop["relation_key"], hop["subject"]):
            return False
        if ", ".join(hop_resolver(conn, hop["subject"])) != hop["answer"]:
            return False
    return True


# ─────────────────────────────────────────────
# 테스트 그룹 파일 내용 (7.2)
# - group_ids·blocked 정렬, blocked_hop_sets 각 목록 정렬 후 전체 정렬(중복 hop 집합 1개)
# ─────────────────────────────────────────────
def _groups_payload(items: list[dict], scale: str, seed: int, dataset_version: str | None) -> dict:
    """test_groups_{scale}.json 객체를 만든다."""
    blocked = sorted(({"group_id": i["group_id"], "relation_key": i["relation_key"], "subject": i["subject"]}
                      for i in items), key=lambda b: b["group_id"])
    hop_sets = {tuple(sorted({h["group_id"] for h in i["hops"]})) for i in items if i["hops"]}
    return {"schema_version": 1, "scale": scale, "seed": seed, "dataset_version": dataset_version,
            "count": len(items), "group_ids": sorted(i["group_id"] for i in items), "blocked": blocked,
            "blocked_hop_sets": [list(s) for s in sorted(hop_sets)]}


# ─────────────────────────────────────────────
# JSONL 직렬화 바이트
# - atomic_write_jsonl 과 같은 형식 (재실행 바이트 비교용)
# ─────────────────────────────────────────────
def _jsonl_bytes(items: Iterable[Mapping[str, Any]]) -> bytes:
    """항목들을 atomic_write_jsonl 과 동일한 JSONL 바이트로 만든다."""
    return "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items).encode("utf-8")


# ─────────────────────────────────────────────
# 테스트 셋 기록 (7.2)
# - jsonl·groups 모두 동일 → '변경 없음', 아무것도 쓰지 않음
# - jsonl 동일·groups 만 다름(중단 잔여) → groups·run_meta 만 다시 씀(테스트 내용 변경 아님)
# - jsonl 다름 + force 없음 → TestSetExistsError / force → 기존 두 파일 *.prev 보관 후 교체
# - 기록 순서 jsonl → groups → run_meta: jsonl 만 바뀐 채 중단돼도 재실행이 groups 를 force 없이 맞춘다
# ─────────────────────────────────────────────
def write_test_set(items: list[dict], report: Mapping[str, Any], *, scale: str,
                   cfg: Mapping[str, Any] | None = None, paths: ProjectPaths | None = None,
                   force: bool = False) -> Path:
    """테스트 항목·그룹·실행 메타를 data/splits/ 에 원자적으로 쓰고 jsonl 경로를 반환한다.

    cfg 는 run_meta 의 config·seed 기록용(기본 = configs/qa_generation.yaml 로드).
    """
    paths = paths or get_paths()
    config_file = paths.configs / QA_CONFIG_NAME
    cfg = cfg if cfg is not None else load_qa_config(config_file)
    jsonl_path = paths.splits / f"test_{scale}.jsonl"
    groups_path = paths.splits / f"test_groups_{scale}.json"
    new_bytes = _jsonl_bytes(items)
    groups = _groups_payload(items, scale, int(cfg["seed"]), report.get("dataset_version"))

    if jsonl_path.is_file():
        old_bytes = jsonl_path.read_bytes()
        if old_bytes == new_bytes:
            try:
                same_groups = json.loads(groups_path.read_text(encoding="utf-8")) == groups
            except (FileNotFoundError, ValueError):
                same_groups = False
            if same_groups:
                logger.info("변경 없음: %s", jsonl_path)
                return jsonl_path
        elif not force:
            raise TestSetExistsError("테스트 셋이 이미 있고 내용이 다릅니다. 테스트 변경은 격리를 깨므로 "
                                     "이후 gen-qa·split을 다시 해야 합니다. 진행하려면 --force")
        else:
            atomic_write_bytes(jsonl_path.with_name(jsonl_path.name + ".prev"), old_bytes)
            if groups_path.is_file():
                atomic_write_bytes(groups_path.with_name(groups_path.name + ".prev"), groups_path.read_bytes())
            logger.warning("테스트 셋 교체(--force): 이전 파일은 *.prev 로 보관. 이후 gen-qa·split 재실행 필요")

    if not jsonl_path.is_file() or jsonl_path.read_bytes() != new_bytes:
        atomic_write_jsonl(jsonl_path, items)
    atomic_write_json(groups_path, groups)
    meta = collect_run_meta(command="define-tests", config=cfg, config_files=[config_file],
                            data_files=[paths.canonical_db], seed=int(cfg["seed"]), extra=dict(report))
    write_run_meta(paths.splits, meta, filename=f"{jsonl_path.name}.run_meta.json")
    return jsonl_path


# ─────────────────────────────────────────────
# 테스트 그룹 (09·10·11 이 학습 QA 차단에 사용)
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class TestGroups:
    """테스트 그룹 ID 집합과 차단할 hop 집합."""
    __test__ = False  # pytest 가 Test* 이름으로 수집하지 않게
    scale: str
    dataset_version: str
    group_ids: frozenset[str]
    blocked_hop_sets: frozenset[frozenset[str]]


# ─────────────────────────────────────────────
# 테스트 그룹 로드
# - scale 기본 = config scale, 파일 없으면 FileNotFoundError(define-tests 안내)
# ─────────────────────────────────────────────
def load_test_groups(scale: str | None = None, paths: ProjectPaths | None = None) -> TestGroups:
    """data/splits/test_groups_{scale}.json 을 TestGroups 로 읽는다."""
    paths = paths or get_paths()
    if scale is None:
        scale = load_qa_config(paths.configs / QA_CONFIG_NAME)["scale"]
    path = paths.splits / f"test_groups_{scale}.json"
    if not path.is_file():
        raise FileNotFoundError(f"테스트 그룹 없음: {path} — 먼저 footmemo define-tests --scale {scale}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return TestGroups(scale=data["scale"], dataset_version=data["dataset_version"],
                      group_ids=frozenset(data["group_ids"]),
                      blocked_hop_sets=frozenset(frozenset(s) for s in data["blocked_hop_sets"]))


# ─────────────────────────────────────────────
# 학습 QA 차단 판정
# - group_id 가 테스트 그룹이거나, hop 2개 이상이고 hop 집합이 테스트 다단계 hop 집합과 같으면 차단(WMP:188)
# ─────────────────────────────────────────────
def is_blocked(groups: TestGroups, group_id: str, hop_group_ids: Iterable[str] = ()) -> bool:
    """학습 QA 가 테스트와 겹쳐 쓰면 안 되는지 판정한다."""
    if group_id in groups.group_ids:
        return True
    hops = frozenset(hop_group_ids)
    return len(hops) >= 2 and hops in groups.blocked_hop_sets


# ─────────────────────────────────────────────
# `define-tests` 서브커맨드 등록
# ─────────────────────────────────────────────
def register(subparsers) -> None:
    """define-tests [--scale smoke|full] [--force] 를 등록한다."""
    parser = subparsers.add_parser("define-tests", help="Canonical → data/splits/ 테스트 질문 정의·격리")
    parser.add_argument("--scale", choices=("smoke", "full"), default=None, help="기본: 설정 scale")
    parser.add_argument("--force", action="store_true", help="내용이 다른 기존 테스트 셋 교체(.prev 보관)")
    parser.set_defaults(func=run)


# ─────────────────────────────────────────────
# `define-tests` 실행
# - canonical.sqlite 없으면 build-canonical 안내 후 1
# ─────────────────────────────────────────────
def run(args) -> int:
    """테스트 셋을 정의·기록하고 유형별 개수·부족분을 출력한다."""
    paths = get_paths()
    if not paths.canonical_db.is_file():
        print("오류: canonical.sqlite 없음: footmemo build-canonical", file=sys.stderr)
        return 1
    cfg = load_qa_config(paths.configs / QA_CONFIG_NAME)
    scale = args.scale or cfg["scale"]
    with closing(connect_ro(paths.canonical_db)) as conn:
        items, report = build_test_set(conn, scale=scale, cfg=cfg)
    out = write_test_set(items, report, scale=scale, cfg=cfg, paths=paths, force=args.force)
    print(f"테스트 {len(items)}개: " + ", ".join(f"{t} {n}" for t, n in report["selected_by_type"].items()))
    if report["shortfall"]:
        print("부족: " + ", ".join(f"{t} {n}" for t, n in report["shortfall"].items()))
    print(f"출력: {out}")
    return 0
