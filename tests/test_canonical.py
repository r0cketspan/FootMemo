# -*- coding: utf-8 -*-
"""06-canonical-etl 단위테스트: 소형 fixture CSV 로 Canonical 빌드·검증·조회·이름 목록 검증(네트워크 0).

원칙: 실데이터(data/raw/worldcup)를 읽지 않는다 — 입력은 tests/fixtures/raw_mini(헤더는 원본 커밋 35a8667
그대로, 값은 가공), 출력은 conftest 격리 루트. 케이스 ID 는 docs/harness/tasks/06-canonical-etl/test.md 기준.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from footmemo.canonical import queries as q
from footmemo.canonical.db import connect_ro
from footmemo.cli import build_parser, main
from footmemo.common.io import file_sha256
from footmemo.common.paths import get_paths
from footmemo.ingestion import fetch
from footmemo.preprocessing import build
from footmemo.preprocessing.build import BuildValidationError, build_canonical
from footmemo.preprocessing.export_names import ENTITY_TYPES
from footmemo.preprocessing.schema_map import REQUIRED_COLUMNS, SchemaMismatchError, check_schema

FIXTURE = Path(__file__).parent / "fixtures" / "raw_mini"
SOURCE_META = {"commit": "35a8667f518b07469182ae16d35574dd0e7a00fb",
               "repo_url": "https://github.com/jfjelstul/worldcup.git"}
TABLES = ("tournaments", "teams", "players", "managers", "awards", "tournament_teams", "tournament_standings",
          "manager_appointments", "squads", "matches", "player_appearances", "goals", "shootout_kicks",
          "award_winners")


# ─────────────────────────────────────────────
# fixture 빌드 헬퍼
# - 기본 years=(2018, 2022) (fixture 에 2002~2014 없음, test.md 1장)
# ─────────────────────────────────────────────
def _build(csv_dir: Path = FIXTURE, years=(2018, 2022)):
    """fixture CSV 로 격리 루트에 Canonical 을 빌드한다."""
    return build_canonical(csv_dir=csv_dir, out_path=get_paths().canonical_db, source_meta=SOURCE_META,
                           years=years)


# ─────────────────────────────────────────────
# processed 디렉터리의 tmp 잔여 목록
# ─────────────────────────────────────────────
def _tmp_files() -> list[str]:
    """processed 안 .tmp 파일 이름 목록."""
    return sorted(p.name for p in get_paths().processed.glob("*.tmp"))


# ─────────────────────────────────────────────
# fixture 복사본 (손상 시나리오용)
# ─────────────────────────────────────────────
def _copy_fixture(tmp_path: Path) -> Path:
    """fixture 를 tmp 로 복사해 경로를 반환한다."""
    dst = tmp_path / "raw_copy"
    shutil.copytree(FIXTURE, dst)
    return dst


# ─────────────────────────────────────────────
# goals.csv 헤더에서 own_goal 컬럼 제거
# ─────────────────────────────────────────────
def _drop_own_goal(csv_dir: Path) -> None:
    """goals.csv 의 own_goal 컬럼명을 바꿔 누락 상태로 만든다."""
    path = csv_dir / "goals.csv"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    lines[0] = lines[0].replace(",own_goal,", ",own_goal_renamed,")
    path.write_text("".join(lines), encoding="utf-8")


# ─────────────────────────────────────────────
# 빌드된 DB 읽기 전용 연결 fixture
# ─────────────────────────────────────────────
@pytest.fixture
def conn():
    """fixture 빌드 후 connect_ro 연결을 반환한다."""
    _build()
    with closing(connect_ro()) as c:
        yield c


# ─────────────────────────────────────────────
# 정상 fixture 스키마
# - 06 test.md S1
# ─────────────────────────────────────────────
def test_s1_schema_ok():
    """fixture 는 필수 컬럼을 모두 갖는다."""
    assert check_schema(FIXTURE) == {}


# ─────────────────────────────────────────────
# 컬럼 누락
# - 06 test.md S2
# ─────────────────────────────────────────────
def test_s2_missing_column(tmp_path):
    """goals.csv own_goal 누락을 보고한다."""
    csv_dir = _copy_fixture(tmp_path)
    _drop_own_goal(csv_dir)
    assert check_schema(csv_dir) == {"goals.csv": ["own_goal"]}


# ─────────────────────────────────────────────
# 파일 누락
# - 06 test.md S3
# ─────────────────────────────────────────────
def test_s3_missing_file(tmp_path):
    """squads.csv 누락을 보고한다."""
    csv_dir = _copy_fixture(tmp_path)
    (csv_dir / "squads.csv").unlink()
    assert check_schema(csv_dir) == {"squads.csv": ["<file missing>"]}


# ─────────────────────────────────────────────
# 불일치 시 종료·이전 파일 유지
# - 06 test.md S4
# ─────────────────────────────────────────────
def test_s4_mismatch_keeps_previous(tmp_path):
    """스키마 불일치면 기존 canonical·entity_names 가 그대로다."""
    _build()
    paths = get_paths()
    before = (file_sha256(paths.canonical_db), file_sha256(paths.entity_names))
    csv_dir = _copy_fixture(tmp_path)
    _drop_own_goal(csv_dir)
    with pytest.raises(SchemaMismatchError) as exc:
        _build(csv_dir)
    assert "goals.csv: own_goal" in str(exc.value)
    assert (file_sha256(paths.canonical_db), file_sha256(paths.entity_names)) == before
    assert _tmp_files() == []


# ─────────────────────────────────────────────
# 상수 정합
# - 06 test.md S5
# ─────────────────────────────────────────────
def test_s5_required_files_match_fetch():
    """REQUIRED_COLUMNS 키 = fetch.REQUIRED_CSV_FILES."""
    assert set(REQUIRED_COLUMNS) == set(fetch.REQUIRED_CSV_FILES)


# ─────────────────────────────────────────────
# 대상 대회 필터
# - 06 test.md B1
# ─────────────────────────────────────────────
def test_b1_filter(conn):
    """1998·여자 2019 대회와 그 팀·경기가 빠진다."""
    ids = lambda sql: {row[0] for row in conn.execute(sql)}  # noqa: E731
    assert ids("SELECT tournament_id FROM tournaments") == {"WC-2018", "WC-2022"}
    assert ids("SELECT team_id FROM teams") == {"T-03", "T-30", "T-17", "T-44"}
    assert ids("SELECT match_id FROM matches") == {"M-2018-64", "M-2022-64", "M-2022-50"}


# ─────────────────────────────────────────────
# 선수·감독·상 필터
# - 06 test.md B2
# ─────────────────────────────────────────────
def test_b2_entity_filter(conn):
    """대상 대회에 나온 선수·감독·상만 남는다."""
    count = lambda table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: E731
    assert (count("players"), count("managers"), count("awards")) == (13, 4, 2)
    assert q.get_player(conn, "P-B9") is None


# ─────────────────────────────────────────────
# full_name 파생
# - 06 test.md B3
# ─────────────────────────────────────────────
def test_b3_full_name(conn):
    """given_name 없으면 family_name 단독."""
    hulk = q.get_player(conn, "P-J4")
    assert hulk["full_name"] == "Hulk" and hulk["given_name"] is None
    assert q.get_player(conn, "P-A1")["full_name"] == "Lionel Messi"


# ─────────────────────────────────────────────
# 득점 유형 구분
# - 06 test.md B4
# ─────────────────────────────────────────────
def test_b4_goal_types(conn):
    """경기 중 득점·자책골·PK·승부차기가 분리된다."""
    one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    assert one("SELECT COUNT(*) FROM goals") == 8
    own = [dict(r) for r in conn.execute("SELECT goal_id, team_id, player_team_id FROM goals WHERE own_goal = 1")]
    assert own == [{"goal_id": "G-1", "team_id": "T-30", "player_team_id": "T-17"}]
    assert one("SELECT COUNT(*) FROM goals WHERE penalty = 1") == 3
    assert one("SELECT COUNT(*) FROM shootout_kicks") == 6
    assert one("SELECT SUM(converted) FROM shootout_kicks") == 4
    assert one("SELECT COUNT(*) FROM goals WHERE goal_id LIKE 'PK-%'") == 0


# ─────────────────────────────────────────────
# 등록 vs 출전
# - 06 test.md B5
# ─────────────────────────────────────────────
def test_b5_squad_vs_appearance(conn):
    """등록만 한 선수는 출전 0, 교체 출전은 sub 1."""
    assert "P-A3" in {r["player_id"] for r in q.squad(conn, "WC-2022", "T-03")}
    assert q.player_appearance_summary(conn, "P-A3") == {"matches": 0, "starts": 0, "sub_appearances": 0}
    assert q.player_appearance_summary(conn, "P-F3") == {"matches": 1, "starts": 0, "sub_appearances": 1}


# ─────────────────────────────────────────────
# winner_team_id 파생
# - 06 test.md B6
# ─────────────────────────────────────────────
def test_b6_winner(conn):
    """승부차기 승자도 winner_team_id 로 기록된다."""
    winners = {m: q.get_match(conn, m)["winner_team_id"] for m in ("M-2022-64", "M-2022-50", "M-2018-64")}
    assert winners == {"M-2022-64": "T-03", "M-2022-50": "T-17", "M-2018-64": "T-30"}


# ─────────────────────────────────────────────
# dataset_meta
# - 06 test.md B7
# ─────────────────────────────────────────────
def test_b7_dataset_meta(conn):
    """버전·커밋·연도·빌드 시각을 기록한다."""
    meta = q.dataset_meta(conn)
    assert meta["dataset_version"] == "fjelstul-35a8667-etl1-y2018_2022"
    assert meta["source_commit"] == SOURCE_META["commit"]
    assert meta["years"] == "2018,2022"
    assert meta["built_at"].endswith("Z")


# ─────────────────────────────────────────────
# 테이블 전체 덤프 (built_at 제외)
# ─────────────────────────────────────────────
def _dump() -> dict:
    """모든 테이블을 정렬 덤프한다. built_at 은 빌드 시각이라 제외."""
    with closing(connect_ro()) as c:
        data = {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3")] for t in TABLES}
        data["dataset_meta"] = [tuple(r) for r in c.execute(
            "SELECT * FROM dataset_meta WHERE key != 'built_at' ORDER BY key")]
    return data


# ─────────────────────────────────────────────
# 결정성
# - 06 test.md B8
# ─────────────────────────────────────────────
def test_b8_deterministic():
    """같은 입력 두 번 빌드 → 같은 이름 목록 바이트·같은 테이블."""
    _build()
    first = (get_paths().entity_names.read_bytes(), _dump())
    _build()
    assert (get_paths().entity_names.read_bytes(), _dump()) == first


# ─────────────────────────────────────────────
# 연도 부분 빌드
# - 06 test.md B9
# ─────────────────────────────────────────────
def test_b9_years_2022():
    """years=(2022,) → 대회 1개, 접미사 -y2022."""
    report = _build(years=(2022,))
    assert report.dataset_version.endswith("-y2022")
    with closing(connect_ro()) as c:
        assert [t["tournament_id"] for t in q.list_tournaments(c)] == ["WC-2022"]


# ─────────────────────────────────────────────
# 산출물
# - 06 test.md B10
# ─────────────────────────────────────────────
def test_b10_outputs():
    """리포트·실행 메타가 생성된다."""
    _build()
    processed = get_paths().processed
    report = json.loads((processed / "canonical_report.json").read_text(encoding="utf-8"))
    assert report["years"] == [2018, 2022]
    assert json.loads((processed / "run_meta.json").read_text(encoding="utf-8"))["command"] == "build-canonical"


# ─────────────────────────────────────────────
# 검증 실패 시 보존
# - 06 test.md B11
# ─────────────────────────────────────────────
def test_b11_validation_failure_keeps_previous(monkeypatch):
    """검증 실패면 기존 canonical 불변, tmp 없음."""
    _build()
    before = file_sha256(get_paths().canonical_db)

    # ─────────────────────────────────────────────
    # 항상 실패하는 검증 대역
    # ─────────────────────────────────────────────
    def fail(db_path, years):
        """BuildValidationError 를 던진다."""
        raise BuildValidationError("forced")

    monkeypatch.setattr(build, "validate_database", fail)
    with pytest.raises(BuildValidationError):
        _build()
    assert file_sha256(get_paths().canonical_db) == before
    assert _tmp_files() == []


# ─────────────────────────────────────────────
# 기본 years 검증
# - 06 test.md B12
# ─────────────────────────────────────────────
def test_b12_default_years_fail():
    """fixture 에 2002 경기가 없어 검증 실패, canonical 미생성."""
    with pytest.raises(BuildValidationError, match="2002 경기 0건"):
        build_canonical(csv_dir=FIXTURE, out_path=get_paths().canonical_db, source_meta=SOURCE_META)
    assert not get_paths().canonical_db.exists()
    assert _tmp_files() == []


# ─────────────────────────────────────────────
# 쓰기 실패
# - 06 test.md R1
# ─────────────────────────────────────────────
def test_r1_readonly(conn):
    """connect_ro 로 INSERT 하면 OperationalError."""
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("INSERT INTO awards VALUES('A-x','x','x')")


# ─────────────────────────────────────────────
# 없는 파일
# - 06 test.md R2
# ─────────────────────────────────────────────
def test_r2_missing_db(tmp_path):
    """없는 DB 는 빌드 안내와 함께 FileNotFoundError."""
    with pytest.raises(FileNotFoundError, match="build-canonical"):
        connect_ro(tmp_path / "none.sqlite")
    assert not (tmp_path / "none.sqlite").exists()


# ─────────────────────────────────────────────
# Row → dict
# - 06 test.md R3
# ─────────────────────────────────────────────
def test_r3_row_dict(conn):
    """조회 결과는 dict."""
    assert q.get_tournament(conn, "WC-2022")["winner"] == "Argentina"


# ─────────────────────────────────────────────
# 우승 라벨
# - 06 test.md Q1
# ─────────────────────────────────────────────
def test_q1_champion(conn):
    """standings 1위 → champion/우승."""
    assert q.team_result(conn, "WC-2022", "T-03") == {"code": "champion", "label_ko": "우승"}


# ─────────────────────────────────────────────
# 준우승·3위·16강 라벨
# - 06 test.md Q2
# ─────────────────────────────────────────────
def test_q2_other_results(conn):
    """standings 2·3위와 performance 매핑."""
    got = [q.team_result(conn, "WC-2022", t) for t in ("T-30", "T-17", "T-44")]
    assert got == [{"code": "runner_up", "label_ko": "준우승"}, {"code": "third_place", "label_ko": "3위"},
                   {"code": "round_of_16", "label_ko": "16강"}]


# ─────────────────────────────────────────────
# 대회에 없는 팀
# - 06 test.md Q3
# ─────────────────────────────────────────────
def test_q3_team_absent(conn):
    """대회에 없는 팀은 None."""
    assert q.team_result(conn, "WC-2018", "T-44") is None


# ─────────────────────────────────────────────
# 2022 득점 순위
# - 06 test.md Q4
# ─────────────────────────────────────────────
def test_q4_top_scorers_2022(conn):
    """goals desc, player_name 순."""
    got = [(r["player_id"], r["goals"]) for r in q.top_scorers(conn, "WC-2022")]
    assert got == [("P-F2", 2), ("P-J1", 1), ("P-C2", 1), ("P-A1", 1)]


# ─────────────────────────────────────────────
# 2018 득점 순위 (자책골 제외)
# - 06 test.md Q5
# ─────────────────────────────────────────────
def test_q5_top_scorers_2018(conn):
    """자책골 선수 P-C1 은 순위에 없다."""
    got = {(r["player_id"], r["goals"]) for r in q.top_scorers(conn, "WC-2018")}
    assert got == {("P-F1", 1), ("P-C2", 1)}


# ─────────────────────────────────────────────
# 경기 득점 시간순
# - 06 test.md Q6
# ─────────────────────────────────────────────
def test_q6_match_goals_order(conn):
    """minute 정렬."""
    assert [g["goal_id"] for g in q.match_goals(conn, "M-2018-64")] == ["G-1", "G-3", "G-2"]


# ─────────────────────────────────────────────
# 승부차기 kick_id 순
# - 06 test.md Q7
# ─────────────────────────────────────────────
def test_q7_shootout(conn):
    """4킥 kick_id 순."""
    assert [k["kick_id"] for k in q.match_shootout(conn, "M-2022-64")] == ["PK-1", "PK-2", "PK-3", "PK-4"]


# ─────────────────────────────────────────────
# 동명이인 검색
# - 06 test.md Q8
# ─────────────────────────────────────────────
def test_q8_find_players(conn):
    """대소문자 무시, 동명이인 둘 다."""
    assert [p["player_id"] for p in q.find_players_by_name(conn, "juan pérez")] == ["P-A3", "P-J3"]
    assert len(q.find_players_by_name(conn, "JUAN PÉREZ")) == 2


# ─────────────────────────────────────────────
# 대회 수상자
# - 06 test.md Q9
# ─────────────────────────────────────────────
def test_q9_award_winners(conn):
    """award_id 순 2행."""
    got = [(r["award_name"], r["player_id"]) for r in q.award_winners(conn, tournament_id="WC-2022")]
    assert got == [("Golden Ball", "P-A1"), ("Golden Boot", "P-F2")]


# ─────────────────────────────────────────────
# 팀 감독
# - 06 test.md Q10
# ─────────────────────────────────────────────
def test_q10_team_managers(conn):
    """manager_id·이름·국가."""
    assert q.team_managers(conn, "WC-2022", "T-30") == [
        {"manager_id": "M-02", "manager_name": "Didier Deschamps", "country_name": "France"}]


# ─────────────────────────────────────────────
# 감독 이력
# - 06 test.md Q11
# ─────────────────────────────────────────────
def test_q11_manager_tournaments(conn):
    """2018, 2022."""
    assert [r["year"] for r in q.manager_tournaments(conn, "M-02")] == [2018, 2022]


# ─────────────────────────────────────────────
# 대회별 집계
# - 06 test.md Q12
# ─────────────────────────────────────────────
def test_q12_tournament_counts(conn):
    """fixture 기대 집계."""
    keys = ("matches", "goals_in_play", "own_goals", "penalty_goals", "shootout_kicks", "shootout_converted",
            "squad_players", "appearances")
    got = {r["year"]: tuple(r[k] for k in keys) for r in q.tournament_counts(conn)}
    assert got == {2018: (1, 3, 1, 1, 0, 0, 4, 4), 2022: (2, 5, 0, 2, 6, 4, 11, 8)}


# ─────────────────────────────────────────────
# 결승전
# - 06 test.md Q13
# ─────────────────────────────────────────────
def test_q13_final_match(conn):
    """stage final 경기."""
    assert q.final_match(conn, "WC-2022")["match_id"] == "M-2022-64"


# ─────────────────────────────────────────────
# 선수 대회 이력
# - 06 test.md Q14
# ─────────────────────────────────────────────
def test_q14_player_tournaments(conn):
    """2018·2022 T-30 #10."""
    got = [(r["year"], r["team_id"], r["shirt_number"]) for r in q.player_tournaments(conn, "P-F2")]
    assert got == [(2018, "T-30", 10), (2022, "T-30", 10)]


