# -*- coding: utf-8 -*-
"""07-wiki-docs 단위테스트: 순수 렌더 함수와 fixture Canonical 기반 문서 빌드 검증(네트워크·GPU 0).

원칙: 실데이터(data/processed)를 읽지 않는다 — 입력은 tests/fixtures/raw_mini 를 years=(2018, 2022)로 빌드한
격리 루트 Canonical, 출력도 conftest 격리 루트. 케이스 ID 는 docs/harness/tasks/07-wiki-docs/test.md 기준.
"""
from __future__ import annotations

import json
import logging
import os
from contextlib import closing
from pathlib import Path

import pytest

from footmemo.canonical import queries as q
from footmemo.canonical.db import connect_ro
from footmemo.cli import main
from footmemo.common.paths import get_paths
from footmemo.preprocessing.build import build_canonical
from footmemo.wiki import render
from footmemo.wiki.build import DocsBuildError, build_documents

FIXTURE = Path(__file__).parent / "fixtures" / "raw_mini"
SOURCE_META = {"commit": "35a8667f518b07469182ae16d35574dd0e7a00fb",
               "repo_url": "https://github.com/jfjelstul/worldcup.git"}
FINAL_2022 = "matches/m-2022-64_argentina_vs_france.md"


# ─────────────────────────────────────────────
# fixture Canonical 연결
# - 격리 루트가 함수 scope(monkeypatch)라 연결도 함수 scope (실제 data/ 접근 방지)
# ─────────────────────────────────────────────
@pytest.fixture
def canonical_conn():
    """fixture CSV 로 Canonical 을 빌드하고 읽기 전용 연결을 반환한다."""
    build_canonical(csv_dir=FIXTURE, out_path=get_paths().canonical_db, source_meta=SOURCE_META,
                    years=(2018, 2022))
    with closing(connect_ro()) as conn:
        yield conn


# ─────────────────────────────────────────────
# 빌드 후 documents 디렉터리
# ─────────────────────────────────────────────
@pytest.fixture
def docs(canonical_conn) -> Path:
    """문서를 한 번 빌드하고 출력 디렉터리를 반환한다."""
    return build_documents(canonical_conn, get_paths().documents).out_dir


# ─────────────────────────────────────────────
# 문서 front matter 읽기
# ─────────────────────────────────────────────
def _meta(path: Path) -> dict:
    """문서 파일의 front matter dict."""
    return render.parse_document(path.read_text(encoding="utf-8"))[0]


# ─────────────────────────────────────────────
# 디렉터리 스냅샷 (run_meta.json 제외)
# ─────────────────────────────────────────────
def _snapshot(out_dir: Path) -> dict[str, bytes]:
    """상대경로 → 바이트 사전."""
    return {str(p.relative_to(out_dir)): p.read_bytes() for p in sorted(out_dir.rglob("*"))
            if p.is_file() and p.name != "run_meta.json"}


# ─────────────────────────────────────────────
# documents 옆 tmp 잔여 목록
# ─────────────────────────────────────────────
def _tmp_dirs() -> list[str]:
    """data/ 아래 .documents.tmp-* 이름 목록."""
    return sorted(p.name for p in get_paths().data.glob(".documents.tmp-*"))


# ─────────────────────────────────────────────
# 손으로 만든 선수 문서 입력 (DB 없음)
# ─────────────────────────────────────────────
def _player_doc() -> dict:
    """Messi 렌더 입력."""
    return {"player": {"player_id": "P-A1", "full_name": "Lionel Messi", "birth_date": "1987-06-24"},
            "tournaments": [{"tournament_id": "WC-2022", "tournament_name": "2022 FIFA Men's World Cup",
                             "year": 2022, "team_id": "T-03", "team_name": "Argentina", "shirt_number": 10,
                             "position_name": "forward", "matches": 7, "starts": 7, "sub_appearances": 0}],
            "goals": [], "own_goals": [], "shootout": [], "awards": [], "dataset_version": "v",
            "source_record_ids": ["players:P-A1"]}


# ─────────────────────────────────────────────
# 손으로 만든 경기 문서 입력 (DB 없음)
# ─────────────────────────────────────────────
def _match_doc(**overrides) -> dict:
    """결승 경기 렌더 입력. overrides 는 match dict 에 덮어쓴다."""
    match = {"match_id": "M-2022-64", "tournament_id": "WC-2022", "stage_name": "final", "group_name": None,
             "match_date": "2022-12-18", "stadium_name": "Lusail Stadium", "city_name": "Lusail",
             "home_team_id": "T-03", "home_team_name": "Argentina", "away_team_id": "T-30",
             "away_team_name": "France", "home_team_score": 3, "away_team_score": 3, "extra_time": 1,
             "penalty_shootout": 1, "home_team_score_penalties": 4, "away_team_score_penalties": 2,
             "winner_team_id": "T-03", **overrides}
    return {"match": match, "tournament_name": "2022 FIFA Men's World Cup", "goals": [], "shootout": [],
            "home_managers": [], "away_managers": [], "dataset_version": "v",
            "source_record_ids": ["matches:M-2022-64"]}


