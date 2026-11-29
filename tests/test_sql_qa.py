# -*- coding: utf-8 -*-
"""09-sql-qa 단위테스트: 사실 해석·이름 탐지·verify_qa 규칙·SQL QA 생성·테스트 차단·기록 검증(네트워크·GPU 0).

원칙: 실데이터(data/)를 읽지 않는다 — 입력은 tests/fixtures/raw_mini 를 years=(2018, 2022)로 빌드한 모듈 단위
Canonical·entity_names, 출력은 conftest 격리 루트. 기대값은 08 RESOLVERS 결과로 계산해 fixture 하드코딩을 줄인다.
케이스 번호는 docs/harness/tasks/09-sql-qa/test.md ① 표 기준.
"""
from __future__ import annotations

import json
import shutil
from contextlib import closing
from pathlib import Path

import pytest

from footmemo.canonical import queries as q
from footmemo.canonical.db import connect_ro
from footmemo.common.io import read_jsonl
from footmemo.common.paths import get_paths
from footmemo.preprocessing.build import build_canonical
from footmemo.synthesis import sql_qa as sq
from footmemo.synthesis import test_set as ts
from footmemo.synthesis import verify as vf

FIXTURE = Path(__file__).parent / "fixtures" / "raw_mini"
SOURCE_META = {"commit": "35a8667f518b07469182ae16d35574dd0e7a00fb",
               "repo_url": "https://github.com/jfjelstul/worldcup.git"}
QA_WEIGHTS = {"single": 0.35, "consolidation": 0.25, "inverse": 0.15, "multi_hop": 0.20, "out_of_scope": 0.05}
RECORD_KEYS = {"id", "question", "answer", "qa_type", "source_ids", "verified", "group_id", "relation_key",
               "subject", "hops", "answers"}
EMPTY_GROUPS = ts.TestGroups(scale="smoke", dataset_version="v", group_ids=frozenset(),
                             blocked_hop_sets=frozenset())


# ─────────────────────────────────────────────
# 모듈 scope fixture Canonical 빌드 루트
# - 빌드가 entity_names 를 get_paths 로 쓰므로 FOOTMEMO_ROOT 를 모듈 tmp 로 임시 지정(08 테스트와 같은 방식)
# ─────────────────────────────────────────────
@pytest.fixture(scope="module")
def built_root(tmp_path_factory) -> Path:
    """fixture CSV 로 Canonical·entity_names 를 한 번 빌드하고 그 루트를 반환한다."""
    root = tmp_path_factory.mktemp("canonical_root")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("FOOTMEMO_ROOT", str(root))
        build_canonical(csv_dir=FIXTURE, out_path=get_paths().canonical_db, source_meta=SOURCE_META,
                        years=(2018, 2022))
    return root


# ─────────────────────────────────────────────
# fixture Canonical 읽기 전용 연결 (모듈 scope)
# ─────────────────────────────────────────────
@pytest.fixture(scope="module")
def conn(built_root):
    """빌드된 Canonical 연결."""
    with closing(connect_ro(built_root / "data" / "processed" / "canonical.sqlite")) as c:
        yield c


# ─────────────────────────────────────────────
# fixture entity_names 이름 색인 (모듈 scope)
# ─────────────────────────────────────────────
@pytest.fixture(scope="module")
def names(built_root) -> vf.NameIndex:
    """빌드된 entity_names.json 의 NameIndex."""
    return vf.load_name_index(built_root / "data" / "processed" / "entity_names.json")


# ─────────────────────────────────────────────
# 08 테스트 셋 (smoke, test 60)
# ─────────────────────────────────────────────
@pytest.fixture(scope="module")
def test_items(conn) -> list[dict]:
    """08 build_test_set 결과 항목 목록."""
    items, _report = ts.build_test_set(conn, scale="smoke", cfg=_cfg())
    return items


# ─────────────────────────────────────────────
# 격리 루트에 08 테스트 그룹 기록 후 로드
# ─────────────────────────────────────────────
@pytest.fixture
def groups(conn) -> ts.TestGroups:
    """write_test_set → load_test_groups('smoke') 로 얻은 TestGroups."""
    items, report = ts.build_test_set(conn, scale="smoke", cfg=_cfg())
    ts.write_test_set(items, report, scale="smoke", cfg=_cfg())
    return ts.load_test_groups("smoke")


