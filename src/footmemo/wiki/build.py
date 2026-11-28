# -*- coding: utf-8 -*-
"""지식 문서 빌드 — `footmemo build-docs` 가 Canonical(06)에서 data/documents/ 를 만든다(FR-05·06).

원칙: 조회는 footmemo.canonical.queries 만 쓴다(SQL 직접 작성 금지, 07 spec 2장). 출력은 tmp 디렉터리에
모두 쓰고 검증한 뒤 rename 으로 교체한다 — 실패하면 tmp 만 지우고 기존 documents/ 는 그대로(07 spec 6장).
직전 세대는 documents.prev/ 1개만 보관(Canonical 에서 결정적으로 재생성 가능한 산출물).
문서 본문·front matter 에 시각을 넣지 않는다(재빌드 바이트 동일). 무거운 패키지 import 없음.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from footmemo.canonical import queries as q
from footmemo.canonical.db import connect_ro
from footmemo.common.paths import get_paths
from footmemo.common.runmeta import collect_run_meta, write_run_meta
from footmemo.wiki import render

ENTITY_TYPES = ("tournament", "team", "player", "match", "manager", "award")


# ─────────────────────────────────────────────
# 문서 빌드 오류 (cli.main 이 '오류: ...' + exit 1)
# - tmp 잔해 존재, 검증 실패
# ─────────────────────────────────────────────
class DocsBuildError(Exception):
    """문서 빌드 전제·검증 실패."""
    exit_code = 1


# ─────────────────────────────────────────────
# 빌드 결과
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class DocsBuildResult:
    """출력 디렉터리·유형별 문서 수·데이터셋 버전."""
    out_dir: Path
    counts: dict[str, int]
    dataset_version: str


# ─────────────────────────────────────────────
# 팀 성적 라벨 + 근거 레코드 ID
# - team_result 는 standings 1~4위 우선 → 해당 standings 행도 근거로 기록
# ─────────────────────────────────────────────
def _result(conn: sqlite3.Connection, standings: dict[str, list[dict]], tournament_id: str,
            team_id: str) -> tuple[str | None, list[str]]:
    """(성적 한국어 라벨, 근거 레코드 ID 목록)을 반환한다."""
    result = q.team_result(conn, tournament_id, team_id)
    ids = [f"tournament_teams:{tournament_id}:{team_id}"]
    ids += [f"tournament_standings:{tournament_id}:{s['position']}"
            for s in standings.get(tournament_id, []) if s["team_id"] == team_id]
    return (result["label_ko"] if result else None), ids


# ─────────────────────────────────────────────
# 수상 행 레코드 ID (award_winners 복합키)
# ─────────────────────────────────────────────
def _award_record_id(winner: dict) -> str:
    """`award_winners:<tournament_id>:<award_id>:<player_id>` 를 만든다."""
    return f"award_winners:{winner['tournament_id']}:{winner['award_id']}:{winner['player_id']}"


# ─────────────────────────────────────────────
# 전체 문서 생성 (상대경로, 텍스트)
# - 순서: tournament → team → player → match → manager → award, 각 queries 정렬 순
# - 대상: 전 대회 / tournament_teams 전 행 / players 전 행 / 전 경기 / 전 감독 / 수상자 있는 대회
# ─────────────────────────────────────────────
def collect_documents(conn: sqlite3.Connection) -> Iterator[tuple[str, str]]:
    """Canonical 을 조회해 모든 문서를 결정적 순서로 생성한다.

    source_record_ids 는 본문에 쓰인 사실 행(대회·참가팀·순위·감독 배정·스쿼드·경기·득점·승부차기·출전·수상)
    과 문서 자신의 엔티티 행만 기록한다. 이름 조인용 teams/players/awards 조회 행은 넣지 않는다(노이즈 방지).
    """
    version = q.dataset_meta(conn)["dataset_version"]
    tournaments = q.list_tournaments(conn)
    names = {t["tournament_id"]: t["tournament_name"] for t in tournaments}
    standings = {t["tournament_id"]: q.tournament_standings(conn, t["tournament_id"]) for t in tournaments}
    counts = {row["tournament_id"]: row for row in q.tournament_counts(conn)}
    all_awards = q.award_winners(conn)

    for t in tournaments:
        tid = t["tournament_id"]
        final = q.final_match(conn, tid)
        awards = [w for w in all_awards if w["tournament_id"] == tid]
        teams, ids = [], [f"tournaments:{tid}"]
        for row in q.tournament_teams(conn, tid):
            label, result_ids = _result(conn, standings, tid, row["team_id"])
            teams.append({**row, "result_label": label})
            ids += result_ids
        ids += [f"tournament_standings:{tid}:{s['position']}" for s in standings[tid]]
        ids += [f"matches:{final['match_id']}"] if final else []
        ids += [_award_record_id(w) for w in awards]
        yield render.document_filename("tournament", t), render.render_tournament({
            "tournament": t, "standings": standings[tid], "final_match": final, "awards": awards,
            "counts": counts.get(tid), "teams": teams, "dataset_version": version, "source_record_ids": ids})

    for t in tournaments:
        tid = t["tournament_id"]
        for row in q.tournament_teams(conn, tid):
            team_id = row["team_id"]
            label, ids = _result(conn, standings, tid, team_id)
            managers = q.team_managers(conn, tid, team_id)
            matches = q.list_matches(conn, tournament_id=tid, team_id=team_id)
            goals = [g for m in matches for g in q.match_goals(conn, m["match_id"]) if g["team_id"] == team_id]
            squad = q.squad(conn, tid, team_id)
            ids += [f"teams:{team_id}"]
            ids += [f"manager_appointments:{tid}:{team_id}:{x['manager_id']}" for x in managers]
            ids += [f"matches:{m['match_id']}" for m in matches]
            ids += [f"goals:{g['goal_id']}" for g in goals]
            ids += [f"squads:{tid}:{team_id}:{p['player_id']}" for p in squad]
            yield render.document_filename("team", {**row, "year": t["year"]}), render.render_team({
                "tournament": t, "team": {"team_id": team_id, "team_name": row["team_name"]},
                "result_label": label, "managers": managers, "matches": matches, "goals": goals, "squad": squad,
                "dataset_version": version, "source_record_ids": ids})

    for p in q.list_players(conn):
        pid = p["player_id"]
        entries = []
        ids = [f"players:{pid}"]
        for row in q.player_tournaments(conn, pid):
            summary = q.player_appearance_summary(conn, pid, row["tournament_id"])
            entries.append({**row, **summary, "tournament_name": names[row["tournament_id"]]})
            ids.append(f"squads:{row['tournament_id']}:{row['team_id']}:{pid}")
        all_goals = q.player_goals(conn, pid, include_own_goals=True)
        goals = [g for g in all_goals if not g["own_goal"]]
        own_goals = [{**g, "tournament_name": names[g["tournament_id"]],
                      "match_date": q.get_match(conn, g["match_id"])["match_date"]}
                     for g in all_goals if g["own_goal"]]
        kicks = q.player_shootout_kicks(conn, pid)
        awards = [{**w, "tournament_name": names[w["tournament_id"]]} for w in all_awards if w["player_id"] == pid]
        ids += [f"player_appearances:{a['match_id']}:{pid}" for a in q.player_appearances(conn, pid)]
        ids += [f"goals:{g['goal_id']}" for g in all_goals]
        ids += [f"shootout_kicks:{k['kick_id']}" for k in kicks]
        ids += [_award_record_id(w) for w in awards]
        yield render.document_filename("player", p), render.render_player({
            "player": p, "tournaments": entries, "goals": goals, "own_goals": own_goals, "shootout": kicks,
            "awards": awards, "dataset_version": version, "source_record_ids": ids})

    for m in q.list_matches(conn):
        mid, tid = m["match_id"], m["tournament_id"]
        goals, kicks = q.match_goals(conn, mid), q.match_shootout(conn, mid)
        home_managers = q.team_managers(conn, tid, m["home_team_id"])
        away_managers = q.team_managers(conn, tid, m["away_team_id"])
        ids = [f"matches:{mid}", f"tournaments:{tid}"]
        ids += [f"goals:{g['goal_id']}" for g in goals]
        ids += [f"shootout_kicks:{k['kick_id']}" for k in kicks]
        ids += [f"manager_appointments:{tid}:{m['home_team_id']}:{x['manager_id']}" for x in home_managers]
        ids += [f"manager_appointments:{tid}:{m['away_team_id']}:{x['manager_id']}" for x in away_managers]
        yield render.document_filename("match", m), render.render_match({
            "match": m, "tournament_name": names[tid], "goals": goals, "shootout": kicks,
            "home_managers": home_managers, "away_managers": away_managers, "dataset_version": version,
            "source_record_ids": ids})

    for mg in q.list_managers(conn):
        mgid = mg["manager_id"]
        rows, ids = [], [f"managers:{mgid}"]
        for row in q.manager_tournaments(conn, mgid):
            label, result_ids = _result(conn, standings, row["tournament_id"], row["team_id"])
            rows.append({**row, "tournament_name": names[row["tournament_id"]], "result_label": label})
            ids += [f"manager_appointments:{row['tournament_id']}:{row['team_id']}:{mgid}", *result_ids]
        yield render.document_filename("manager", mg), render.render_manager({
            "manager": mg, "tournaments": rows, "dataset_version": version, "source_record_ids": ids})

    for t in tournaments:
        winners = [w for w in all_awards if w["tournament_id"] == t["tournament_id"]]
        if not winners:
            continue
        ids = [f"tournaments:{t['tournament_id']}", *(_award_record_id(w) for w in winners)]
        yield render.document_filename("award", t), render.render_award({
            "tournament": t, "winners": winners, "dataset_version": version, "source_record_ids": ids})


# ─────────────────────────────────────────────
# tmp 디렉터리 검증
# - .md 수 == index 항목 수, 전 문서 parse_document 성공·4필드 존재, document_id 유일 (07 spec 4장 3)
# ─────────────────────────────────────────────
def _validate(tmp: Path, index: dict) -> None:
    """생성된 tmp 디렉터리를 검증한다. 실패 시 DocsBuildError."""
    files = sorted(tmp.rglob("*.md"))
    if len(files) != len(index["documents"]):
        raise DocsBuildError(f"문서 파일 수 {len(files)} != index 항목 수 {len(index['documents'])}")
    seen: set[str] = set()
    for path in files:
        meta, _ = render.parse_document(path.read_text(encoding="utf-8"))
        missing = [k for k in ("document_id", "source_table", "source_record_ids", "dataset_version")
                   if not meta.get(k)]
        if missing:
            raise DocsBuildError(f"front matter 필드 누락 {missing}: {path.relative_to(tmp)}")
        if meta["document_id"] in seen:
            raise DocsBuildError(f"document_id 중복: {meta['document_id']}")
        seen.add(meta["document_id"])


# ─────────────────────────────────────────────
# 문서 빌드 + 디렉터리 교체
# - tmp = .<name>.tmp-<pid>, 이미 있으면 이전 실패 잔해 → 오류 (자동 삭제하지 않음)
# - 교체: documents.prev 삭제(1세대만 보관) → documents → .prev → tmp → documents
# - 실패: 이번 실행이 만든 tmp 만 제거하고 재발생, documents/ 불변
# ─────────────────────────────────────────────
def build_documents(conn: sqlite3.Connection, out_dir: Path) -> DocsBuildResult:
    """모든 문서를 tmp 에 쓰고 검증한 뒤 out_dir 과 교체한다.

    rename 교체라 16·21 은 항상 완전한 한 세대만 본다. tmp 잔해를 지우지 않는 이유: 다른 프로세스의
    진행 중 빌드이거나 원인 조사가 필요한 실패 흔적일 수 있으므로 사람이 확인 후 지운다.
    """
    out_dir = Path(out_dir)
    tmp = out_dir.parent / f".{out_dir.name}.tmp-{os.getpid()}"
    prev = out_dir.parent / f"{out_dir.name}.prev"
    if tmp.exists():
        raise DocsBuildError(f"이전 실패 잔해가 남아 있음: {tmp} — 확인 후 제거하고 다시 실행")
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    tmp.mkdir()
    moved_old = False
    try:
        version = q.dataset_meta(conn)["dataset_version"]
        counts = dict.fromkeys(ENTITY_TYPES, 0)
        entries = []
        for rel_path, text in collect_documents(conn):
            path = tmp / rel_path
            if path.exists():
                raise DocsBuildError(f"문서 경로 중복: {rel_path}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            meta, _ = render.parse_document(text)
            counts[meta["entity_type"]] += 1
            entries.append({"document_id": meta["document_id"], "entity_type": meta["entity_type"],
                            "title": meta["title"], "path": rel_path})
        index = {"schema_version": 1, "dataset_version": version,
                 "documents": sorted(entries, key=lambda e: e["document_id"])}
        (tmp / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        write_run_meta(tmp, collect_run_meta(command="build-docs", data_files=[get_paths().canonical_db],
                                             extra={"dataset_version": version, "counts": counts}))
        _validate(tmp, index)
        if out_dir.exists():
            if prev.exists():
                shutil.rmtree(prev)
            out_dir.rename(prev)
            moved_old = True
        tmp.rename(out_dir)
    except BaseException:
        if moved_old and not out_dir.exists():
            prev.rename(out_dir)
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return DocsBuildResult(out_dir=out_dir, counts=counts, dataset_version=version)


# ─────────────────────────────────────────────
# `build-docs` 서브커맨드 등록 (옵션 없음)
# ─────────────────────────────────────────────
def register(subparsers) -> None:
    """build-docs 서브커맨드를 등록한다."""
    parser = subparsers.add_parser("build-docs", help="Canonical → data/documents/ Markdown 지식 문서")
    parser.set_defaults(func=run)


# ─────────────────────────────────────────────
# `build-docs` 실행
# - canonical.sqlite 없으면 build-canonical 안내 후 1
# ─────────────────────────────────────────────
def run(args) -> int:
    """Canonical 을 읽기 전용으로 열어 문서를 빌드하고 유형별 수를 출력한다."""
    paths = get_paths()
    if not paths.canonical_db.is_file():
        print("오류: canonical.sqlite 없음: footmemo build-canonical", file=sys.stderr)
        return 1
    with closing(connect_ro(paths.canonical_db)) as conn:
        result = build_documents(conn, paths.documents)
    print("문서 수: " + ", ".join(f"{k} {v}" for k, v in result.counts.items()))
    print(f"dataset_version: {result.dataset_version}")
    print(f"출력: {result.out_dir}")
    return 0