# ─────────────────────────────────────────────
# slug
# - 07 test.md R1
# ─────────────────────────────────────────────
def test_r1_slug():
    """결합 문자 제거·소문자·구분자 '_'·빈 결과 'x'."""
    assert render.slug("Kylian Mbappé") == "kylian_mbappe"
    assert render.slug("Mario Mandžukić") == "mario_mandzukic"
    assert render.slug("Côte d'Ivoire") == "cote_d_ivoire"
    assert render.slug("!!!") == "x"


# ─────────────────────────────────────────────
# 파일명 규칙
# - 07 test.md R2
# ─────────────────────────────────────────────
def test_r2_filename():
    """player·match·team 상대경로."""
    assert render.document_filename("player", {"player_id": "P-A1", "full_name": "Lionel Messi"}) \
        == "players/lionel_messi_p-a1.md"
    assert render.document_filename("match", {"match_id": "M-2022-64", "home_team_name": "Argentina",
                                              "away_team_name": "France"}) == FINAL_2022
    assert render.document_filename("team", {"year": 2022, "team_name": "Argentina", "team_id": "T-03"}) \
        == "teams/2022_argentina_t-03.md"


# ─────────────────────────────────────────────
# front matter 왕복
# - 07 test.md R3 — 키 순서는 spec 3.1 고정
# ─────────────────────────────────────────────
def test_r3_front_matter_roundtrip():
    """render_front_matter → parse_document 가 같은 메타·순서를 돌려준다."""
    meta = {"document_id": "player:P-A1", "entity_type": "player", "title": "Lionel Messi",
            "source_table": "players", "source_record_ids": ["players:P-A1"], "dataset_version": "v"}
    parsed, body = render.parse_document(render.render_front_matter(meta) + "\n# x\n")
    assert parsed == meta
    assert list(parsed) == list(render.FRONT_MATTER_KEYS)
    assert "# x" in body


# ─────────────────────────────────────────────
# front matter 없음
# - 07 test.md R4
# ─────────────────────────────────────────────
def test_r4_no_front_matter():
    """front matter 없는 문서는 ValueError."""
    with pytest.raises(ValueError):
        render.parse_document("# x")


# ─────────────────────────────────────────────
# 영문 고유명사 유지
# - 07 test.md R5 (FR-07, D22)
# ─────────────────────────────────────────────
def test_r5_english_proper_nouns():
    """선수·팀 이름은 영문 원표기, 한국어 음역 없음."""
    text = render.render_player(_player_doc())
    assert "Lionel Messi" in text and "Argentina" in text
    assert "메시" not in text and "아르헨티나" not in text


# ─────────────────────────────────────────────
# 단계 라벨 매핑
# - 07 test.md R6
# ─────────────────────────────────────────────
def test_r6_stage_label():
    """final → 결승."""
    assert "- 단계: 결승" in render.render_match(_match_doc())


# ─────────────────────────────────────────────
# 미매핑 라벨
# - 07 test.md R7 — 원문 출력 + 경고(빌드 실패 아님)
# ─────────────────────────────────────────────
def test_r7_unmapped_label(caplog):
    """매핑에 없는 단계는 원문 그대로 + warning."""
    render._WARNED.discard(("stage", "second group stage"))
    with caplog.at_level(logging.WARNING, logger="footmemo.wiki.render"):
        text = render.render_match(_match_doc(stage_name="second group stage"))
    assert "- 단계: second group stage" in text
    assert any("second group stage" in r.getMessage() for r in caplog.records)


# ─────────────────────────────────────────────
# 렌더 결정성
# - 07 test.md R8
# ─────────────────────────────────────────────
def test_r8_deterministic():
    """같은 입력 두 번 렌더 → 동일 문자열."""
    assert render.render_player(_player_doc()) == render.render_player(_player_doc())
    assert render.render_match(_match_doc()) == render.render_match(_match_doc())


# ─────────────────────────────────────────────
# 빈 값 생략
# - 07 test.md R9
# ─────────────────────────────────────────────
def test_r9_empty_value_omitted():
    """stadium_name=None 이면 경기장 줄이 없다."""
    assert "경기장" not in render.render_match(_match_doc(stadium_name=None))