# ─────────────────────────────────────────────
# 저장소 configs/ → 격리 루트 복사
# ─────────────────────────────────────────────
@pytest.fixture
def configs_copy(repo_root) -> Path:
    """실제 configs 디렉터리를 격리 루트로 복사하고 경로를 반환한다."""
    dst = get_paths().configs
    shutil.copytree(repo_root / "configs", dst)
    return dst


# ─────────────────────────────────────────────
# 테스트용 QA 설정 dict (08 테스트와 같은 값)
# ─────────────────────────────────────────────
def _cfg() -> dict:
    """08 build_test_set·write_test_set 주입용 설정."""
    return {"scale": "smoke", "seed": 42,
            "sizes": {"smoke": {"train": 300, "val": 50, "test": 60},
                      "full": {"train": 5000, "val": 500, "test": 500}},
            "qa_type_weights": dict(QA_WEIGHTS),
            "test_set": {"type_weights": {"single": 0.35, "obscure": 0.25, "multi_hop": 0.30,
                                          "out_of_scope": 0.10},
                         "obscure_max_appearances": 1}}


# ─────────────────────────────────────────────
# 템플릿 후보 하나를 레코드로 생성
# - subject 미지정 시 셔플 순서 첫 후보
# ─────────────────────────────────────────────
def _qa(conn, template_id: str, subject: dict | None = None) -> dict:
    """해당 템플릿(·subject) 후보의 QA 레코드를 만든다."""
    template = next(t for t in sq.TEMPLATES if t.template_id == template_id)
    for entry in sq._template_pool(conn, template, 42):
        if subject is None or entry["cand"]["subject"] == subject:
            record = sq._render(conn, entry, "v")
            if record is not None:
                return record
    raise AssertionError(f"후보 없음: {template_id} {subject}")


# ─────────────────────────────────────────────
# fixture 첫 대회 연도
# ─────────────────────────────────────────────
def _first_year(conn) -> int:
    """Canonical 첫 대회 연도."""
    return q.list_tournaments(conn)[0]["year"]


# ─────────────────────────────────────────────
# 1 resolve_answers — 08 key 는 RESOLVERS 와 동일
# ─────────────────────────────────────────────
def test_01_resolve_answers_08_key(conn):
    """tournament.winner 결과가 08 RESOLVERS 와 같다."""
    s = {"year": _first_year(conn)}
    assert vf.resolve_answers(conn, "tournament.winner", s) == ts.RESOLVERS["tournament.winner"](conn, s)


# ─────────────────────────────────────────────
# 2 resolve_answers — 09 key tournament.finalists
# ─────────────────────────────────────────────
def test_02_resolve_answers_finalists(conn):
    """finalists = sorted(winner ∪ runner_up)."""
    s = {"year": _first_year(conn)}
    expected = sorted(ts.RESOLVERS["tournament.winner"](conn, s) + ts.RESOLVERS["tournament.runner_up"](conn, s))
    assert vf.resolve_answers(conn, "tournament.finalists", s) == expected


# ─────────────────────────────────────────────
# 3 resolve_answers — 없는 key / 빈 결과
# ─────────────────────────────────────────────
def test_03_resolve_answers_unknown(conn):
    """없는 relation_key → KeyError, 정답 없는 subject → RelationNotFound."""
    with pytest.raises(KeyError):
        vf.resolve_answers(conn, "foo.bar", {"year": 2018})
    with pytest.raises(vf.RelationNotFound):
        vf.resolve_answers(conn, "tournament.winner", {"year": 1930})


# ─────────────────────────────────────────────
# 4 resolve_relation — team.result
# ─────────────────────────────────────────────
def test_04_resolve_relation_team(conn):
    """group_id·source_ids·allowed_names 가 08 규약·06 문서 ID 와 맞다."""
    t = q.list_tournaments(conn)[0]
    team = q.tournament_teams(conn, t["tournament_id"])[0]
    s = {"year": t["year"], "team_id": team["team_id"]}
    rel = vf.resolve_relation(conn, "team.result", s)
    assert rel.group_id == ts.make_group_id("team.result", s)
    assert list(rel.source_ids) == [f"team:WC-{t['year']}:{team['team_id']}"]
    assert team["team_name"] in rel.allowed_names
    assert rel.allowed_years == (t["year"],)
    assert list(rel.answers) == ts.RESOLVERS["team.result"](conn, s)


