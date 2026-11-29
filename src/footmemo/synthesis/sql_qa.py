# -*- coding: utf-8 -*-
"""SQL 사실 QA 생성·자동 검증(09) — `python -m footmemo.synthesis.sql_qa` 와 10 `gen-qa --stage sql`(run_sql_stage)이 쓴다.

Canonical(읽기 전용)에서 템플릿으로 정답이 SQL 로 확정되는 QA 를 만들고, verify_qa 로 다시 계산해 검증한 뒤
data/reflection_qa/sql_qa*.jsonl 에 원자적으로 쓴다(FR-08·FR-10~13).
원칙: QA 의미 식별은 08 그룹 규약(relation_key + subject → make_group_id) 그대로 — 테스트 그룹과 겹치면
학습 QA 로 쓰지 않는다(is_blocked → excluded). 같은 seed·입력 → 바이트 동일(시간 필드는 run_meta 에만).
외부 API 호출 없음(질문·답변은 템플릿 문자열). 고유명사는 Canonical 영문 원표기, 본문은 한국어(D22).
"""
from __future__ import annotations

import argparse
import logging
import math
import random
import sqlite3
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from footmemo.canonical import queries as q
from footmemo.canonical.db import connect_ro
from footmemo.common.config import ConfigError
from footmemo.common.io import atomic_write_jsonl
from footmemo.common.paths import get_paths
from footmemo.common.runmeta import collect_run_meta, write_run_meta
from footmemo.synthesis.test_set import (POST_2022_YEARS, PRE_2002_YEARS, QA_CONFIG_NAME, WOMENS_YEARS,
                                         TestGroups, _unique_name_player_ids, is_blocked, load_qa_config,
                                         load_test_groups, make_group_id)
from footmemo.synthesis.verify import (REFUSAL_TEXT, NameIndex, RelationNotFound, load_name_index,
                                       resolve_answers, resolve_relation, verify_qa)

logger = logging.getLogger(__name__)

OUT_FILE = "sql_qa.jsonl"
EXCLUDED_FILE = "sql_qa.excluded.jsonl"
REJECTED_FILE = "sql_qa.rejected.jsonl"
STAGE_KO = {"group stage": "조별리그", "round of 16": "16강", "quarter-finals": "8강", "semi-finals": "준결승",
            "third-place match": "3위 결정전", "final": "결승"}


# ─────────────────────────────────────────────
# SQL QA 템플릿
# - enumerate: subject + 질문용 표시값 후보(결정적 순서)
# - hops: 결합형만 [(relation_key, subject)], 아니면 []
# - answer(cand, answers): answers = 최종 relation 정답, hop 정답은 cand["hop_answers"]
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class Template:
    """SQL QA 템플릿(유형·relation·후보 열거·hop·질문/답변 문형)."""
    template_id: str
    qa_type: str
    relation_key: str
    enumerate: Callable[[sqlite3.Connection], Iterator[dict]]
    hops: Callable[[sqlite3.Connection, dict], list[tuple[str, dict]]]
    question: Callable[[dict], str]
    answer: Callable[[dict, list[str]], str]


# ─────────────────────────────────────────────
# hop 없음 (단일 relation 템플릿)
# ─────────────────────────────────────────────
def _no_hops(conn: sqlite3.Connection, cand: dict) -> list[tuple[str, dict]]:
    """결합형이 아닌 템플릿의 hop 목록(빈 목록)."""
    return []


# ─────────────────────────────────────────────
# 후보: 대회 (연도 subject)
# ─────────────────────────────────────────────
def _e_tournaments(conn: sqlite3.Connection) -> Iterator[dict]:
    """대회마다 {year} subject 후보를 낸다(개최국 원표기 포함)."""
    for t in q.list_tournaments(conn):
        yield {"subject": {"year": t["year"]}, "year": t["year"], "host_country": t["host_country"]}


# ─────────────────────────────────────────────
# 후보: 대회 참가팀
# - 감독이 필요한 템플릿은 with_manager=True (감독 없는 팀 제외)
# ─────────────────────────────────────────────
def _e_teams(conn: sqlite3.Connection, with_manager: bool = False) -> Iterator[dict]:
    """(대회, 팀) 후보를 연도 → 팀 이름 순으로 낸다."""
    for t in q.list_tournaments(conn):
        for team in q.tournament_teams(conn, t["tournament_id"]):
            if with_manager and not q.team_managers(conn, t["tournament_id"], team["team_id"]):
                continue
            yield {"subject": {"year": t["year"], "team_id": team["team_id"]}, "year": t["year"],
                   "team": team["team_name"]}