# ─────────────────────────────────────────────
# 유형별 문서 수
# - 07 test.md B1
# ─────────────────────────────────────────────
def test_b1_counts(canonical_conn):
    """fixture 기준 유형별 문서 수."""
    result = build_documents(canonical_conn, get_paths().documents)
    assert result.counts == {"tournament": 2, "team": 6, "player": 13, "match": 3, "manager": 4, "award": 2}


# ─────────────────────────────────────────────
# 메타 4필드
# - 07 test.md B2 (FR-06)
# ─────────────────────────────────────────────
def test_b2_meta_fields(docs):
    """모든 문서에 document_id·source_table·source_record_ids·dataset_version."""
    files = list(docs.rglob("*.md"))
    assert files
    for path in files:
        meta = _meta(path)
        assert meta["document_id"] and meta["source_table"]
        assert isinstance(meta["source_record_ids"], list) and meta["source_record_ids"]
        assert meta["dataset_version"] == "fjelstul-35a8667-etl1-y2018_2022"


# ─────────────────────────────────────────────
# document_id 규약
# - 07 test.md B3 — 06 document_id() 결과와 동일, 전체 유일
# ─────────────────────────────────────────────
def test_b3_document_id(docs):
    """대회·팀 문서 ID 와 전체 유일성."""
    assert _meta(docs / "tournaments/2022.md")["document_id"] == q.document_id("tournament", "WC-2022")
    assert _meta(docs / "teams/2022_argentina_t-03.md")["document_id"] == "team:WC-2022:T-03"
    ids = [_meta(p)["document_id"] for p in docs.rglob("*.md")]
    assert len(ids) == len(set(ids))
    for doc_id in ids:
        kind, *keys = doc_id.split(":")
        assert q.document_id(kind, *keys) == doc_id


# ─────────────────────────────────────────────
# index.json
# - 07 test.md B4
# ─────────────────────────────────────────────
def test_b4_index(docs):
    """항목 수 == .md 수(30), document_id 정렬, path 존재."""
    index = json.loads((docs / "index.json").read_text(encoding="utf-8"))
    entries = index["documents"]
    assert index["schema_version"] == 1
    assert len(entries) == len(list(docs.rglob("*.md"))) == 30
    assert [e["document_id"] for e in entries] == sorted(e["document_id"] for e in entries)
    assert all((docs / e["path"]).is_file() for e in entries)


# ─────────────────────────────────────────────
# 결정적 출력
# - 07 test.md B5 — run_meta.json 만 다를 수 있음
# ─────────────────────────────────────────────
def test_b5_deterministic_build(canonical_conn):
    """두 번 빌드한 문서·index 가 바이트 동일."""
    out = get_paths().documents
    first = _snapshot(build_documents(canonical_conn, out).out_dir)
    second = _snapshot(build_documents(canonical_conn, out).out_dir)
    assert first == second


# ─────────────────────────────────────────────
# 승부차기 경기 문서
# - 07 test.md B6
# ─────────────────────────────────────────────
def test_b6_shootout_match(docs):
    """스코어·승부차기 스코어·승자·키커·실패 표기."""
    text = (docs / FINAL_2022).read_text(encoding="utf-8")
    assert "Argentina 3-3 France" in text
    assert "- 승부차기: Argentina 4-2 France" in text
    assert "- 승자: Argentina" in text
    for name in ("Kylian Mbappé", "Lionel Messi", "Kingsley Coman", "Paulo Dybala"):
        assert name in text
    coman = [line for line in text.splitlines() if "Kingsley Coman" in line]
    assert coman and all("실패" in line for line in coman)


# ─────────────────────────────────────────────
# 자책골 표기
# - 07 test.md B7 — 경기 문서 표기, 선수 문서 득점 0·자책골 1 별도
# ─────────────────────────────────────────────
def test_b7_own_goal(docs):
    """자책골은 경기 문서에 표기되고 선수 득점 수에 들어가지 않는다."""
    match_text = (docs / "matches/m-2018-64_france_vs_croatia.md").read_text(encoding="utf-8")
    assert any("자책골" in line and "Mario Mandžukić" in line for line in match_text.splitlines())
    player_text = (docs / "players/mario_mandzukic_p-c1.md").read_text(encoding="utf-8")
    assert "Mario Mandžukić" in player_text
    assert "- 경기 중 득점(자책골·승부차기 제외): 0골" in player_text
    assert "- 자책골: 1골" in player_text
    team_text = (docs / "teams/2018_france_t-30.md").read_text(encoding="utf-8")
    assert "자책골(Mario Mandžukić)" in team_text


# ─────────────────────────────────────────────
# 등록만 된 선수
# - 07 test.md B8
# ─────────────────────────────────────────────
def test_b8_registered_only(docs):
    """출전 기록 없는 등록 선수 문구."""
    assert "출전 기록 없음(선수단 등록)" in (docs / "players/juan_perez_p-a3.md").read_text(encoding="utf-8")


