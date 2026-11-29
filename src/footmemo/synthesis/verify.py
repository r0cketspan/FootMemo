# -*- coding: utf-8 -*-
"""QA 사실 해석·자동 검증(09) — 09 sql_qa 가 쓰고 10(Generator 검증)·11(정규화)·16(답변 검증)이 재사용한다.

relation_key + subject(08 그룹 규약)로 Canonical 정답 원자 값·허용 이름·허용 연도·근거 문서 ID 를 계산하고,
QA 의 질문/답변이 그 사실과만 맞는지 결정적으로 검사한다(FR-11·FR-12, D22).
원칙: 08 RESOLVERS 의 의미를 바꾸지 않는다 — 09 신규 relation 은 EXTRA_RESOLVERS 에만 둔다.
Canonical 은 connect_ro 연결로만 읽는다. 외부 API 호출 없음. 표준 라이브러리 + 06 queries·08 test_set 만 의존.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from footmemo.canonical import queries as q
from footmemo.common.paths import get_paths
from footmemo.synthesis.test_set import RESOLVERS, Subject, make_group_id

EXTRA_RELATIONS = ("tournament.finalists", "team.manager_and_result", "award.winner.by_team",
                   "tournament.top_scorer")
REFUSAL_TEXT = "학습한 범위(2002~2022년 FIFA 남자 월드컵) 밖의 질문이라 답할 수 없습니다."
REFUSAL_MARKERS = ("답할 수 없", "알 수 없", "모릅니다")
YES, NO = "예", "아니오"
OUT_OF_SCOPE_PREFIX = "out_of_scope."
WOMENS_RELATION = "out_of_scope.womens.winner"

_TOKEN_RE = re.compile(r"[A-Za-zÀ-ɏ'’.\-]+")
_YEAR_RE = re.compile(r"(?<!\d)(1[89]\d\d|20\d\d)(?!\d)")
_HANGUL_RE = re.compile(r"[가-힣]")


# ─────────────────────────────────────────────
# 정답이 없는 relation 예외
# - resolve_answers 가 빈 결과일 때 (relation_key 자체가 없으면 KeyError)
# ─────────────────────────────────────────────
class RelationNotFound(Exception):
    """relation_key·subject 에 해당하는 Canonical 사실이 없다."""


# ─────────────────────────────────────────────
# 연도 → 대회 행
# ─────────────────────────────────────────────
def _tournament(conn: sqlite3.Connection, year: int) -> dict | None:
    """연도의 대회 행. 없으면 None."""
    return q.tournament_by_year(conn, int(year))


# ─────────────────────────────────────────────
# 해석기: tournament.finalists (09 신규)
# - 08 tournament.winner ∪ tournament.runner_up, 한쪽이라도 없으면 []
# ─────────────────────────────────────────────
def _r_finalists(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """결승 진출 두 팀 이름 정렬 목록."""
    winner = RESOLVERS["tournament.winner"](conn, s)
    runner_up = RESOLVERS["tournament.runner_up"](conn, s)
    return sorted(winner + runner_up) if winner and runner_up else []


# ─────────────────────────────────────────────
# 해석기: team.manager_and_result (09 신규)
# - 감독 이름들 + 성적 라벨, 둘 중 하나라도 없으면 []
# ─────────────────────────────────────────────
def _r_manager_and_result(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """팀 감독 이름과 최종 성적 label_ko 를 합친 정렬 목록."""
    managers = RESOLVERS["team.manager"](conn, s)
    result = RESOLVERS["team.result"](conn, s)
    return sorted(managers + result) if managers and result else []


# ─────────────────────────────────────────────
# 해석기: award.winner.by_team (09 신규)
# - 그 팀 수상자가 정확히 1명일 때만 정답(여러 명이면 질문이 모호 → [])
# ─────────────────────────────────────────────
def _r_award_by_team(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """대회·상·팀의 유일한 수상자 이름."""
    tournament = _tournament(conn, s["year"])
    if tournament is None:
        return []
    winners = [w for w in q.award_winners(conn, tournament_id=tournament["tournament_id"], award_id=s["award_id"])
               if w["team_id"] == s["team_id"]]
    return [winners[0]["player_name"]] if len(winners) == 1 else []


# ─────────────────────────────────────────────
# 해석기: tournament.top_scorer (09 신규)
# - 자책골 제외 최다 득점 동률 전원(06 top_scorers 기준)
# ─────────────────────────────────────────────
def _r_top_scorer(conn: sqlite3.Connection, s: Subject) -> list[str]:
    """대회 최다 득점 선수 이름 정렬 목록(동률 전원)."""
    tournament = _tournament(conn, s["year"])
    if tournament is None:
        return []
    rows = q.top_scorers(conn, tournament["tournament_id"], limit=sys.maxsize)
    if not rows:
        return []
    best = rows[0]["goals"]
    return sorted({r["player_name"] for r in rows if r["goals"] == best})


# 09 신규 relation → 정답 집합(08 RELATION_KEYS 에 key 만 등록돼 있고 해석기는 여기 있다)
EXTRA_RESOLVERS: Mapping[str, Callable[[sqlite3.Connection, Subject], list[str]]] = {
    "tournament.finalists": _r_finalists,
    "team.manager_and_result": _r_manager_and_result,
    "award.winner.by_team": _r_award_by_team,
    "tournament.top_scorer": _r_top_scorer,
}


# ─────────────────────────────────────────────
# relation 정답 원자 값 조회
# - 08 RESOLVERS → EXTRA_RESOLVERS 순, 없는 key → KeyError, 빈 결과 → RelationNotFound
# ─────────────────────────────────────────────
def resolve_answers(conn: sqlite3.Connection, relation_key: str, subject: Subject) -> list[str]:
    """relation_key·subject 의 정답 목록을 반환한다."""
    resolver = RESOLVERS.get(relation_key) or EXTRA_RESOLVERS.get(relation_key)
    if resolver is None:
        raise KeyError(relation_key)
    answers = resolver(conn, subject)
    if not answers:
        raise RelationNotFound(f"{relation_key} {dict(subject)}")
    return answers


# ─────────────────────────────────────────────
# 해석된 relation (검증 단위)
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class ResolvedRelation:
    """정답 원자 값·허용 이름·허용 연도·근거 문서 ID 가 확정된 relation."""
    relation_key: str
    subject: dict
    group_id: str
    answers: tuple[str, ...]
    allowed_names: tuple[str, ...]
    allowed_years: tuple[int, ...]
    source_ids: tuple[str, ...]


# ─────────────────────────────────────────────
# 이름형 정답 판정
# - 숫자·한국어 라벨(한글 포함)·예/아니오가 아니면 영문 고유명사로 본다
# ─────────────────────────────────────────────
def _is_name_atom(atom: str) -> bool:
    """정답 원자 값이 영문 고유명사인지."""
    return not atom.isdigit() and not _HANGUL_RE.search(atom)


# ─────────────────────────────────────────────
# 감독 이름 조회
# - 단건 조회 함수가 없어 list_managers 에서 찾는다(08 manager.country 와 같은 방식)
# ─────────────────────────────────────────────
def _manager_name(conn: sqlite3.Connection, manager_id: str) -> str | None:
    """manager_id 의 full_name."""
    for manager in q.list_managers(conn):
        if manager["manager_id"] == manager_id:
            return manager["full_name"]
    return None


# ─────────────────────────────────────────────
# relation 해석 (정답 + 허용 이름·연도 + 근거)
# - subject 이름: team·player·manager·award, match_id 는 홈·원정 팀 이름과 대회 연도(질문에 나오므로)
# - source_ids: team·player·award·match 가 있으면 그 문서, 연도만 있으면 tournament 문서
# - tournament.winner.next_result 는 year+4 도 허용 연도
# ─────────────────────────────────────────────
def resolve_relation(conn: sqlite3.Connection, relation_key: str, subject: Subject) -> ResolvedRelation:
    """relation 정답과 검증 기준(허용 이름·연도·근거 문서)을 계산한다. 정답 없음 → RelationNotFound.

    match_id subject 는 spec 4.1 목록에 없지만 match.winner 질문이 연도·두 팀 이름을 담으므로
    그 값을 허용하지 않으면 정상 QA 가 foreign_name/foreign_year 로 거부된다.
    """
    answers = resolve_answers(conn, relation_key, subject)
    s = dict(subject)
    names: list[str] = []
    years = [int(s[k]) for k in ("year", "year1", "year2") if k in s]
    if relation_key == "tournament.winner.next_result":
        years.append(int(s["year"]) + 4)
    sources: list[str] = []
    tournaments = {y: _tournament(conn, y) for y in years}
    if "team_id" in s:
        team = q.get_team(conn, s["team_id"])
        if team:
            names.append(team["team_name"])
        t = tournaments.get(int(s["year"])) if "year" in s else None
        if t:
            sources.append(q.document_id("team", t["tournament_id"], s["team_id"]))
    if "player_id" in s:
        player = q.get_player(conn, s["player_id"])
        if player:
            names.append(player["full_name"])
        sources.append(q.document_id("player", s["player_id"]))
    if "manager_id" in s:
        name = _manager_name(conn, s["manager_id"])
        if name:
            names.append(name)
        sources.append(q.document_id("manager", s["manager_id"]))
    if "award_id" in s:
        t = tournaments.get(int(s["year"])) if "year" in s else None
        if t:
            awards = q.award_winners(conn, tournament_id=t["tournament_id"], award_id=s["award_id"])
            names.extend(w["award_name"] for w in awards[:1])
            sources.append(q.document_id("award", t["tournament_id"]))
    if "match_id" in s:
        match = q.get_match(conn, s["match_id"])
        if match:
            names.extend(n for n in (match["home_team_name"], match["away_team_name"]) if n)
            tournament = q.get_tournament(conn, match["tournament_id"])
            if tournament:
                years.append(int(tournament["year"]))
        sources.append(q.document_id("match", s["match_id"]))
    if not sources:
        for key in ("year", "year1", "year2"):
            t = tournaments.get(int(s[key])) if key in s else None
            if t:
                sources.append(q.document_id("tournament", t["tournament_id"]))
    names.extend(a for a in answers if _is_name_atom(a))
    return ResolvedRelation(relation_key=relation_key, subject=s, group_id=make_group_id(relation_key, s),
                            answers=tuple(answers), allowed_names=tuple(dict.fromkeys(names)),
                            allowed_years=tuple(sorted(set(years))), source_ids=tuple(dict.fromkeys(sources)))


# ─────────────────────────────────────────────
# 비교용 텍스트 정규화
# - NFKD → 결합문자 제거 → casefold → 공백 축약 → strip (악센트·대소문자 무시)
# ─────────────────────────────────────────────
def norm_text(s: str) -> str:
    """악센트·대소문자·공백 차이를 없앤 비교용 문자열.

    한글은 NFKD 로 자모 분해되지만 결합문자(Mn)가 아니라 제거되지 않는다 — 비교 양쪽에 같은 변환을
    적용하므로 일치 판정에는 영향이 없다. 한글 음절 판정이 필요한 곳은 원문에서 한다.
    """
    decomposed = unicodedata.normalize("NFKD", s)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(stripped.casefold().split())


# ─────────────────────────────────────────────
# 텍스트 내 연도 추출
# - 1800~2099 범위 4자리 숫자(앞뒤가 숫자가 아님)
# ─────────────────────────────────────────────
def extract_years(text: str) -> set[int]:
    """텍스트에 등장한 연도 집합."""
    return {int(m) for m in _YEAR_RE.findall(text)}


# ─────────────────────────────────────────────
# 엔티티 이름 색인
# - by_norm: norm_text(이름) → 원표기(동명이인·중복 정규형은 첫 항목)
# - max_tokens: 이름 최대 토큰 수(부분 구간 탐색 상한)
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class NameIndex:
    """정규화 이름 → 원표기 색인."""
    by_norm: dict[str, str]
    max_tokens: int


# ─────────────────────────────────────────────
# 엔티티 목록 → 이름 색인
# - 모든 type(tournament·team·player·manager·award) 포함
# ─────────────────────────────────────────────
def build_name_index(entities: list[dict]) -> NameIndex:
    """entity_names.json 의 entities 목록으로 NameIndex 를 만든다."""
    by_norm: dict[str, str] = {}
    max_tokens = 1
    for entity in entities:
        name = entity.get("name") or ""
        key = norm_text(name)
        if not key:
            continue
        by_norm.setdefault(key, name)
        max_tokens = max(max_tokens, len(key.split()))
    return NameIndex(by_norm=by_norm, max_tokens=max_tokens)


# ─────────────────────────────────────────────
# entity_names.json → 이름 색인
# - 기본 경로 get_paths().entity_names
# ─────────────────────────────────────────────
def load_name_index(path: Path | None = None) -> NameIndex:
    """entity_names.json 을 읽어 NameIndex 를 만든다."""
    path = Path(path) if path is not None else get_paths().entity_names
    data = json.loads(path.read_text(encoding="utf-8"))
    return build_name_index(data["entities"])


# ─────────────────────────────────────────────
# 라틴 토큰 run 분할
# - 토큰 사이가 공백뿐이면 같은 run, 그 밖의 문자(한글·쉼표·숫자)가 끼면 run 이 끊긴다
# ─────────────────────────────────────────────
def _latin_runs(text: str) -> list[list[str]]:
    """텍스트의 라틴 문자 토큰 run 목록."""
    runs: list[list[str]] = []
    last_end = None
    for m in _TOKEN_RE.finditer(text):
        if last_end is not None and runs and text[last_end:m.start()].isspace():
            runs[-1].append(m.group())
        else:
            runs.append([m.group()])
        last_end = m.end()
    return runs


# ─────────────────────────────────────────────
# 텍스트 내 영문 고유명사 탐지 (10·16 재사용)
# - run 안에서 왼쪽부터 가장 긴 일치 구간(≤ max_tokens)을 취하고 그 뒤로 건너뜀 → 겹침 없음
# - 반환 = 원표기, 등장 순, 중복 제거
# ─────────────────────────────────────────────
def find_entity_mentions(text: str, index: NameIndex) -> list[str]:
    """텍스트에 등장한 Canonical 엔티티 이름(원표기) 목록."""
    found: list[str] = []
    for run in _latin_runs(text):
        i = 0
        while i < len(run):
            for length in range(min(index.max_tokens, len(run) - i), 0, -1):
                name = index.by_norm.get(norm_text(" ".join(run[i:i + length])))
                if name is not None:
                    found.append(name)
                    i += length
                    break
            else:
                i += 1
    return list(dict.fromkeys(found))


# ─────────────────────────────────────────────
# 검증 결과
# ─────────────────────────────────────────────
@dataclass
class VerifyResult:
    """verify_qa 판정(ok)과 오류 코드 목록."""
    ok: bool
    errors: list[str]


# ─────────────────────────────────────────────
# 정답 원자 값이 답변에 있는지 (규칙 3)
# - 예/아니오: 답변 첫 토큰(구두점 제거) 비교
# - 숫자: 앞뒤가 숫자가 아님 — '\b' 는 '3골' 처럼 한글이 붙으면 경계가 아니라서 쓰지 않는다
# - 한국어 라벨: 앞 글자가 한글 음절·숫자가 아닐 때만 ('우승'↛'준우승', '8강'↛'16강')
# - 그 밖(영문 이름): norm_text 부분 문자열
# ─────────────────────────────────────────────
def _atom_present(atom: str, answer: str) -> bool:
    """정답 원자 값 하나가 답변에 나타나는지."""
    if atom in (YES, NO):
        tokens = answer.split()
        return bool(tokens) and tokens[0].strip(",.!?:;") == atom
    if atom.isdigit():
        return re.search(rf"(?<!\d){atom}(?!\d)", answer) is not None
    if _HANGUL_RE.search(atom):
        for m in re.finditer(re.escape(atom), answer):
            prev = answer[m.start() - 1] if m.start() > 0 else ""
            if not (_HANGUL_RE.match(prev) or prev.isdigit()):
                return True
        return False
    return norm_text(atom) in norm_text(answer)


# ─────────────────────────────────────────────
# 범위 밖 QA 검증 (규칙 6)
# - 여자 월드컵은 연도와 무관하게 범위 밖
# ─────────────────────────────────────────────
def _verify_out_of_scope(conn: sqlite3.Connection, qa: Mapping[str, Any]) -> list[str]:
    """범위 밖 QA 의 거절 답변·범위 밖 연도를 확인한다."""
    errors = []
    year = qa.get("subject", {}).get("year")
    if qa["relation_key"] != WOMENS_RELATION:
        if year is None or int(year) in {t["year"] for t in q.list_tournaments(conn)}:
            errors.append("in_scope_year")
    if not any(marker in qa["answer"] for marker in REFUSAL_MARKERS):
        errors.append("not_refusal")
    return errors


# ─────────────────────────────────────────────
# QA 자동 검증 (09·10 공용, 결정적)
# - 규칙: 1 empty / 2 relation_not_found / 3 missing_atom / 4 foreign_year / 5 foreign_name / 6 범위 밖
# - 대상 relation = hops 가 있으면 각 hop + 최종 relation, 없으면 최종 relation
# ─────────────────────────────────────────────
def verify_qa(conn: sqlite3.Connection, qa: Mapping[str, Any], names: NameIndex) -> VerifyResult:
    """QA 질문/답변이 Canonical 사실과 일치하고 무관한 연도·이름을 담지 않는지 검사한다."""
    question, answer = (qa.get("question") or "").strip(), (qa.get("answer") or "").strip()
    if not question or not answer:
        return VerifyResult(False, ["empty"])
    if qa["relation_key"].startswith(OUT_OF_SCOPE_PREFIX):
        errors = _verify_out_of_scope(conn, qa)
        return VerifyResult(not errors, errors)

    targets = [(h["relation_key"], h["subject"]) for h in qa.get("hops") or []]
    targets.append((qa["relation_key"], qa["subject"]))
    rels: list[ResolvedRelation] = []
    errors: list[str] = []
    for key, subject in targets:
        try:
            rels.append(resolve_relation(conn, key, subject))
        except (KeyError, RelationNotFound):
            errors.append(f"relation_not_found:{key}")
    if errors:
        return VerifyResult(False, errors)

    for atom in dict.fromkeys(a for rel in rels for a in rel.answers):
        if not _atom_present(atom, answer):
            errors.append(f"missing_atom:{atom}")
    text = f"{question} {answer}"
    allowed_years = {y for rel in rels for y in rel.allowed_years}
    errors.extend(f"foreign_year:{y}" for y in sorted(extract_years(text) - allowed_years))
    allowed_names = {norm_text(n) for rel in rels for n in rel.allowed_names}
    errors.extend(f"foreign_name:{n}" for n in find_entity_mentions(text, names) if norm_text(n) not in allowed_names)
    return VerifyResult(not errors, errors)