# ─────────────────────────────────────────────
# 후보: 감독이 있는 대회 참가팀
# ─────────────────────────────────────────────
def _e_teams_with_manager(conn: sqlite3.Connection) -> Iterator[dict]:
    """감독 기록이 있는 (대회, 팀) 후보를 낸다."""
    return _e_teams(conn, with_manager=True)


# ─────────────────────────────────────────────
# 후보: 득점 선수 (득점 ≥ 1, 이름 유일)
# - 동명이인은 질문이 모호 → 제외(U-11, 08 과 같은 기준)
# ─────────────────────────────────────────────
def _e_player_goals(conn: sqlite3.Connection) -> Iterator[dict]:
    """대회별 득점 선수 후보를 득점 순으로 낸다."""
    unique = _unique_name_player_ids(conn)
    for t in q.list_tournaments(conn):
        seen: set[str] = set()
        for row in q.top_scorers(conn, t["tournament_id"], limit=sys.maxsize):
            pid = row["player_id"]
            if pid in seen or pid not in unique:
                continue
            seen.add(pid)
            yield {"subject": {"year": t["year"], "player_id": pid}, "year": t["year"],
                   "player": row["player_name"]}


# ─────────────────────────────────────────────
# 후보: 등록 선수 (이름 유일)
# ─────────────────────────────────────────────
def _e_player_team(conn: sqlite3.Connection) -> Iterator[dict]:
    """대회별 등록 선수 후보를 연도 → 팀 → 등번호 순으로 낸다."""
    unique = _unique_name_player_ids(conn)
    for t in q.list_tournaments(conn):
        for team in q.tournament_teams(conn, t["tournament_id"]):
            for player in q.squad(conn, t["tournament_id"], team["team_id"]):
                if player["player_id"] not in unique:
                    continue
                yield {"subject": {"year": t["year"], "player_id": player["player_id"]}, "year": t["year"],
                       "player": player["player_name"]}


# ─────────────────────────────────────────────
# 후보: 대회·상 (수상 기록이 있는 조합)
# ─────────────────────────────────────────────
def _e_awards(conn: sqlite3.Connection) -> Iterator[dict]:
    """대회·상마다 수상자 질문 후보를 낸다."""
    for t in q.list_tournaments(conn):
        seen: set[str] = set()
        for w in q.award_winners(conn, tournament_id=t["tournament_id"]):
            if w["award_id"] in seen:
                continue
            seen.add(w["award_id"])
            yield {"subject": {"year": t["year"], "award_id": w["award_id"]}, "year": t["year"],
                   "award": w["award_name"]}


# ─────────────────────────────────────────────
# 후보: 대회·상·팀 (그 팀 수상자 정확히 1명)
# - 여러 명이면 '받은 {team} 선수는?' 이 모호 → 제외
# ─────────────────────────────────────────────
def _e_award_by_team(conn: sqlite3.Connection) -> Iterator[dict]:
    """대회·상·팀 역방향 질문 후보를 낸다."""
    for t in q.list_tournaments(conn):
        groups: dict[tuple[str, str], list[dict]] = {}
        for w in q.award_winners(conn, tournament_id=t["tournament_id"]):
            if w["team_id"]:
                groups.setdefault((w["award_id"], w["team_id"]), []).append(w)
        for (award_id, team_id), rows in groups.items():
            if len(rows) != 1:
                continue
            yield {"subject": {"year": t["year"], "award_id": award_id, "team_id": team_id}, "year": t["year"],
                   "award": rows[0]["award_name"], "team": rows[0]["team_name"]}


# ─────────────────────────────────────────────
# 후보: 경기 (단계 이름을 한국어로 옮길 수 있는 경기)
# - 같은 대회에서 같은 두 팀이 다시 만나도 단계가 달라 질문이 구분된다
# ─────────────────────────────────────────────
def _e_matches(conn: sqlite3.Connection) -> Iterator[dict]:
    """경기 승자 질문 후보를 대회 → 경기일 순으로 낸다."""
    for t in q.list_tournaments(conn):
        for m in q.list_matches(conn, tournament_id=t["tournament_id"]):
            stage = STAGE_KO.get(m["stage_name"])
            if stage is None or not m["home_team_name"] or not m["away_team_name"]:
                logger.warning("경기 후보 제외(단계·팀 이름 없음): %s", m["match_id"])
                continue
            yield {"subject": {"match_id": m["match_id"]}, "year": t["year"], "stage": stage,
                   "home": m["home_team_name"], "away": m["away_team_name"]}