# ─────────────────────────────────────────────
# 5 find_entity_mentions — 미등록 이름 무시
# ─────────────────────────────────────────────
def test_05_find_mentions_registered_only(built_root):
    """색인에서 뺀 Brazil 은 잡히지 않고 선수 이름만 원표기로 나온다."""
    data = json.loads((built_root / "data" / "processed" / "entity_names.json").read_text(encoding="utf-8"))
    index = vf.build_name_index([e for e in data["entities"] if e["name"] != "Brazil"])
    assert vf.find_entity_mentions("Brazil의 성적과 Lionel Messi의 골", index) == ["Lionel Messi"]


# ─────────────────────────────────────────────
# 6 find_entity_mentions — 악센트·대소문자 무시, 원표기 반환
# ─────────────────────────────────────────────
def test_06_find_mentions_accent(names):
    """'kylian mbappe' → 'Kylian Mbappé'."""
    assert vf.find_entity_mentions("kylian mbappe는 몇 골?", names) == ["Kylian Mbappé"]
    assert vf.norm_text("  Mbappé  ") == "mbappe"


# ─────────────────────────────────────────────
# 7 verify_qa — 정상 QA
# ─────────────────────────────────────────────
def test_07_verify_ok(conn, names):
    """Q_TOURNAMENT_WINNER 생성 QA 는 ok."""
    qa = _qa(conn, "Q_TOURNAMENT_WINNER")
    result = vf.verify_qa(conn, qa, names)
    assert result.ok, result.errors


# ─────────────────────────────────────────────
# 8 verify_qa — 오답 주입 (준우승국 이름으로 교체)
# ─────────────────────────────────────────────
def test_08_verify_wrong_answer(conn, names):
    """missing_atom:<winner> 와 foreign_name:<runner_up> 가 함께 나온다."""
    qa = _qa(conn, "Q_TOURNAMENT_WINNER")
    winner = ts.RESOLVERS["tournament.winner"](conn, qa["subject"])[0]
    runner_up = ts.RESOLVERS["tournament.runner_up"](conn, qa["subject"])[0]
    result = vf.verify_qa(conn, {**qa, "answer": f"{runner_up}입니다."}, names)
    assert not result.ok
    assert f"missing_atom:{winner}" in result.errors
    assert f"foreign_name:{runner_up}" in result.errors


# ─────────────────────────────────────────────
# 9 verify_qa — 질문 연도 오류
# ─────────────────────────────────────────────
def test_09_verify_foreign_year(conn, names):
    """질문 연도를 다른 대회 연도로 바꾸면 foreign_year."""
    qa = _qa(conn, "Q_TOURNAMENT_WINNER")
    year = qa["subject"]["year"]
    other = next(t["year"] for t in q.list_tournaments(conn) if t["year"] != year)
    result = vf.verify_qa(conn, {**qa, "question": qa["question"].replace(str(year), str(other))}, names)
    assert f"foreign_year:{other}" in result.errors


# ─────────────────────────────────────────────
# 10 verify_qa — 숫자 경계 ('1{n}골' 은 n 과 불일치)
# ─────────────────────────────────────────────
def test_10_verify_number_boundary(conn, names):
    """앞에 숫자가 붙으면 정답 숫자로 인정하지 않는다."""
    qa = _qa(conn, "Q_PLAYER_GOALS")
    n = ts.RESOLVERS["player.goals_in_tournament"](conn, qa["subject"])[0]
    assert vf.verify_qa(conn, qa, names).ok
    result = vf.verify_qa(conn, {**qa, "answer": f"1{n}골입니다."}, names)
    assert f"missing_atom:{n}" in result.errors


# ─────────────────────────────────────────────
# 11 verify_qa — 라벨 경계 ('우승' 이 '준우승' 에 걸리지 않음)
# ─────────────────────────────────────────────
def test_11_verify_label_boundary(conn, names):
    """정답 우승 팀에 '준우승입니다.' → missing_atom:우승."""
    t = q.list_tournaments(conn)[0]
    champion = q.tournament_standings(conn, t["tournament_id"])[0]
    s = {"year": t["year"], "team_id": champion["team_id"]}
    assert ts.RESOLVERS["team.result"](conn, s) == ["우승"]
    qa = _qa(conn, "Q_TEAM_RESULT", s)
    result = vf.verify_qa(conn, {**qa, "answer": "준우승입니다."}, names)
    assert "missing_atom:우승" in result.errors


