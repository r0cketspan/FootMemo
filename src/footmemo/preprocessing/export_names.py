# -*- coding: utf-8 -*-
"""entity_names.json 생성 — build.py 가 Canonical 교체 직후 호출, 14 entities 스냅이 입력으로 읽는다.

원칙: 엔티티 객체는 정확히 id·type·name 3개 키만 담는다 — 사실·관계 필드 금지(FR-04 개정, D22).
이름은 Canonical 영문 원본 그대로, 동명이인은 모두 포함(U-11: 처리는 14 담당).
같은 DB → 같은 바이트(결정적 정렬, 원자적 쓰기).
"""
from __future__ import annotations

import sqlite3
from collections import Counter
from pathlib import Path

from footmemo.canonical.queries import dataset_meta
from footmemo.common.io import atomic_write_json

SCHEMA_VERSION = 1
ENTITY_TYPES = ("tournament", "team", "player", "manager", "award")
_NAME_SQL = {
    "tournament": "SELECT tournament_id, tournament_name FROM tournaments",
    "team": "SELECT team_id, team_name FROM teams",
    "player": "SELECT player_id, full_name FROM players",
    "manager": "SELECT manager_id, full_name FROM managers",
    "award": "SELECT award_id, award_name FROM awards",
}


# ─────────────────────────────────────────────
# 이름 목록 문서 구성
# - 정렬 (ENTITY_TYPES 순서, name, id) — 파이썬 문자열 정렬로 SQLite collation 과 무관하게 고정
# ─────────────────────────────────────────────
def build_entity_names(conn: sqlite3.Connection) -> dict:
    """Canonical 에서 {schema_version, dataset_version, entities} 문서를 만든다."""
    entities = []
    for kind in ENTITY_TYPES:
        rows = conn.execute(_NAME_SQL[kind]).fetchall()
        entities.extend({"id": row[0], "type": kind, "name": row[1]} for row in rows)
    entities.sort(key=lambda e: (ENTITY_TYPES.index(e["type"]), e["name"], e["id"]))
    return {"schema_version": SCHEMA_VERSION,
            "dataset_version": dataset_meta(conn)["dataset_version"],
            "entities": entities}


# ─────────────────────────────────────────────
# 유형별 건수·중복 이름 수 집계
# - 중복 이름 수 = 같은 type 에서 2개 이상 id 를 가진 name 의 개수
# ─────────────────────────────────────────────
def _summarize(entities: list[dict]) -> dict:
    """엔티티 목록에서 counts·duplicate_names 를 계산한다."""
    counts = {kind: 0 for kind in ENTITY_TYPES}
    names: dict[str, Counter] = {kind: Counter() for kind in ENTITY_TYPES}
    for entity in entities:
        counts[entity["type"]] += 1
        names[entity["type"]][entity["name"]] += 1
    duplicates = {kind: sum(1 for n in names[kind].values() if n > 1) for kind in ENTITY_TYPES}
    return {"counts": counts, "duplicate_names": duplicates}


# ─────────────────────────────────────────────
# entity_names.json 원자적 기록
# - indent=2, sort_keys=False (키 순서 = 계약 순서)
# ─────────────────────────────────────────────
def export_entity_names(conn: sqlite3.Connection, out_path: Path) -> dict:
    """이름 목록을 out_path 에 쓰고 {counts, duplicate_names} 를 반환한다."""
    doc = build_entity_names(conn)
    atomic_write_json(Path(out_path), doc, indent=2, sort_keys=False)
    return _summarize(doc["entities"])
