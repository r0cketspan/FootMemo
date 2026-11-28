# -*- coding: utf-8 -*-
"""08-test-set 단위테스트: 그룹 규약·설정·배분·fixture Canonical 기반 테스트 셋 생성·기록 검증(네트워크·GPU 0).

원칙: 실데이터(data/)를 읽지 않는다 — 입력은 tests/fixtures/raw_mini 를 years=(2018, 2022)로 빌드한 모듈 단위
Canonical, 출력은 conftest 격리 루트. 케이스 ID 는 docs/harness/tasks/08-test-set/test.md 기준.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import shutil
from contextlib import closing
from pathlib import Path

import pytest

from footmemo.canonical.db import connect_ro
from footmemo.cli import build_parser, main
from footmemo.common.config import ConfigError
from footmemo.common.io import read_jsonl
from footmemo.common.paths import get_paths
from footmemo.preprocessing.build import build_canonical
from footmemo.synthesis import test_set as ts

FIXTURE = Path(__file__).parent / "fixtures" / "raw_mini"
SOURCE_META = {"commit": "35a8667f518b07469182ae16d35574dd0e7a00fb",
               "repo_url": "https://github.com/jfjelstul/worldcup.git"}
WEIGHTS = {"single": 0.35, "obscure": 0.25, "multi_hop": 0.30, "out_of_scope": 0.10}
ITEM_KEYS = {"id", "group_id", "relation_key", "subject", "template_id", "test_type", "qa_type", "question",
             "answer", "answers", "answerable", "oos_kind", "source_ids", "hops", "dataset_version"}
REPO_CONFIG = Path(__file__).resolve().parents[1] / "configs" / "qa_generation.yaml"


# ─────────────────────────────────────────────
# 모듈 scope fixture Canonical 연결
# - 모듈 전용 tmp 루트에서 한 번 빌드(빌드가 entity_names 등을 get_paths 로 쓰므로 FOOTMEMO_ROOT 임시 지정)
# - 연결은 DB 경로로 열어 두므로 테스트별 격리 루트 변경과 무관
# ─────────────────────────────────────────────
@pytest.fixture(scope="module")
def canonical_conn(tmp_path_factory):
    """fixture CSV 로 Canonical 을 한 번 빌드하고 읽기 전용 연결을 반환한다."""
    root = tmp_path_factory.mktemp("canonical_root")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("FOOTMEMO_ROOT", str(root))
        db = get_paths().canonical_db
        build_canonical(csv_dir=FIXTURE, out_path=db, source_meta=SOURCE_META, years=(2018, 2022))
    with closing(connect_ro(db)) as conn:
        yield conn


# ─────────────────────────────────────────────
# 테스트용 설정 dict (실제 yaml 과 같은 값, test 크기만 조정)
# ─────────────────────────────────────────────
def _cfg(test: int = 60, seed: int = 42, full_test: int = 500) -> dict:
    """주입용 QA 설정을 만든다."""
    return {"scale": "smoke", "seed": seed,
            "sizes": {"smoke": {"train": 300, "val": 50, "test": test},
                      "full": {"train": 5000, "val": 500, "test": full_test}},
            "qa_type_weights": {"single": 0.35, "consolidation": 0.25, "inverse": 0.15, "multi_hop": 0.20,
                                "out_of_scope": 0.05},
            "test_set": {"type_weights": dict(WEIGHTS), "obscure_max_appearances": 1}}


# ─────────────────────────────────────────────
# 후보 목록에서 (template_id, subject) 로 초안 찾기
# ─────────────────────────────────────────────
def _find(candidates: dict, template_id: str, subject: dict) -> dict:
    """해당 템플릿·subject 초안을 반환한다(없으면 AssertionError)."""
    for drafts in candidates.values():
        for d in drafts:
            if d["template_id"] == template_id and d["subject"] == subject:
                return d
    raise AssertionError(f"후보 없음: {template_id} {subject}")


# ─────────────────────────────────────────────
# 격리 루트에 실제 설정 복사
# ─────────────────────────────────────────────
def _copy_config() -> Path:
    """configs/qa_generation.yaml 을 격리 루트에 복사하고 경로를 반환한다."""
    dst = get_paths().configs / "qa_generation.yaml"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(REPO_CONFIG, dst)
    return dst


# ─────────────────────────────────────────────
# fixture 생성 결과 (smoke 60)
# ─────────────────────────────────────────────
@pytest.fixture(scope="module")
def built(canonical_conn):
    """build_test_set(smoke, test 60) 결과 (items, report)."""
    return ts.build_test_set(canonical_conn, scale="smoke", cfg=_cfg())


# ─────────────────────────────────────────────
# G1 subject 정규화 — 키 순서 무관
# ─────────────────────────────────────────────
def test_g1_canonical_subject_order():
    """키 순서가 달라도 같은 문자열."""
    expected = '{"team_id":"T-03","year":2022}'
    assert ts.canonical_subject({"year": 2022, "team_id": "T-03"}) == expected
    assert ts.canonical_subject({"team_id": "T-03", "year": 2022}) == expected


# ─────────────────────────────────────────────
# G2·G3 group_id 규약
# ─────────────────────────────────────────────
def test_g2_g3_make_group_id():
    """sha1 앞 16자 + 'g_', relation 이 다르면 다른 ID."""
    gid = ts.make_group_id("tournament.winner", {"year": 2022})
    assert gid == "g_" + hashlib.sha1('tournament.winner|{"year":2022}'.encode("utf-8")).hexdigest()[:16]
    assert len(gid) == 18
    assert ts.make_group_id("tournament.runner_up", {"year": 2022}) != gid


# ─────────────────────────────────────────────
# G4 허용 외 키·값
# ─────────────────────────────────────────────
@pytest.mark.parametrize("subject", [{"name": "x"}, {"year": 2022.0}, {"year": True}])
def test_g4_invalid_subject(subject):
    """허용 외 키, float·bool 값 → ValueError."""
    with pytest.raises(ValueError):
        ts.make_group_id("tournament.winner", subject)


# ─────────────────────────────────────────────
# G5 is_blocked
# ─────────────────────────────────────────────
def test_g5_is_blocked():
    """그룹 일치 또는 hop 집합(2개 이상) 일치면 차단."""
    groups = ts.TestGroups(scale="smoke", dataset_version="v", group_ids=frozenset({"a"}),
                           blocked_hop_sets=frozenset({frozenset({"h1", "h2"})}))
    assert ts.is_blocked(groups, "a")
    assert ts.is_blocked(groups, "z", ["h2", "h1"])
    assert not ts.is_blocked(groups, "z", ["h1"])
    assert not ts.is_blocked(groups, "z")


# ─────────────────────────────────────────────
# relation 어휘 표 정합 (09 신규 4개 포함)
# - 템플릿·RESOLVERS·hop 이 쓰는 key 는 전부 어휘에 있고 subject 키가 일치
# ─────────────────────────────────────────────
def test_relation_vocabulary(built):
    """RELATION_KEYS 가 08 템플릿·해석기와 09 신규 key 를 모두 담는다."""
    extra = {"tournament.finalists", "team.manager_and_result", "award.winner.by_team", "tournament.top_scorer"}
    assert extra <= set(ts.RELATION_KEYS) and not extra & set(ts.RESOLVERS)
    assert {t.relation_key for t in ts.TEMPLATES} <= set(ts.RELATION_KEYS)
    assert set(ts.RESOLVERS) <= set(ts.RELATION_KEYS)
    for keys, _meaning in ts.RELATION_KEYS.values():
        assert set(keys) <= ts.SUBJECT_KEYS
    items, _ = built
    for item in items:
        assert tuple(sorted(item["subject"])) == tuple(sorted(ts.RELATION_KEYS[item["relation_key"]][0]))
        for hop in item["hops"]:
            assert tuple(sorted(hop["subject"])) == tuple(sorted(ts.RELATION_KEYS[hop["relation_key"]][0]))


# ─────────────────────────────────────────────
# C1 실제 설정 파일
# ─────────────────────────────────────────────
def test_c1_real_config(repo_root):
    """configs/qa_generation.yaml 값 확인."""
    cfg = ts.load_qa_config(repo_root / "configs" / "qa_generation.yaml")
    assert cfg["scale"] == "smoke" and cfg["seed"] == 42
    assert cfg["sizes"]["smoke"]["test"] == 60
    assert abs(sum(cfg["qa_type_weights"].values()) - 1.0) < 1e-9
    assert set(cfg["test_set"]["type_weights"]) == set(ts.TEST_TYPES)


# ─────────────────────────────────────────────
# C2·C3 설정 오류
# ─────────────────────────────────────────────
@pytest.mark.parametrize("mutate", [
    lambda c: c["test_set"]["type_weights"].__setitem__("single", 0.5),
    lambda c: c.__setitem__("scale", "medium"),
])
def test_c2_c3_config_errors(tmp_path, mutate):
    """weights 합 오류·scale 오류 → ConfigError."""
    cfg = _cfg()
    mutate(cfg)
    path = tmp_path / "qa.yaml"
    path.write_text(json.dumps(cfg), encoding="utf-8")  # JSON 은 YAML 부분집합
    with pytest.raises(ConfigError):
        ts.load_qa_config(path)


# ─────────────────────────────────────────────
# A1~A3 최대잉여법 배분
# ─────────────────────────────────────────────
@pytest.mark.parametrize("total, expected", [
    (60, {"single": 21, "obscure": 15, "multi_hop": 18, "out_of_scope": 6}),
    (10, {"single": 4, "obscure": 2, "multi_hop": 3, "out_of_scope": 1}),
    (500, {"single": 175, "obscure": 125, "multi_hop": 150, "out_of_scope": 50}),
])
def test_a1_a3_allocate(total, expected):
    """Hamilton 배분, 동률은 TEST_TYPES 순서."""
    assert ts.allocate(total, WEIGHTS) == expected


# ─────────────────────────────────────────────
# A4 후보 부족
# ─────────────────────────────────────────────
def test_a4_shortfall(canonical_conn, caplog):
    """select_tests 는 있는 만큼만 고르고, build 리포트는 부족분을 기록한다."""
    picked = ts.select_tests({"single": [{"n": 1}, {"n": 2}]}, {"single": 5})
    assert picked == [{"n": 1}, {"n": 2}]
    assert "single" in caplog.text
    items, report = ts.build_test_set(canonical_conn, scale="smoke", cfg=_cfg(test=500))
    for t in ts.TEST_TYPES:
        short = report["requested"][t] - report["selected_by_type"][t]
        assert report["shortfall"].get(t, 0) == short
        assert report["selected_by_type"][t] == min(report["requested"][t], report["candidates_by_type"][t])
    assert len(items) == sum(report["selected_by_type"].values())


# ─────────────────────────────────────────────
# F1 스키마·id·group_id 유일
# ─────────────────────────────────────────────
def test_f1_schema(built):
    """키 집합 고정, id 연속, group_id 유일."""
    items, _ = built
    assert all(set(i) == ITEM_KEYS for i in items)
    assert [i["id"] for i in items] == [f"test_smoke_{n:04d}" for n in range(1, len(items) + 1)]
    assert len({i["group_id"] for i in items}) == len(items)
    assert [i["test_type"] for i in items] == sorted((i["test_type"] for i in items), key=ts.TEST_TYPES.index)


# ─────────────────────────────────────────────
# F2 qa_type 매핑
# ─────────────────────────────────────────────
def test_f2_qa_type(built):
    """obscure → single, 나머지 동일."""
    for item in built[0]:
        assert item["qa_type"] == ("single" if item["test_type"] == "obscure" else item["test_type"])


# ─────────────────────────────────────────────
# F3 정답 = SQL 결과
# ─────────────────────────────────────────────
def test_f3_verify_all(canonical_conn, built):
    """모든 항목 verify_item True, 오답 주입은 False."""
    items, _ = built
    assert all(ts.verify_item(canonical_conn, i) for i in items)
    wrong = copy.deepcopy(next(i for i in items if i["answerable"]))
    wrong["answers"] = ["Nowhere"]
    assert not ts.verify_item(canonical_conn, wrong)


# ─────────────────────────────────────────────
# F4 대표 단일 항목
# ─────────────────────────────────────────────
def test_f4_representative(canonical_conn):
    """우승국·개최국·득점 수·수상자 후보 값."""
    cands = ts.enumerate_candidates(canonical_conn, _cfg()["test_set"])
    assert _find(cands, "S_TOURNAMENT_WINNER", {"year": 2022})["answer"] == "Argentina"
    assert _find(cands, "S_TOURNAMENT_HOST", {"year": 2018})["answers"] == ["Russia"]
    goals = _find(cands, "S_PLAYER_GOALS", {"year": 2022, "player_id": "P-F2"})
    assert goals["answer"] == "2" and goals["source_ids"] == ["player:P-F2"]
    award = _find(cands, "S_AWARD_WINNER", {"year": 2022, "award_id": "A-4"})
    assert award["answer"] == "Kylian Mbappé" and award["source_ids"] == ["award:WC-2022"]


# ─────────────────────────────────────────────
# F5 다단계 항목
# ─────────────────────────────────────────────
def test_f5_multi_hop(canonical_conn):
    """다음 대회 성적·비교·골든볼 팀 성적·감독 국적과 hops."""
    cands = ts.enumerate_candidates(canonical_conn, _cfg()["test_set"])
    nxt = _find(cands, "M_WINNER_NEXT_RESULT", {"year": 2018})
    assert nxt["answer"] == "준우승"
    assert [(h["relation_key"], h["subject"]) for h in nxt["hops"]] == [
        ("tournament.winner", {"year": 2018}), ("team.result", {"year": 2022, "team_id": "T-30"})]
    assert all(h["group_id"] == ts.make_group_id(h["relation_key"], h["subject"]) for h in nxt["hops"])
    assert [h["answer"] for h in nxt["hops"]] == ["France", "준우승"]
    assert _find(cands, "M_WINNER_VS_RUNNER_UP", {"year1": 2018, "year2": 2022})["answer"] == "예"
    gb = _find(cands, "M_GOLDEN_BALL_TEAM_RESULT", {"year": 2018})
    assert gb["answer"] == "준우승" and gb["source_ids"] == ["award:WC-2018", "team:WC-2018:T-17"]
    assert _find(cands, "M_TEAM_MANAGER_COUNTRY", {"year": 2022, "team_id": "T-44"})["answer"] == "Japan"


# ─────────────────────────────────────────────
# F6 등록만 한 선수 (출전 0)
# ─────────────────────────────────────────────
def test_f6_registered_only(canonical_conn):
    """P-J4 출전 0, 등록 팀 Japan."""
    cands = ts.enumerate_candidates(canonical_conn, _cfg()["test_set"])
    assert _find(cands, "O_PLAYER_APPEARANCES", {"year": 2022, "player_id": "P-J4"})["answer"] == "0"
    assert _find(cands, "O_PLAYER_TEAM", {"year": 2022, "player_id": "P-J4"})["answer"] == "Japan"


# ─────────────────────────────────────────────
# F7 동명이인 제외
# ─────────────────────────────────────────────
def test_f7_homonyms_excluded(canonical_conn):
    """P-A3·P-J3(Juan Pérez) 는 어떤 후보 subject 에도 없음."""
    cands = ts.enumerate_candidates(canonical_conn, _cfg()["test_set"])
    for drafts in cands.values():
        for d in drafts:
            assert d["subject"].get("player_id") not in {"P-A3", "P-J3"}


# ─────────────────────────────────────────────
# F8 범위 밖 항목
# ─────────────────────────────────────────────
def test_f8_out_of_scope(built):
    """answerable False, '알 수 없음', 연도 범위."""
    oos = [i for i in built[0] if i["test_type"] == "out_of_scope"]
    assert oos
    for item in oos:
        assert item["answerable"] is False and item["answer"] == "알 수 없음"
        assert item["answers"] == [] and item["source_ids"] == [] and item["hops"] == []
        assert item["oos_kind"] in {"pre_2002", "post_2022", "womens"}
        year = item["subject"]["year"]
        if item["oos_kind"] == "womens":
            assert year in ts.WOMENS_YEARS
        else:
            assert not 2002 <= year <= 2022
    assert all(i["oos_kind"] is None for i in built[0] if i["answerable"])


# ─────────────────────────────────────────────
# F9 고유명사 영문 (D22)
# ─────────────────────────────────────────────
def test_f9_english_proper_nouns(built):
    """질문에 한국어 고유명사 없음, 팀 질문은 영문 팀명 포함."""
    korean = ("아르헨티나", "프랑스", "크로아티아", "일본", "메시", "음바페")
    for item in built[0]:
        assert not any(word in item["question"] for word in korean)
    team_items = [i for i in built[0] if i["template_id"] == "S_TEAM_RESULT"]
    assert team_items and all(re.search(r"[A-Z][a-z]+", i["question"]) for i in team_items)


# ─────────────────────────────────────────────
# F10 후보 0 템플릿·부족분 기록
# ─────────────────────────────────────────────
def test_f10_shortfall_reported(canonical_conn, built):
    """O_GROUP_MATCH_WINNER 후보 0 이어도 예외 없이 리포트에 반영."""
    cands = ts.enumerate_candidates(canonical_conn, _cfg()["test_set"])
    assert not any(d["template_id"] == "O_GROUP_MATCH_WINNER" for d in cands["obscure"])
    items, report = built
    assert report["candidates_by_type"] == {t: len(cands[t]) for t in ts.TEST_TYPES}
    assert report["shortfall"] == {t: report["requested"][t] - report["selected_by_type"][t]
                                   for t in ts.TEST_TYPES
                                   if report["selected_by_type"][t] < report["requested"][t]}
    assert "O_GROUP_MATCH_WINNER" not in report["selected_by_template"]


# ─────────────────────────────────────────────
# F11 source_ids 규약
# ─────────────────────────────────────────────
def test_f11_source_ids(built):
    """06 document_id 형식."""
    for item in built[0]:
        for sid in item["source_ids"]:
            assert re.match(r"^(tournament|team|player|match|manager|award):", sid)
            if sid.startswith("team:"):
                assert re.match(r"^team:WC-\d{4}:T-", sid)


# ─────────────────────────────────────────────
# F12 결정성
# ─────────────────────────────────────────────
def test_f12_deterministic(canonical_conn, built):
    """두 번 빌드하면 직렬화 바이트 동일."""
    again, _ = ts.build_test_set(canonical_conn, scale="smoke", cfg=_cfg())
    assert ts._jsonl_bytes(again) == ts._jsonl_bytes(built[0])


# ─────────────────────────────────────────────
# F13 seed 영향
# - 후보 > quota 인 유형은 순서 목록이 달라지고, 후보 ≤ quota 인 유형은 집합이 같다
# ─────────────────────────────────────────────
def test_f13_seed_changes_selection(canonical_conn, built):
    """seed 43 은 선택 구성/순서를 바꾼다."""
    items42, report = built
    items43, _ = ts.build_test_set(canonical_conn, scale="smoke", cfg=_cfg(seed=43))
    for t in ts.TEST_TYPES:
        g42 = [i["group_id"] for i in items42 if i["test_type"] == t]
        g43 = [i["group_id"] for i in items43 if i["test_type"] == t]
        if report["candidates_by_type"][t] > report["requested"][t]:
            assert g42 != g43
        else:
            assert set(g42) == set(g43)


# ─────────────────────────────────────────────
# F14 smoke ⊆ full
# ─────────────────────────────────────────────
def test_f14_smoke_subset_of_full(canonical_conn):
    """같은 seed 에서 작은 규모 group_id 집합 ⊆ 큰 규모."""
    cfg = _cfg(test=10, full_test=30)
    smoke, _ = ts.build_test_set(canonical_conn, scale="smoke", cfg=cfg)
    full, _ = ts.build_test_set(canonical_conn, scale="full", cfg=cfg)
    assert {i["group_id"] for i in smoke} <= {i["group_id"] for i in full}
    assert len(smoke) == 10 and full[0]["id"] == "test_full_0001"


# ─────────────────────────────────────────────
# W1·W2 최초 기록·그룹 파일
# ─────────────────────────────────────────────
def test_w1_w2_write(built):
    """세 파일 생성, count·정렬, blocked_hop_sets = 다단계 hop 집합."""
    _copy_config()
    items, report = built
    out = ts.write_test_set(items, report, scale="smoke", cfg=_cfg())
    splits = get_paths().splits
    assert out == splits / "test_smoke.jsonl"
    assert (splits / "test_smoke.jsonl.run_meta.json").is_file()
    groups = json.loads((splits / "test_groups_smoke.json").read_text(encoding="utf-8"))
    assert groups["count"] == len(read_jsonl(out)) == len(items)
    assert groups["group_ids"] == sorted(groups["group_ids"])
    assert [b["group_id"] for b in groups["blocked"]] == groups["group_ids"]
    expected = {tuple(sorted(h["group_id"] for h in i["hops"])) for i in items if i["test_type"] == "multi_hop"}
    assert [tuple(s) for s in groups["blocked_hop_sets"]] == sorted(expected)
    assert read_jsonl(out) == items


# ─────────────────────────────────────────────
# W3 동일 재실행
# ─────────────────────────────────────────────
def test_w3_unchanged(built, caplog):
    """내용이 같으면 파일을 다시 쓰지 않고 '변경 없음'."""
    _copy_config()
    items, report = built
    ts.write_test_set(items, report, scale="smoke", cfg=_cfg())
    splits = get_paths().splits
    mtimes = {p.name: p.stat().st_mtime_ns for p in splits.iterdir()}
    with caplog.at_level(logging.INFO, logger="footmemo.synthesis.test_set"):
        ts.write_test_set(items, report, scale="smoke", cfg=_cfg())
    assert {p.name: p.stat().st_mtime_ns for p in splits.iterdir()} == mtimes
    assert "변경 없음" in caplog.text


# ─────────────────────────────────────────────
# W4·W5 다른 내용 덮어쓰기
# ─────────────────────────────────────────────
def test_w4_w5_overwrite(canonical_conn, built):
    """force 없으면 거부(기존 불변), force 면 .prev 보관 후 교체."""
    _copy_config()
    items, report = built
    out = ts.write_test_set(items, report, scale="smoke", cfg=_cfg())
    groups_path = get_paths().splits / "test_groups_smoke.json"
    old_jsonl, old_groups = out.read_bytes(), groups_path.read_bytes()
    new_items, new_report = ts.build_test_set(canonical_conn, scale="smoke", cfg=_cfg(seed=43))
    with pytest.raises(ts.TestSetExistsError, match="--force") as exc:
        ts.write_test_set(new_items, new_report, scale="smoke", cfg=_cfg(seed=43))
    assert exc.value.exit_code == 1
    assert out.read_bytes() == old_jsonl and groups_path.read_bytes() == old_groups
    ts.write_test_set(new_items, new_report, scale="smoke", cfg=_cfg(seed=43), force=True)
    assert out.with_name("test_smoke.jsonl.prev").read_bytes() == old_jsonl
    assert groups_path.with_name("test_groups_smoke.json.prev").read_bytes() == old_groups
    assert read_jsonl(out) == new_items


# ─────────────────────────────────────────────
# 중단 잔여 복구: jsonl 동일·groups 누락 → force 없이 groups 재생성
# ─────────────────────────────────────────────
def test_w_groups_self_heal(built):
    """groups 파일이 없으면 jsonl 이 같아도 다시 쓴다."""
    _copy_config()
    items, report = built
    ts.write_test_set(items, report, scale="smoke", cfg=_cfg())
    groups_path = get_paths().splits / "test_groups_smoke.json"
    groups_path.unlink()
    ts.write_test_set(items, report, scale="smoke", cfg=_cfg())
    assert groups_path.is_file()


# ─────────────────────────────────────────────
# W6 load_test_groups
# ─────────────────────────────────────────────
def test_w6_load_test_groups(built):
    """그룹 ID == jsonl group_id 집합, 없는 scale → FileNotFoundError."""
    _copy_config()
    items, report = built
    ts.write_test_set(items, report, scale="smoke", cfg=_cfg())
    groups = ts.load_test_groups("smoke")
    assert groups.group_ids == {i["group_id"] for i in items}
    assert ts.load_test_groups() == groups  # 기본 scale = 설정 scale
    assert all(len(s) == 2 for s in groups.blocked_hop_sets)
    with pytest.raises(FileNotFoundError, match="define-tests"):
        ts.load_test_groups("full")


# ─────────────────────────────────────────────
# W7 run_meta
# ─────────────────────────────────────────────
def test_w7_run_meta(built):
    """extra.selected_by_type 합 == 행 수, config 파일 경로 상대."""
    _copy_config()
    items, report = built
    ts.write_test_set(items, report, scale="smoke", cfg=_cfg())
    meta = json.loads((get_paths().splits / "test_smoke.jsonl.run_meta.json").read_text(encoding="utf-8"))
    assert meta["command"] == "define-tests"
    assert sum(meta["extra"]["selected_by_type"].values()) == len(items)
    assert meta["config_files"][0]["path"] == "configs/qa_generation.yaml"
    assert meta["config_files"][0]["sha256"] is not None


# ─────────────────────────────────────────────
# W8 CLI
# ─────────────────────────────────────────────
def test_w8_cli(capsys):
    """Canonical 없는 격리 루트 → 1, 인자 파싱 정상."""
    assert main(["define-tests"]) == 1
    assert "canonical.sqlite" in capsys.readouterr().err
    args = build_parser().parse_args(["define-tests", "--scale", "full", "--force"])
    assert args.scale == "full" and args.force is True and args.func is ts.run


# ─────────────────────────────────────────────
# CLI 정상 실행 (fixture Canonical 복사)
# ─────────────────────────────────────────────
def test_cli_define_tests(canonical_conn, capsys):
    """define-tests 가 파일을 만들고, 재실행은 변경 없음으로 0."""
    _copy_config()
    db_path = Path(canonical_conn.execute("PRAGMA database_list").fetchone()["file"])
    get_paths().processed.mkdir(parents=True)
    shutil.copy(db_path, get_paths().canonical_db)
    assert main(["define-tests"]) == 0
    assert "테스트 59개" in capsys.readouterr().out
    assert main(["define-tests"]) == 0
    assert (get_paths().splits / "test_smoke.jsonl").is_file()