# ─────────────────────────────────────────────
# 후보: 우승국의 다음 대회 (year+4 대회가 있고 우승국이 참가)
# ─────────────────────────────────────────────
def _e_winner_next(conn: sqlite3.Connection) -> Iterator[dict]:
    """우승국 → 다음 대회 성적 후보를 낸다(우승 team_id 포함)."""
    for t in q.list_tournaments(conn):
        winner = next((r for r in q.tournament_standings(conn, t["tournament_id"]) if r["position"] == 1), None)
        nxt = q.tournament_by_year(conn, t["year"] + 4)
        if winner is None or nxt is None or q.team_result(conn, nxt["tournament_id"], winner["team_id"]) is None:
            continue
        yield {"subject": {"year": t["year"]}, "year": t["year"], "winner_team_id": winner["team_id"]}


# ─────────────────────────────────────────────
# 후보: 두 대회 쌍 (year1 < year2)
# ─────────────────────────────────────────────
def _e_year_pairs(conn: sqlite3.Connection) -> Iterator[dict]:
    """모든 연도 쌍 비교 후보를 낸다."""
    years = [t["year"] for t in q.list_tournaments(conn)]
    for i, y1 in enumerate(years):
        for y2 in years[i + 1:]:
            yield {"subject": {"year1": y1, "year2": y2}, "year1": y1, "year2": y2}


# ─────────────────────────────────────────────
# 후보: 범위 밖 고정 연도 (DB 조회 없음)
# ─────────────────────────────────────────────
def _e_fixed_years(years: Sequence[int]) -> Callable[[sqlite3.Connection], Iterator[dict]]:
    """고정 연도 목록 후보 열거기를 만든다."""
    def enumerate_years(conn: sqlite3.Connection) -> Iterator[dict]:
        """연도마다 {year} subject 후보를 낸다."""
        for year in years:
            yield {"subject": {"year": year}, "year": year}
    return enumerate_years


# ─────────────────────────────────────────────
# 목록 정답 표시 (공동 수상·공동 감독 등)
# ─────────────────────────────────────────────
def _join(values: Sequence[str]) -> str:
    """정답 목록을 ', ' 로 잇는다."""
    return ", ".join(values)


# ─────────────────────────────────────────────
# 경기 승자 답변
# - 승부차기 승자도 '승'(사용자 결정, 08 match.winner 와 동일), 무승부는 '무승부'
# ─────────────────────────────────────────────
def _a_match_winner(cand: dict, answers: list[str]) -> str:
    """경기 승자 또는 무승부 답변."""
    return "무승부입니다." if answers == ["무승부"] else f"{answers[0]}입니다."


# ─────────────────────────────────────────────
# 우승국·준우승국 비교 답변
# ─────────────────────────────────────────────
def _a_compare(cand: dict, answers: list[str]) -> str:
    """예/아니오 + 근거 팀 이름 답변."""
    winner, runner_up = _join(cand["hop_answers"][0]), _join(cand["hop_answers"][1])
    if answers == ["예"]:
        return f"예, 두 경우 모두 {winner}입니다."
    return f"아니오, {cand['year1']}년 우승국은 {winner}, {cand['year2']}년 준우승국은 {runner_up}입니다."


