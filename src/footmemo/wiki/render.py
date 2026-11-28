# -*- coding: utf-8 -*-
"""지식 문서 순수 렌더 — build.py(문서 생성)·16 검증·21 Oracle H(front matter 파싱)가 쓴다.

원칙: I/O·DB·시간 의존이 없는 순수 함수만 둔다(같은 입력 → 같은 바이트, 07 spec 5장 결정성).
본문은 한국어 문장, 고유명사(선수·팀·국가·감독·대회·상·경기장·도시)는 Canonical 영문 원표기 그대로
(FR-07, D22 — 번역·음역 금지). 값이 없으면 줄을 생략하고 "없음"을 지어내지 않는다.
문서 ID·팀 성적 라벨은 canonical.queries 가 단일 출처(SQL 은 쓰지 않음). pyyaml 의존.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Mapping
from typing import Any, TypedDict

import yaml

from footmemo.canonical.queries import document_id

logger = logging.getLogger(__name__)

STAGE_LABELS_KO = {"group stage": "조별리그", "round of 16": "16강", "quarter-finals": "8강",
                   "semi-finals": "4강", "third-place match": "3위 결정전", "final": "결승"}
POSITION_LABELS_KO = {"goal keeper": "골키퍼", "defender": "수비수", "midfielder": "미드필더", "forward": "공격수"}

# front matter 키 순서 (07 spec 3.1 — 16·21 이 이 4필드에 의존)
FRONT_MATTER_KEYS = ("document_id", "entity_type", "title", "source_table", "source_record_ids",
                     "dataset_version")
SOURCE_TABLES = {"tournament": "tournaments", "team": "tournament_teams", "player": "players",
                 "match": "matches", "manager": "managers", "award": "award_winners"}

# 미매핑 라벨 경고 1회 기록용 (빌드 수천 건에서 같은 경고 반복 방지)
_WARNED: set[tuple[str, str]] = set()


# ─────────────────────────────────────────────
# 렌더 입력 타입 (06 queries 반환 dict 묶음 + 메타)
# - build.py 가 채우고 render_* 가 읽는다. 키는 queries 반환 키 그대로
# ─────────────────────────────────────────────
class TournamentDoc(TypedDict):
    """대회 문서 입력."""
    tournament: dict
    standings: list[dict]
    final_match: dict | None
    awards: list[dict]
    counts: dict | None
    teams: list[dict]             # tournament_teams 행 + result_label
    dataset_version: str
    source_record_ids: list[str]


# ─────────────────────────────────────────────
# 대회별 팀 문서 입력
# ─────────────────────────────────────────────
class TeamDoc(TypedDict):
    """대회별 팀 문서 입력."""
    tournament: dict
    team: dict                    # {team_id, team_name}
    result_label: str | None
    managers: list[dict]
    matches: list[dict]
    goals: list[dict]             # 이 팀 득점으로 기록된 match_goals 행 (자책골 포함)
    squad: list[dict]
    dataset_version: str
    source_record_ids: list[str]


# ─────────────────────────────────────────────
# 선수 문서 입력
# ─────────────────────────────────────────────
class PlayerDoc(TypedDict):
    """선수 문서 입력."""
    player: dict
    tournaments: list[dict]       # player_tournaments 행 + tournament_name + appearance summary 키
    goals: list[dict]             # player_goals(자책골 제외)
    own_goals: list[dict]         # player_goals 중 own_goal=1 + tournament_name
    shootout: list[dict]          # player_shootout_kicks
    awards: list[dict]
    dataset_version: str
    source_record_ids: list[str]


# ─────────────────────────────────────────────
# 경기 문서 입력
# ─────────────────────────────────────────────
class MatchDoc(TypedDict):
    """경기 문서 입력."""
    match: dict
    tournament_name: str
    goals: list[dict]
    shootout: list[dict]
    home_managers: list[dict]
    away_managers: list[dict]
    dataset_version: str
    source_record_ids: list[str]


# ─────────────────────────────────────────────
# 감독 문서 입력
# ─────────────────────────────────────────────
class ManagerDoc(TypedDict):
    """감독 문서 입력."""
    manager: dict
    tournaments: list[dict]       # manager_tournaments 행 + tournament_name + result_label
    dataset_version: str
    source_record_ids: list[str]


# ─────────────────────────────────────────────
# 대회별 수상 문서 입력
# ─────────────────────────────────────────────
class AwardDoc(TypedDict):
    """대회별 수상 문서 입력."""
    tournament: dict
    winners: list[dict]
    dataset_version: str
    source_record_ids: list[str]


# ─────────────────────────────────────────────
# 파일명용 slug
# - NFKD → 결합 문자 제거 → 소문자 → [^a-z0-9]+ → '_' (07 spec 3장)
# ─────────────────────────────────────────────
def slug(s: str) -> str:
    """이름을 ASCII 파일명 조각으로 바꾼다. 빈 결과면 'x'.

    Mandžukić 처럼 결합 문자로 분해되는 글자는 기반 문자만 남긴다. 분해되지 않는 비ASCII 는 '_' 로 접힌다.
    """
    text = unicodedata.normalize("NFKD", s)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    return text or "x"


# ─────────────────────────────────────────────
# 문서 상대경로
# - ID 를 파일명에 넣어 동명이인 충돌 제거 (WMP 예시와 다른 의도적 변경)
# ─────────────────────────────────────────────
def document_filename(kind: str, record: Mapping[str, Any]) -> str:
    """문서 종류와 레코드로 documents/ 기준 상대경로를 만든다."""
    if kind == "tournament":
        return f"tournaments/{record['year']}.md"
    if kind == "team":
        return f"teams/{record['year']}_{slug(record['team_name'])}_{record['team_id'].lower()}.md"
    if kind == "player":
        return f"players/{slug(record['full_name'])}_{record['player_id'].lower()}.md"
    if kind == "match":
        return (f"matches/{record['match_id'].lower()}_{slug(record['home_team_name'])}"
                f"_vs_{slug(record['away_team_name'])}.md")
    if kind == "manager":
        return f"managers/{slug(record['full_name'])}_{record['manager_id'].lower()}.md"
    if kind == "award":
        return f"awards/{record['year']}.md"
    raise ValueError(f"알 수 없는 문서 종류: {kind!r}")


# ─────────────────────────────────────────────
# front matter 직렬화
# - 키 순서는 FRONT_MATTER_KEYS 고정, 그 외 키는 넣지 않음
# ─────────────────────────────────────────────
def render_front_matter(meta: Mapping[str, Any]) -> str:
    """메타 dict 를 `---` 로 감싼 YAML front matter 문자열로 만든다."""
    ordered = {key: meta[key] for key in FRONT_MATTER_KEYS}
    dumped = yaml.safe_dump(ordered, allow_unicode=True, sort_keys=False, default_flow_style=False)
    return f"---\n{dumped}---\n"


# ─────────────────────────────────────────────
# 문서 파싱 → (front matter, body)
# - 16·21 이 document_id·source_record_ids 를 읽는 공용 파서
# ─────────────────────────────────────────────
def parse_document(text: str) -> tuple[dict, str]:
    """문서 텍스트를 front matter dict 와 본문으로 나눈다. front matter 가 없으면 ValueError."""
    if not text.startswith("---\n"):
        raise ValueError("front matter 없음: 문서가 '---' 로 시작하지 않음")
    end = text.find("\n---\n", 3)
    if end < 0:
        raise ValueError("front matter 닫는 '---' 없음")
    meta = yaml.safe_load(text[4:end + 1])
    if not isinstance(meta, dict):
        raise ValueError("front matter 가 매핑이 아님")
    return meta, text[end + len("\n---\n"):]


# ─────────────────────────────────────────────
# 한국어 라벨 조회
# - 매핑에 없으면 원문 그대로 + (kind, 값)별 경고 1회 (빌드 실패 아님, 07 spec 3.2)
# ─────────────────────────────────────────────
def _label(mapping: Mapping[str, str], value: str | None, kind: str) -> str | None:
    """원문 값을 한국어 라벨로 바꾼다."""
    if value is None:
        return None
    if value in mapping:
        return mapping[value]
    if (kind, value) not in _WARNED:
        _WARNED.add((kind, value))
        logger.warning("한국어 라벨 매핑 없음(%s): %r — 원문 그대로 출력", kind, value)
    return value


# ─────────────────────────────────────────────
# 문서 조립 (front matter + 제목 + 본문 줄)
# - source_record_ids 는 여기서 중복 제거·정렬 (호출부 순서와 무관하게 결정적)
# ─────────────────────────────────────────────
def _document(kind: str, doc_id: str, title: str, data: Mapping[str, Any], lines: list[str]) -> str:
    """front matter 와 본문 줄을 합쳐 문서 문자열을 만든다."""
    meta = {"document_id": doc_id, "entity_type": kind, "title": title, "source_table": SOURCE_TABLES[kind],
            "source_record_ids": sorted(set(data["source_record_ids"])),
            "dataset_version": data["dataset_version"]}
    body = "\n".join([f"# {title}", "", *lines]).rstrip("\n") + "\n"
    return render_front_matter(meta) + "\n" + body


# ─────────────────────────────────────────────
# `- 라벨: 값` 한 줄 (값 없으면 생략)
# ─────────────────────────────────────────────
def _item(label: str, value: Any) -> list[str]:
    """값이 있으면 목록 한 줄을, 없으면 빈 목록을 반환한다."""
    if value is None or value == "":
        return []
    return [f"- {label}: {value}"]


# ─────────────────────────────────────────────
# Markdown 표
# - None 셀은 빈 칸 (값을 지어내지 않음)
# ─────────────────────────────────────────────
def _table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    """헤더와 행으로 Markdown 표 줄 목록을 만든다."""
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for row in rows:
        out.append("| " + " | ".join("" if cell is None else str(cell) for cell in row) + " |")
    return out


# ─────────────────────────────────────────────
# 소제목 + 내용 (내용이 없으면 소제목도 생략)
# ─────────────────────────────────────────────
def _section(title: str, lines: list[str]) -> list[str]:
    """`## 제목` 과 내용 줄을 빈 줄로 구분해 반환한다."""
    return ["", f"## {title}", "", *lines] if lines else []


# ─────────────────────────────────────────────
# 승부차기 스코어 문자열 (없으면 None)
# ─────────────────────────────────────────────
def _shootout_score(match: Mapping[str, Any]) -> str | None:
    """`Argentina 4-2 France` 형식 승부차기 스코어."""
    if not match.get("penalty_shootout"):
        return None
    return (f"{match['home_team_name']} {match['home_team_score_penalties']}-"
            f"{match['away_team_score_penalties']} {match['away_team_name']}")


# ─────────────────────────────────────────────
# 경기 스코어 문자열
# ─────────────────────────────────────────────
def _score(match: Mapping[str, Any]) -> str:
    """`Argentina 3-3 France` 형식 경기 스코어."""
    return (f"{match['home_team_name']} {match['home_team_score']}-{match['away_team_score']} "
            f"{match['away_team_name']}")


# ─────────────────────────────────────────────
# 득점 한 줄 설명 (분·선수·팀·PK/자책골)
# - 자책골은 득점 인정 팀(team_name)과 선수를 함께 표기
# ─────────────────────────────────────────────
def _goal_text(goal: Mapping[str, Any]) -> str:
    """득점 기록 한 줄 문자열."""
    if goal["own_goal"]:
        return f"{goal['minute_label']} {goal['player_name']} (자책골, {goal['team_name']} 득점)"
    suffix = ", PK" if goal["penalty"] else ""
    return f"{goal['minute_label']} {goal['player_name']} ({goal['team_name']}{suffix})"


# ─────────────────────────────────────────────
# 대회 문서
# - 순위·결승·수상·집계·참가 팀 (07 spec 3.2)
# ─────────────────────────────────────────────
def render_tournament(data: TournamentDoc) -> str:
    """대회 문서를 렌더한다."""
    t = data["tournament"]
    period = f"{t['start_date']} ~ {t['end_date']}" if t.get("start_date") and t.get("end_date") else None
    lines = [*_item("대회명", t["tournament_name"]), *_item("연도", t["year"]), *_item("기간", period),
             *_item("개최국", t.get("host_country")), *_item("참가 팀 수", t.get("count_teams"))]
    standing_labels = {1: "우승", 2: "준우승", 3: "3위", 4: "4위"}
    for row in data["standings"]:
        lines += _item(standing_labels.get(row["position"], f"{row['position']}위"), row["team_name"])
    final = data["final_match"]
    if final is not None:
        text = _score(final)
        extras = (["연장전"] if final.get("extra_time") else []) + (
            [f"승부차기 {_shootout_score(final)}"] if final.get("penalty_shootout") else [])
        lines += _item("결승 결과", text + (f" ({', '.join(extras)})" if extras else ""))
    counts = data["counts"]
    if counts is not None:
        lines += _item("경기 수", counts["matches"])
        lines += _item("경기 중 득점 수(승부차기 제외)", counts["goals_in_play"])
    awards = [f"- {w['award_name']}: {w['player_name']} ({w['team_name']})"
              + (" — 공동 수상" if w.get("shared") else "") for w in data["awards"]]
    lines += _section("수상", awards)
    lines += _section("참가 팀", _table(["팀", "최종 성적"],
                                        [[r["team_name"], r.get("result_label")] for r in data["teams"]]))
    return _document("tournament", document_id("tournament", t["tournament_id"]), t["tournament_name"],
                     data, lines)


# ─────────────────────────────────────────────
# 대회별 팀 문서
# - 결과는 팀 기준 승/무/패 (winner_team_id 기준, 승부차기 승자 포함)
# - 득점자: 자책골은 "자책골(상대 선수명)" 으로 별도 표기
# ─────────────────────────────────────────────
def render_team(data: TeamDoc) -> str:
    """대회별 팀 문서를 렌더한다."""
    t, team = data["tournament"], data["team"]
    team_id = team["team_id"]
    title = f"{team['team_name']}의 {t['year']} FIFA 월드컵"
    managers = ", ".join(m["manager_name"] for m in data["managers"]) or None
    lines = [*_item("대회", t["tournament_name"]), *_item("팀", team["team_name"]),
             *_item("최종 성적", data["result_label"]), *_item("감독", managers)]
    rows = []
    for m in data["matches"]:
        home = m["home_team_id"] == team_id
        opponent = m["away_team_name"] if home else m["home_team_name"]
        mine, theirs = ((m["home_team_score"], m["away_team_score"]) if home
                        else (m["away_team_score"], m["home_team_score"]))
        shootout = None
        if m.get("penalty_shootout"):
            p_home, p_away = m["home_team_score_penalties"], m["away_team_score_penalties"]
            shootout = f"{p_home}-{p_away}" if home else f"{p_away}-{p_home}"
        result = "무" if m["winner_team_id"] is None else ("승" if m["winner_team_id"] == team_id else "패")
        rows.append([m["match_date"], _label(STAGE_LABELS_KO, m["stage_name"], "stage"), opponent,
                     f"{mine}-{theirs}", shootout, result])
    lines += _section("경기", _table(["날짜", "단계", "상대", "스코어", "승부차기", "결과"], rows))
    scorers: dict[str, list[int]] = {}
    for g in data["goals"]:
        key = f"자책골({g['player_name']})" if g["own_goal"] else g["player_name"]
        entry = scorers.setdefault(key, [0, 0])
        entry[0] += 1
        entry[1] += 1 if g["penalty"] and not g["own_goal"] else 0
    ordered = sorted(scorers.items(), key=lambda kv: (kv[0].startswith("자책골("), -kv[1][0], kv[0]))
    lines += _section("득점자", [f"- {name}: {n}골" + (f" (PK {pk}골)" if pk else "")
                               for name, (n, pk) in ordered])
    lines += _section("선수단", _table(["등번호", "이름", "포지션"], [
        [p["shirt_number"], p["player_name"], _label(POSITION_LABELS_KO, p["position_name"], "position")]
        for p in data["squad"]]))
    return _document("team", document_id("team", t["tournament_id"], team_id), title, data, lines)


# ─────────────────────────────────────────────
# 선수 문서
# - 등록만 된 대회는 "출전 기록 없음(선수단 등록)" 명시
# - 경기 중 득점은 자책골 제외, 자책골·승부차기는 별도 줄 (FR-03)
# ─────────────────────────────────────────────
def render_player(data: PlayerDoc) -> str:
    """선수 문서를 렌더한다."""
    p = data["player"]
    goals, own_goals = data["goals"], data["own_goals"]
    penalties = sum(1 for g in goals if g["penalty"])
    lines = [*_item("이름", p["full_name"]), *_item("생년월일", p.get("birth_date")),
             f"- 경기 중 득점(자책골·승부차기 제외): {len(goals)}골" + (f" (PK {penalties}골)" if penalties else "")]
    if own_goals:
        lines.append(f"- 자책골: {len(own_goals)}골")
    kicks = data["shootout"]
    if kicks:
        made = sum(1 for k in kicks if k["converted"])
        lines.append(f"- 승부차기: 성공 {made}회, 실패 {len(kicks) - made}회")
    for row in data["tournaments"]:
        tid = row["tournament_id"]
        if row["matches"]:
            played = f"{row['matches']}경기 (선발 {row['starts']}, 교체 {row['sub_appearances']})"
        else:
            played = "출전 기록 없음(선수단 등록)"
        t_goals = [g for g in goals if g["tournament_id"] == tid]
        t_pk = sum(1 for g in t_goals if g["penalty"])
        body = [*_item("소속 팀", row["team_name"]), *_item("등번호", row.get("shirt_number")),
                *_item("포지션", _label(POSITION_LABELS_KO, row.get("position_name"), "position")),
                *_item("출전", played)]
        if t_goals:
            body.append(f"- 득점: {len(t_goals)}골" + (f" (PK {t_pk}골)" if t_pk else ""))
        lines += _section(row["tournament_name"], body)
    lines += _section("자책골 기록", [
        f"- {g['tournament_name']} {g['match_date']} {g['minute_label']}: {g['team_name']} 득점으로 기록"
        for g in own_goals])
    lines += _section("승부차기 기록", [
        f"- {k['tournament_name']} {k['match_date']} {k['home_team_name']} vs {k['away_team_name']}"
        f" ({k['team_name']}): {'성공' if k['converted'] else '실패'}" for k in kicks])
    lines += _section("수상", [f"- {a['tournament_name']} {a['award_name']} ({a['team_name']})"
                               + (" — 공동 수상" if a.get("shared") else "") for a in data["awards"]])
    return _document("player", document_id("player", p["player_id"]), p["full_name"], data, lines)


# ─────────────────────────────────────────────
# 경기 문서
# - 승자 = winner_team_id (승부차기 승자 포함), 없으면 "무승부"
# - 승부차기 키커에 순번을 붙이지 않음: Fjelstul penalty_kicks 에 킥 순서 컬럼이 없음
# ─────────────────────────────────────────────
def render_match(data: MatchDoc) -> str:
    """경기 문서를 렌더한다.

    kick_id 순은 실제 킥 순서가 아니라 팀별로 묶인 순서(실측 M-2022-64: Argentina 4킥 → France 4킥)라
    순번을 붙이면 사실이 아닌 정보가 된다(16 검증 근거 오염).
    """
    m = data["match"]
    title = f"{m['home_team_name']} vs {m['away_team_name']} ({m['match_date']})"
    if m["winner_team_id"] is None:
        winner = "무승부"
    else:
        winner = m["home_team_name"] if m["winner_team_id"] == m["home_team_id"] else m["away_team_name"]
    lines = [*_item("대회", data["tournament_name"]),
             *_item("단계", _label(STAGE_LABELS_KO, m.get("stage_name"), "stage")),
             *_item("조", m.get("group_name")), *_item("날짜", m.get("match_date")),
             *_item("경기장", m.get("stadium_name")), *_item("도시", m.get("city_name")),
             f"- 대진: {m['home_team_name']}(홈) vs {m['away_team_name']}(원정)",
             f"- 스코어: {_score(m)}", f"- 연장전: {'있음' if m.get('extra_time') else '없음'}",
             *_item("승부차기", _shootout_score(m)), f"- 승자: {winner}"]
    for side, managers in ((m["home_team_name"], data["home_managers"]), (m["away_team_name"], data["away_managers"])):
        lines += _item(f"{side} 감독", ", ".join(x["manager_name"] for x in managers) or None)
    lines += _section("득점 기록", [f"- {_goal_text(g)}" for g in data["goals"]])
    lines += _section("승부차기 키커", [
        "원본 데이터에 실제 킥 순서 정보가 없어 팀별로 나열한다.", "",
        *_table(["팀", "키커", "결과"], [[k["team_name"], k["player_name"], "성공" if k["converted"] else "실패"]
                                       for k in data["shootout"]])] if data["shootout"] else [])
    return _document("match", document_id("match", m["match_id"]), title, data, lines)


# ─────────────────────────────────────────────
# 감독 문서
# ─────────────────────────────────────────────
def render_manager(data: ManagerDoc) -> str:
    """감독 문서를 렌더한다."""
    mg = data["manager"]
    lines = [*_item("이름", mg["full_name"]), *_item("국적", mg.get("country_name"))]
    lines += _section("지도 이력", _table(["대회", "팀", "최종 성적"], [
        [r["tournament_name"], r["team_name"], r.get("result_label")] for r in data["tournaments"]]))
    return _document("manager", document_id("manager", mg["manager_id"]), mg["full_name"], data, lines)


# ─────────────────────────────────────────────
# 대회별 수상 문서
# - 상 이름별 수상자, shared=1 은 "공동 수상"
# ─────────────────────────────────────────────
def render_award(data: AwardDoc) -> str:
    """대회별 수상 문서를 렌더한다."""
    t = data["tournament"]
    title = f"{t['tournament_name']} 수상자"
    lines = [*_item("대회", t["tournament_name"])]
    by_award: dict[str, list[str]] = {}
    for w in data["winners"]:
        by_award.setdefault(w["award_name"], []).append(
            f"- {w['player_name']} ({w['team_name']})" + (" — 공동 수상" if w.get("shared") else ""))
    for award_name, winners in by_award.items():
        lines += _section(award_name, winners)
    return _document("award", document_id("award", t["tournament_id"]), title, data, lines)