# ─────────────────────────────────────────────
# 12 verify_qa — 예/아니오 첫 토큰
# ─────────────────────────────────────────────
def test_12_verify_yes_no(conn, names):
    """compare 정답과 반대 첫 토큰 → missing_atom:<정답>."""
    qa = _qa(conn, "Q_WINNER_VS_RUNNER_UP")
    expected = ts.RESOLVERS["compare.winner_runner_up"](conn, qa["subject"])[0]
    wrong = "아니오" if expected == "예" else "예"
    result = vf.verify_qa(conn, {**qa, "answer": f"{wrong}, " + qa["answer"].split(" ", 1)[1]}, names)
    assert f"missing_atom:{expected}" in result.errors


# ─────────────────────────────────────────────
# 13 verify_qa — 범위 밖인데 사실로 답함
# ─────────────────────────────────────────────
def test_13_verify_oos_not_refusal(conn, names):
    """1998 범위 밖 질문에 'Brazil입니다.' → not_refusal."""
    qa = {"question": "1998년 FIFA 월드컵 우승국은?", "answer": "Brazil입니다.",
          "relation_key": "out_of_scope.tournament.winner", "subject": {"year": 1998}, "hops": []}
    assert vf.verify_qa(conn, qa, names).errors == ["not_refusal"]
    assert vf.verify_qa(conn, {**qa, "answer": vf.REFUSAL_TEXT}, names).ok


# ─────────────────────────────────────────────
# 14 verify_qa — 범위 밖 relation 에 범위 안 연도
# ─────────────────────────────────────────────
def test_14_verify_oos_in_scope_year(conn, names):
    """fixture 대회 연도를 범위 밖으로 표시하면 in_scope_year."""
    year = _first_year(conn)
    qa = {"question": f"{year}년 FIFA 월드컵 우승국은?", "answer": vf.REFUSAL_TEXT,
          "relation_key": "out_of_scope.tournament.winner", "subject": {"year": year}, "hops": []}
    assert vf.verify_qa(conn, qa, names).errors == ["in_scope_year"]


# ─────────────────────────────────────────────
# 15 verify_qa — 결합형(다단계) hop 정답 검사
# ─────────────────────────────────────────────
def test_15_verify_multi_hop(conn, names):
    """생성 QA 는 ok, hop 정답 이름을 지우면 missing_atom."""
    qa = _qa(conn, "Q_WINNER_VS_RUNNER_UP")
    assert vf.verify_qa(conn, qa, names).ok
    hop_name = qa["hops"][0]["answer"]
    result = vf.verify_qa(conn, {**qa, "answer": qa["answer"].replace(hop_name, "")}, names)
    assert f"missing_atom:{hop_name}" in result.errors


# ─────────────────────────────────────────────
# 16 type_targets — 정수로 떨어지는 경우
# ─────────────────────────────────────────────
def test_16_type_targets_100():
    """100 × 08 기본 비중 = 35/25/15/20/5."""
    assert sq.type_targets(100, QA_WEIGHTS) == {"single": 35, "consolidation": 25, "inverse": 15,
                                                "multi_hop": 20, "out_of_scope": 5}


# ─────────────────────────────────────────────
# 17 type_targets — 잉여 배분
# ─────────────────────────────────────────────
def test_17_type_targets_7():
    """합 7, 반복 호출 결과 동일."""
    first = sq.type_targets(7, QA_WEIGHTS)
    assert sum(first.values()) == 7
    assert sq.type_targets(7, QA_WEIGHTS) == first


# ─────────────────────────────────────────────
# 18 build_sql_qa — 기본 생성
# ─────────────────────────────────────────────
def test_18_build_basic(conn, names):
    """accepted 전부 verified, 필수 필드 존재, rejected 0."""
    result = sq.build_sql_qa(conn, total=20, weights=QA_WEIGHTS, seed=42, groups=EMPTY_GROUPS, names=names)
    assert result.accepted and not result.rejected
    for row in result.accepted:
        assert row["verified"] is True
        assert RECORD_KEYS <= set(row)
        assert row["group_id"] == ts.make_group_id(row["relation_key"], row["subject"])