# ─────────────────────────────────────────────
# 동명이인
# - 07 test.md B9
# ─────────────────────────────────────────────
def test_b9_homonyms(docs):
    """같은 이름 두 선수가 별도 파일."""
    assert (docs / "players/juan_perez_p-a3.md").is_file()
    assert (docs / "players/juan_perez_p-j3.md").is_file()


# ─────────────────────────────────────────────
# 팀 성적 라벨
# - 07 test.md B10 (06 RESULT_LABELS_KO 단일 출처)
# ─────────────────────────────────────────────
def test_b10_result_labels(docs):
    """Japan 16강·Croatia 3위·2018 France 우승."""
    assert "- 최종 성적: 16강" in (docs / "teams/2022_japan_t-44.md").read_text(encoding="utf-8")
    assert "- 최종 성적: 3위" in (docs / "teams/2022_croatia_t-17.md").read_text(encoding="utf-8")
    assert "- 최종 성적: 우승" in (docs / "teams/2018_france_t-30.md").read_text(encoding="utf-8")


# ─────────────────────────────────────────────
# source_record_ids
# - 07 test.md B11 — 정렬·중복 없음
# ─────────────────────────────────────────────
def test_b11_source_record_ids(docs):
    """결승 문서 근거 레코드 ID."""
    ids = _meta(docs / FINAL_2022)["source_record_ids"]
    assert {"matches:M-2022-64", "goals:G-4", "shootout_kicks:PK-3"} <= set(ids)
    assert ids == sorted(set(ids))


# ─────────────────────────────────────────────
# 교체·직전 세대 보관
# - 07 test.md B12
# ─────────────────────────────────────────────
def test_b12_replace_and_prev(canonical_conn):
    """2차 빌드 후 documents.prev 에 1차, documents 에 2차, tmp 없음."""
    out = get_paths().documents
    build_documents(canonical_conn, out)
    (out / "marker.txt").write_text("first", encoding="utf-8")
    build_documents(canonical_conn, out)
    prev = out.parent / "documents.prev"
    assert (prev / "marker.txt").read_text(encoding="utf-8") == "first"
    assert not (out / "marker.txt").exists() and (out / "index.json").is_file()
    assert _tmp_dirs() == []


# ─────────────────────────────────────────────
# 실패 시 기존 문서 보존
# - 07 test.md B13
# ─────────────────────────────────────────────
def test_b13_failure_keeps_previous(canonical_conn, monkeypatch):
    """render_match 예외 → 전파, documents 1차와 동일, tmp 없음."""
    out = get_paths().documents
    build_documents(canonical_conn, out)
    before = _snapshot(out) | {"run_meta.json": (out / "run_meta.json").read_bytes()}

    # ─────────────────────────────────────────────
    # 렌더 실패 주입
    # ─────────────────────────────────────────────
    def boom(data):
        """항상 실패하는 render_match 대체."""
        raise RuntimeError("boom")

    monkeypatch.setattr(render, "render_match", boom)
    with pytest.raises(RuntimeError, match="boom"):
        build_documents(canonical_conn, out)
    assert _snapshot(out) | {"run_meta.json": (out / "run_meta.json").read_bytes()} == before
    assert _tmp_dirs() == []


# ─────────────────────────────────────────────
# tmp 잔해 존재
# - 07 test.md B14 — 자동 삭제하지 않고 경로 포함 오류
# ─────────────────────────────────────────────
def test_b14_stale_tmp(canonical_conn):
    """.documents.tmp-<pid> 가 있으면 오류, 기존 문서 불변."""
    out = get_paths().documents
    build_documents(canonical_conn, out)
    before = _snapshot(out)
    stale = out.parent / f".documents.tmp-{os.getpid()}"
    stale.mkdir()
    with pytest.raises(DocsBuildError, match=str(stale)):
        build_documents(canonical_conn, out)
    assert _snapshot(out) == before
    assert stale.is_dir()


# ─────────────────────────────────────────────
# SQL 미사용
# - 07 test.md B15 — 조회는 06 queries 만
# ─────────────────────────────────────────────
def test_b15_no_sql(repo_root):
    """wiki 패키지 소스에 SELECT·sqlite3.connect 가 없다."""
    for path in (repo_root / "src/footmemo/wiki").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "SELECT" not in text and "sqlite3.connect" not in text, path.name


# ─────────────────────────────────────────────
# CLI — Canonical 없음
# - 07 test.md B16
# ─────────────────────────────────────────────
def test_b16_cli_missing_canonical(capsys):
    """build-docs 는 1 과 build-canonical 안내."""
    assert main(["build-docs"]) == 1
    assert "build-canonical" in capsys.readouterr().err