# ─────────────────────────────────────────────
# 문서 ID
# - 06 test.md Q15
# ─────────────────────────────────────────────
def test_q15_document_id():
    """team 2키, player 1키."""
    assert q.document_id("team", "WC-2022", "T-03") == "team:WC-2022:T-03"
    assert q.document_id("player", "P-A1") == "player:P-A1"


# ─────────────────────────────────────────────
# 잘못된 문서 ID
# - 06 test.md Q16
# ─────────────────────────────────────────────
def test_q16_document_id_invalid():
    """키 개수 불일치·알 수 없는 kind → ValueError."""
    with pytest.raises(ValueError):
        q.document_id("team", "WC-2022")
    with pytest.raises(ValueError):
        q.document_id("x", "1")


# ─────────────────────────────────────────────
# 알 수 없는 performance
# - 06 test.md Q17
# ─────────────────────────────────────────────
def test_q17_unknown_performance(tmp_path):
    """standings 없는 팀의 performance 가 낯설면 ValueError."""
    _build()
    db = tmp_path / "edited.sqlite"
    shutil.copy(get_paths().canonical_db, db)
    with closing(sqlite3.connect(db)) as w:
        w.execute("UPDATE tournament_teams SET performance = 'semi-finals' WHERE team_id = 'T-44'")
        w.commit()
    with closing(connect_ro(db)) as c, pytest.raises(ValueError, match="semi-finals"):
        q.team_result(c, "WC-2022", "T-44")