# ─────────────────────────────────────────────
# 19 build_sql_qa — 08 테스트 그룹 차단
# ─────────────────────────────────────────────
def test_19_build_test_blocked(conn, names, groups, test_items):
    """accepted 는 is_blocked 아님, 테스트와 같은 relation+subject 후보는 excluded test_blocked."""
    result = sq.build_sql_qa(conn, total=200, weights=QA_WEIGHTS, seed=42, groups=groups, names=names)
    for row in result.accepted:
        assert not ts.is_blocked(groups, row["group_id"], [h["group_id"] for h in row["hops"]])
    pool_keys = {(t.relation_key, json.dumps(e["cand"]["subject"], sort_keys=True))
                 for t in sq.TEMPLATES for e in sq._template_pool(conn, t, 42)}
    excluded = {(r["relation_key"], json.dumps(r["subject"], sort_keys=True)): r for r in result.excluded}
    shared = [i for i in test_items if (i["relation_key"], json.dumps(i["subject"], sort_keys=True)) in pool_keys]
    assert shared
    for item in shared:
        row = excluded[(item["relation_key"], json.dumps(item["subject"], sort_keys=True))]
        assert row["excluded_reason"] == "test_blocked"


# ─────────────────────────────────────────────
# 20 build_sql_qa — hop 집합 차단
# ─────────────────────────────────────────────
def test_20_build_hop_set_blocked(conn, names):
    """테스트 blocked_hop_sets 에 compare QA 의 hop 집합이 있으면 그 QA 는 excluded."""
    weights = {"single": 0.0, "consolidation": 0.0, "inverse": 0.0, "multi_hop": 1.0, "out_of_scope": 0.0}
    base = sq.build_sql_qa(conn, total=50, weights=weights, seed=42, groups=EMPTY_GROUPS, names=names)
    target = next(r for r in base.accepted if r["template_id"] == "Q_WINNER_VS_RUNNER_UP")
    hop_set = frozenset(h["group_id"] for h in target["hops"])
    groups = ts.TestGroups(scale="smoke", dataset_version="v", group_ids=frozenset(),
                           blocked_hop_sets=frozenset({hop_set}))
    result = sq.build_sql_qa(conn, total=50, weights=weights, seed=42, groups=groups, names=names)
    assert target["group_id"] in {r["group_id"] for r in result.excluded}
    assert target["group_id"] not in {r["group_id"] for r in result.accepted}


# ─────────────────────────────────────────────
# 21 08 그룹 키 정합
# ─────────────────────────────────────────────
def test_21_group_id_matches_08(conn, names, test_items):
    """08 어휘 relation 행은 08 규약 group_id, 같은 relation+subject 면 08 테스트 항목과 같은 ID."""
    result = sq.build_sql_qa(conn, total=500, weights=QA_WEIGHTS, seed=42, groups=EMPTY_GROUPS, names=names)
    test_ids = {(i["relation_key"], json.dumps(i["subject"], sort_keys=True)): i["group_id"] for i in test_items}
    matched = 0
    for row in result.accepted:
        if row["relation_key"] not in ts.RELATION_KEYS:
            continue
        assert row["group_id"] == ts.make_group_id(row["relation_key"], row["subject"])
        key = (row["relation_key"], json.dumps(row["subject"], sort_keys=True))
        if key in test_ids:
            assert row["group_id"] == test_ids[key]
            matched += 1
    assert matched > 0


# ─────────────────────────────────────────────
# 22 유형 비중 — single 만
# ─────────────────────────────────────────────
def test_22_weights_single_only(conn, names):
    """single 비중 1.0 이면 전부 single."""
    weights = {"single": 1.0, "consolidation": 0.0, "inverse": 0.0, "multi_hop": 0.0, "out_of_scope": 0.0}
    result = sq.build_sql_qa(conn, total=15, weights=weights, seed=42, groups=EMPTY_GROUPS, names=names)
    assert result.accepted and {r["qa_type"] for r in result.accepted} == {"single"}