# spec 4.2 표 순서 고정(유형 안 라운드로빈 순서)
TEMPLATES: tuple[Template, ...] = (
    Template("Q_TOURNAMENT_WINNER", "single", "tournament.winner", _e_tournaments, _no_hops,
             lambda c: f"{c['year']}년 FIFA 월드컵 우승국은?",
             lambda c, a: f"{_join(a)}입니다."),
    Template("Q_TOURNAMENT_HOST", "single", "tournament.host", _e_tournaments, _no_hops,
             lambda c: f"{c['year']}년 FIFA 월드컵 개최국은?",
             lambda c, a: f"{c['host_country']}입니다."),
    Template("Q_TEAM_RESULT", "single", "team.result", _e_teams, _no_hops,
             lambda c: f"{c['team']}의 {c['year']}년 FIFA 월드컵 최종 성적은?",
             lambda c, a: f"{a[0]}입니다."),
    Template("Q_TEAM_MANAGER", "single", "team.manager", _e_teams_with_manager, _no_hops,
             lambda c: f"{c['year']}년 FIFA 월드컵에서 {c['team']}의 감독은?",
             lambda c, a: f"{_join(a)}입니다."),
    Template("Q_PLAYER_GOALS", "single", "player.goals_in_tournament", _e_player_goals, _no_hops,
             lambda c: f"{c['player']}는 {c['year']}년 FIFA 월드컵에서 몇 골을 넣었나?",
             lambda c, a: f"{a[0]}골입니다."),
    Template("Q_PLAYER_TEAM", "single", "player.team_in_tournament", _e_player_team, _no_hops,
             lambda c: f"{c['player']}는 {c['year']}년 FIFA 월드컵에 어느 팀 소속으로 등록됐나?",
             lambda c, a: f"{a[0]}입니다."),
    Template("Q_AWARD_WINNER", "single", "award.winner", _e_awards, _no_hops,
             lambda c: f"{c['year']}년 FIFA 월드컵 {c['award']} 수상자는?",
             lambda c, a: f"{_join(a)}입니다."),
    Template("Q_MATCH_WINNER", "single", "match.winner", _e_matches, _no_hops,
             lambda c: f"{c['year']}년 FIFA 월드컵 {c['stage']} {c['home']} 대 {c['away']} 경기에서 이긴 팀은?",
             _a_match_winner),
    Template("Q_FINALISTS", "consolidation", "tournament.finalists", _e_tournaments,
             lambda conn, c: [("tournament.winner", {"year": c["year"]}),
                              ("tournament.runner_up", {"year": c["year"]})],
             lambda c: f"{c['year']}년 FIFA 월드컵 결승 진출국과 우승국은?",
             lambda c, a: (f"결승 진출국은 {_join(c['hop_answers'][0])}, {_join(c['hop_answers'][1])}이고 "
                           f"우승국은 {_join(c['hop_answers'][0])}입니다.")),
    Template("Q_TEAM_MANAGER_RESULT", "consolidation", "team.manager_and_result", _e_teams_with_manager,
             lambda conn, c: [("team.manager", dict(c["subject"])), ("team.result", dict(c["subject"]))],
             lambda c: f"{c['year']}년 FIFA 월드컵 {c['team']}의 감독과 최종 성적은?",
             lambda c, a: f"감독은 {_join(c['hop_answers'][0])}, 최종 성적은 {c['hop_answers'][1][0]}입니다."),
    Template("Q_AWARD_BY_TEAM", "inverse", "award.winner.by_team", _e_award_by_team, _no_hops,
             lambda c: f"{c['year']}년 FIFA 월드컵 {c['award']}를 받은 {c['team']} 선수는?",
             lambda c, a: f"{a[0]}입니다."),
    Template("Q_TOP_SCORER", "inverse", "tournament.top_scorer", _e_tournaments, _no_hops,
             lambda c: f"{c['year']}년 FIFA 월드컵 최다 득점 선수는?",
             lambda c, a: f"{_join(a)}입니다."),
    Template("Q_WINNER_NEXT_RESULT", "multi_hop", "tournament.winner.next_result", _e_winner_next,
             lambda conn, c: [("tournament.winner", {"year": c["year"]}),
                              ("team.result", {"year": c["year"] + 4, "team_id": c["winner_team_id"]})],
             lambda c: f"{c['year']}년 FIFA 월드컵 우승국은 다음 대회에서 어떤 성적을 거뒀나?",
             lambda c, a: f"{_join(c['hop_answers'][0])}는 {c['year'] + 4}년 대회에서 {a[0]}을 기록했습니다."),
    Template("Q_WINNER_VS_RUNNER_UP", "multi_hop", "compare.winner_runner_up", _e_year_pairs,
             lambda conn, c: [("tournament.winner", {"year": c["year1"]}),
                              ("tournament.runner_up", {"year": c["year2"]})],
             lambda c: f"{c['year1']}년 FIFA 월드컵 우승국과 {c['year2']}년 FIFA 월드컵 준우승국은 같은 나라인가?",
             _a_compare),
    Template("Q_OOS_WINNER", "out_of_scope", "out_of_scope.tournament.winner",
             _e_fixed_years(PRE_2002_YEARS + POST_2022_YEARS), _no_hops,
             lambda c: f"{c['year']}년 FIFA 월드컵 우승국은?", lambda c, a: REFUSAL_TEXT),
    Template("Q_OOS_WOMENS", "out_of_scope", "out_of_scope.womens.winner", _e_fixed_years(WOMENS_YEARS), _no_hops,
             lambda c: f"{c['year']}년 FIFA 여자 월드컵 우승국은?", lambda c, a: REFUSAL_TEXT),
)