# ─────────────────────────────────────────────
# 이름 목록 형식
# - 06 test.md N1
# ─────────────────────────────────────────────
def test_n1_format():
    """최상위 3키, 엔티티는 id·type·name 만."""
    _build()
    doc = json.loads(get_paths().entity_names.read_text(encoding="utf-8"))
    assert set(doc) == {"schema_version", "dataset_version", "entities"}
    assert all(set(e) == {"id", "type", "name"} for e in doc["entities"])


# ─────────────────────────────────────────────
# 이름 목록 건수
# - 06 test.md N2
# ─────────────────────────────────────────────
def test_n2_counts():
    """유형별 건수."""
    report = _build()
    assert report.entity_counts == {"tournament": 2, "team": 4, "player": 13, "manager": 4, "award": 2}


# ─────────────────────────────────────────────
# 동명이인
# - 06 test.md N3
# ─────────────────────────────────────────────
def test_n3_duplicates():
    """Juan Pérez 2개 id 모두 포함, 중복 이름 1."""
    report = _build()
    doc = json.loads(get_paths().entity_names.read_text(encoding="utf-8"))
    assert {e["id"] for e in doc["entities"] if e["name"] == "Juan Pérez"} == {"P-A3", "P-J3"}
    assert report.duplicate_names["player"] == 1