# ─────────────────────────────────────────────
# 23 후보 부족 — shortfall 기록, 예외 없음
# ─────────────────────────────────────────────
def test_23_shortfall(conn, names):
    """total=10000 → shortfall 양수."""
    result = sq.build_sql_qa(conn, total=10000, weights=QA_WEIGHTS, seed=42, groups=EMPTY_GROUPS, names=names)
    assert result.shortfall and all(v > 0 for v in result.shortfall.values())
    assert sum(result.actual.values()) == len(result.accepted)


# ─────────────────────────────────────────────
# 24 결정성
# ─────────────────────────────────────────────
def test_24_deterministic(conn, names):
    """같은 입력 2회 → accepted 동일(id·순서 포함)."""
    first = sq.build_sql_qa(conn, total=30, weights=QA_WEIGHTS, seed=42, groups=EMPTY_GROUPS, names=names)
    second = sq.build_sql_qa(conn, total=30, weights=QA_WEIGHTS, seed=42, groups=EMPTY_GROUPS, names=names)
    assert first.accepted == second.accepted
    assert [r["id"] for r in first.accepted][:2] == ["sq-000001", "sq-000002"]


# ─────────────────────────────────────────────
# 25 write_outputs — 3개 JSONL + run_meta, atomic_write_jsonl 사용
# ─────────────────────────────────────────────
def test_25_write_outputs(conn, names, monkeypatch):
    """격리 루트에 산출물 4개를 쓰고 JSONL 은 atomic_write_jsonl 로 기록한다."""
    calls = []
    original = sq.atomic_write_jsonl

    # ─────────────────────────────────────────────
    # atomic_write_jsonl 호출 기록 래퍼
    # ─────────────────────────────────────────────
    def spy(path, rows):
        """호출 경로를 기록하고 원래 함수에 위임한다."""
        calls.append(Path(path).name)
        return original(path, rows)

    monkeypatch.setattr(sq, "atomic_write_jsonl", spy)
    result = sq.build_sql_qa(conn, total=20, weights=QA_WEIGHTS, seed=42, groups=EMPTY_GROUPS, names=names)
    out = get_paths().reflection_qa
    sq.write_outputs(result, out)
    assert sorted(calls) == sorted([sq.OUT_FILE, sq.EXCLUDED_FILE, sq.REJECTED_FILE])
    assert read_jsonl(out / sq.OUT_FILE) == result.accepted
    meta = json.loads((out / f"{sq.OUT_FILE}.run_meta.json").read_text(encoding="utf-8"))
    assert meta["extra"]["targets"] == result.targets


# ─────────────────────────────────────────────
# 격리 루트에 fixture Canonical·entity_names 복사
# ─────────────────────────────────────────────
def _copy_inputs(built_root: Path) -> None:
    """모듈 빌드 결과를 현재 격리 루트 data/processed 로 복사한다."""
    dst = get_paths().processed
    dst.mkdir(parents=True, exist_ok=True)
    for name in ("canonical.sqlite", "entity_names.json"):
        shutil.copy(built_root / "data" / "processed" / name, dst / name)


# ─────────────────────────────────────────────
# 26 run_sql_stage — 입력 누락
# ─────────────────────────────────────────────
def test_26_run_missing_input(built_root, configs_copy):
    """test_groups 없음 → 2, 출력 디렉터리 생성 안 함."""
    _copy_inputs(built_root)
    assert sq.run_sql_stage(scale="smoke") == 2
    assert not get_paths().reflection_qa.exists()


# ─────────────────────────────────────────────
# run_sql_stage 정상 경로 (HITL 1 의 축소판)
# ─────────────────────────────────────────────
def test_run_sql_stage_ok(built_root, configs_copy, groups):
    """입력이 모두 있으면 0, 3개 JSONL·run_meta 기록, 재실행 바이트 동일."""
    _copy_inputs(built_root)
    assert sq.run_sql_stage(scale="smoke") == 0
    out = get_paths().reflection_qa
    first = (out / sq.OUT_FILE).read_bytes()
    assert first and (out / sq.REJECTED_FILE).read_bytes() == b""
    assert (out / f"{sq.OUT_FILE}.run_meta.json").is_file()
    assert sq.main(["--scale", "smoke"]) == 0
    assert (out / sq.OUT_FILE).read_bytes() == first