# ─────────────────────────────────────────────
# 유형별 목표 수 (최대잉여법)
# - 08 allocate 와 같은 방식, 동률은 weights 키 순(= qa_type_weights 순)
# - total*w 9자리 반올림 — 부동소수 잡음이 소수부 순위를 흔들지 않게
# ─────────────────────────────────────────────
def type_targets(total: int, weights: Mapping[str, float]) -> dict[str, int]:
    """total 을 weights 비율로 정수 배분한다(합 == total)."""
    exact = {key: round(total * w, 9) for key, w in weights.items()}
    counts = {key: math.floor(value) for key, value in exact.items()}
    order = {key: i for i, key in enumerate(weights)}
    ranked = sorted(weights, key=lambda k: (-(exact[k] - counts[k]), order[k]))
    for key in ranked[: total - sum(counts.values())]:
        counts[key] += 1
    return counts


# ─────────────────────────────────────────────
# 생성 결과
# - seed·dataset_version 은 run_meta 기록용(spec 4.2 필드에 추가)
# ─────────────────────────────────────────────
@dataclass
class SqlQaResult:
    """accepted·excluded·rejected 레코드와 유형별 목표/실제/부족."""
    accepted: list[dict]
    excluded: list[dict]
    rejected: list[dict]
    targets: dict[str, int]
    actual: dict[str, int]
    shortfall: dict[str, int]
    seed: int = 0
    dataset_version: str | None = None
    by_template: dict[str, int] = field(default_factory=dict)


# ─────────────────────────────────────────────
# 템플릿 후보 목록 (group_id·hop 계산 + 셔플)
# - 템플릿별 독립 RNG Random(f"{seed}:{template_id}") — 한 템플릿 후보 수 변화가 다른 템플릿 순서를 흔들지 않게
# ─────────────────────────────────────────────
def _template_pool(conn: sqlite3.Connection, template: Template, seed: int) -> list[dict]:
    """템플릿 후보마다 group_id·hops 를 붙여 결정적으로 섞은 목록."""
    pool = []
    for cand in template.enumerate(conn):
        hops = [(key, dict(subject)) for key, subject in template.hops(conn, cand)]
        pool.append({"template": template, "cand": cand,
                     "group_id": make_group_id(template.relation_key, cand["subject"]),
                     "hops": hops, "hop_group_ids": [make_group_id(k, s) for k, s in hops]})
    random.Random(f"{seed}:{template.template_id}").shuffle(pool)
    return pool


# ─────────────────────────────────────────────
# 후보 → QA 레코드 (id 제외 자리 포함)
# - 정답은 resolve_answers(08 RESOLVERS / EXTRA_RESOLVERS)로 계산 → verify_qa 와 같은 원천
# - 정답 없음(RelationNotFound)·06 성적 규칙 위반(ValueError) → None + 경고 (후보 건너뜀)
# ─────────────────────────────────────────────
def _render(conn: sqlite3.Connection, entry: dict, dataset_version: str | None) -> dict | None:
    """후보 하나를 FR-11 6필드 + 08 규약 필드 레코드로 만든다."""
    template: Template = entry["template"]
    cand = entry["cand"]
    subject = dict(cand["subject"])
    try:
        if template.qa_type == "out_of_scope":
            answers, hops, sources = [], [], []
        else:
            answers = resolve_answers(conn, template.relation_key, subject)
            hop_answers = [resolve_answers(conn, key, s) for key, s in entry["hops"]]
            hops = [{"relation_key": key, "subject": s, "group_id": gid, "answer": _join(a)}
                    for (key, s), gid, a in zip(entry["hops"], entry["hop_group_ids"], hop_answers)]
            cand = {**cand, "hop_answers": hop_answers}
            rels = [resolve_relation(conn, key, s) for key, s in entry["hops"]]
            rels.append(resolve_relation(conn, template.relation_key, subject))
            sources = list(dict.fromkeys(sid for rel in rels for sid in rel.source_ids))
    except (RelationNotFound, ValueError) as exc:
        logger.warning("후보 건너뜀(%s %s): %s", template.template_id, subject, exc)
        return None
    return {"id": None, "question": template.question(cand), "answer": template.answer(cand, answers),
            "qa_type": template.qa_type, "source_ids": sources, "verified": False,
            "group_id": entry["group_id"], "relation_key": template.relation_key, "subject": subject,
            "hops": hops, "answers": list(answers), "origin": "sql", "template_id": template.template_id,
            "dataset_version": dataset_version, "excluded_reason": None, "verify_errors": []}