# ─────────────────────────────────────────────
# 정렬
# - 06 test.md N4
# ─────────────────────────────────────────────
def test_n4_order():
    """(ENTITY_TYPES 순서, name, id)."""
    _build()
    entities = json.loads(get_paths().entity_names.read_text(encoding="utf-8"))["entities"]
    keys = [(ENTITY_TYPES.index(e["type"]), e["name"], e["id"]) for e in entities]
    assert keys == sorted(keys)


# ─────────────────────────────────────────────
# 대상 밖 엔티티 없음
# - 06 test.md N5
# ─────────────────────────────────────────────
def test_n5_filtered():
    """1998·미수상 엔티티 이름이 없다."""
    _build()
    names = {e["name"] for e in json.loads(get_paths().entity_names.read_text(encoding="utf-8"))["entities"]}
    assert not names & {"Ronaldo Nazário", "Brazil", "Best Young Player"}


# ─────────────────────────────────────────────
# SOURCE.json 없음
# - 06 test.md C1
# ─────────────────────────────────────────────
def test_c1_no_source_json(capsys):
    """fetch-data 안내 후 1."""
    assert main(["build-canonical"]) == 1
    assert "fetch-data" in capsys.readouterr().err


# ─────────────────────────────────────────────
# --years 인자
# - 06 test.md C2
# ─────────────────────────────────────────────
def test_c2_years_arg():
    """정렬된 튜플, 범위 밖은 exit 2."""
    parser = build_parser()
    assert parser.parse_args(["build-canonical", "--years", "2022,2018"]).years == (2018, 2022)
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["build-canonical", "--years", "1998"])
    assert exc.value.code == 2