# ─────────────────────────────────────────────
# 유형 안 템플릿 라운드로빈 병합
# ─────────────────────────────────────────────
def _round_robin(pools: Sequence[list[dict]]) -> list[dict]:
    """템플릿 목록들을 i번째끼리 번갈아 이어 붙인다."""
    merged: list[dict] = []
    for i in range(max((len(p) for p in pools), default=0)):
        merged.extend(p[i] for p in pools if i < len(p))
    return merged


# ─────────────────────────────────────────────
# SQL QA 생성 (spec 4.2 단계 1~6)
# - 유형(weights 키 순)마다 라운드로빈 순으로 걸으며 accepted 가 목표 수에 닿을 때까지 진행
# - 테스트 차단 후보는 목표에 세지 않고 전부 excluded('test_blocked') — 차단 내역을 빠짐없이 남김
# - verify 실패는 rejected(목표에 세지 않음), 후보 부족은 shortfall(예외 아님)
# ─────────────────────────────────────────────
def build_sql_qa(conn: sqlite3.Connection, *, total: int, weights: Mapping[str, float], seed: int,
                 groups: TestGroups, names: NameIndex) -> SqlQaResult:
    """Canonical 에서 SQL QA 를 만들고 검증·차단 결과로 나눈다(DB 쓰기 없음)."""
    dataset_version = q.dataset_meta(conn).get("dataset_version")
    pools = {t.template_id: _template_pool(conn, t, seed) for t in TEMPLATES}
    targets = type_targets(total, weights)

    excluded = []
    for template in TEMPLATES:
        for entry in pools[template.template_id]:
            if is_blocked(groups, entry["group_id"], entry["hop_group_ids"]):
                record = _render(conn, entry, dataset_version)
                if record is not None:
                    excluded.append({**record, "excluded_reason": "test_blocked"})

    accepted, rejected = [], []
    actual: dict[str, int] = {}
    for qa_type, target in targets.items():
        merged = _round_robin([pools[t.template_id] for t in TEMPLATES if t.qa_type == qa_type])
        count = 0
        for entry in merged:
            if count >= target:
                break
            if is_blocked(groups, entry["group_id"], entry["hop_group_ids"]):
                continue
            record = _render(conn, entry, dataset_version)
            if record is None:
                continue
            result = verify_qa(conn, record, names)
            if result.ok:
                accepted.append({**record, "verified": True})
                count += 1
            else:
                rejected.append({**record, "verify_errors": result.errors})
        actual[qa_type] = count
        if count < target:
            logger.warning("SQL QA 후보 부족: %s 목표 %d, 생성 %d", qa_type, target, count)

    for prefix, rows in (("sq", accepted), ("sq-exc", excluded), ("sq-rej", rejected)):
        for n, row in enumerate(rows, start=1):
            row["id"] = f"{prefix}-{n:06d}"
    by_template: dict[str, int] = {}
    for row in accepted:
        by_template[row["template_id"]] = by_template.get(row["template_id"], 0) + 1
    return SqlQaResult(accepted=accepted, excluded=excluded, rejected=rejected, targets=targets, actual=actual,
                       shortfall={k: targets[k] - actual[k] for k in targets if actual[k] < targets[k]},
                       seed=seed, dataset_version=dataset_version, by_template=by_template)


# ─────────────────────────────────────────────
# 산출물 기록 (3개 JSONL + run_meta, 모두 원자적)
# - config·config_files·data_files 는 run_meta 기록용(spec 시그니처에 키워드 인자 추가)
# ─────────────────────────────────────────────
def write_outputs(result: SqlQaResult, out_dir: Path, *, config: Mapping[str, Any] | None = None,
                  config_files: Sequence[Path] = (), data_files: Sequence[Path] = ()) -> None:
    """accepted·excluded·rejected JSONL 과 실행 메타를 out_dir 에 쓴다."""
    out_dir = Path(out_dir)
    atomic_write_jsonl(out_dir / OUT_FILE, result.accepted)
    atomic_write_jsonl(out_dir / EXCLUDED_FILE, result.excluded)
    atomic_write_jsonl(out_dir / REJECTED_FILE, result.rejected)
    extra = {"targets": result.targets, "actual": result.actual, "shortfall": result.shortfall,
             "by_template": result.by_template, "accepted": len(result.accepted),
             "excluded": len(result.excluded), "rejected": len(result.rejected),
             "dataset_version": result.dataset_version}
    meta = collect_run_meta(command="sql_qa", config=config, config_files=config_files, data_files=data_files,
                            seed=result.seed, extra=extra)
    write_run_meta(out_dir, meta, filename=f"{OUT_FILE}.run_meta.json")


# ─────────────────────────────────────────────
# sql_qa.total[scale] 읽기
# - 08 load_qa_config 는 자기 키만 검사하므로 09 절은 여기서 검사
# ─────────────────────────────────────────────
def _sql_total(cfg: Mapping[str, Any], scale: str) -> int:
    """설정의 sql_qa.total[scale] 양의 정수. 없거나 잘못되면 ConfigError."""
    value = (cfg.get("sql_qa") or {}).get("total", {}).get(scale)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ConfigError(f"sql_qa.total.{scale} 는 양의 정수여야 합니다: {value!r}")
    return value


# ─────────────────────────────────────────────
# SQL 단계 실행 (10 gen-qa --stage sql 이 호출)
# - 종료 코드: 0 정상 / 1 rejected>0(파일은 기록) / 2 입력 누락(아무것도 쓰지 않음)
# ─────────────────────────────────────────────
def run_sql_stage(*, scale: str | None = None) -> int:
    """설정 scale 규모로 SQL QA 를 생성·검증·기록하고 요약을 출력한다."""
    paths = get_paths()
    config_file = paths.configs / QA_CONFIG_NAME
    cfg = load_qa_config(config_file)
    scale = scale or cfg["scale"]
    groups_file = paths.splits / f"test_groups_{scale}.json"
    missing = [p for p in (paths.canonical_db, paths.entity_names, groups_file) if not p.is_file()]
    if missing:
        print("오류: 입력 없음: " + ", ".join(str(p) for p in missing)
              + " — footmemo build-canonical / define-tests 먼저 실행", file=sys.stderr)
        return 2
    total = _sql_total(cfg, scale)
    groups = load_test_groups(scale, paths)
    names = load_name_index(paths.entity_names)
    with closing(connect_ro(paths.canonical_db)) as conn:
        result = build_sql_qa(conn, total=total, weights=cfg["qa_type_weights"], seed=int(cfg["seed"]),
                              groups=groups, names=names)
    write_outputs(result, paths.reflection_qa, config=cfg, config_files=[config_file],
                  data_files=[paths.canonical_db, paths.entity_names, groups_file])
    for qa_type, target in result.targets.items():
        print(f"{qa_type}: 목표 {target} / 생성 {result.actual[qa_type]} / 부족 {result.shortfall.get(qa_type, 0)}")
    print(f"accepted={len(result.accepted)} excluded={len(result.excluded)} rejected={len(result.rejected)}")
    print(f"출력: {paths.reflection_qa / OUT_FILE}")
    return 1 if result.rejected else 0


# ─────────────────────────────────────────────
# 모듈 실행 진입점 (09 는 CLI 미등록 — gen-qa 는 10 소유)
# ─────────────────────────────────────────────
def main(argv: Sequence[str] | None = None) -> int:
    """python -m footmemo.synthesis.sql_qa [--scale smoke|full]."""
    parser = argparse.ArgumentParser(prog="python -m footmemo.synthesis.sql_qa",
                                     description="Canonical → SQL 사실 QA 생성·검증")
    parser.add_argument("--scale", choices=("smoke", "full"), default=None, help="기본: 설정 scale")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return run_sql_stage(scale=args.scale)


if __name__ == "__main__":
    sys.exit(main())
