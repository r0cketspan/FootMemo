# -*- coding: utf-8 -*-
"""Canonical SQLite 읽기 전용 연결 — queries.py 를 쓰는 모든 소비자(07·08·09·16·21)가 쓴다.

원칙: 항상 mode=ro URI 로 연다 — Canonical 은 build-canonical 만 쓰고 소비자는 쓰기 불가(FR-04, D18).
파일이 없으면 자동 생성하지 않고 FileNotFoundError(빌드 안내). 표준 sqlite3 만 의존.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

from footmemo.common.paths import get_paths


# ─────────────────────────────────────────────
# 읽기 전용 연결 열기
# - 기본 경로 get_paths().canonical_db
# - check_same_thread=False — 읽기 전용이라 스레드 간 공유 안전(API 워커 재사용)
# - 쓰기 시도 → sqlite3.OperationalError (readonly)
# ─────────────────────────────────────────────
def connect_ro(path: Path | None = None) -> sqlite3.Connection:
    """Canonical SQLite 를 읽기 전용으로 열고 row_factory=sqlite3.Row 로 설정한다.

    mode=ro 는 없는 파일을 만들지 않지만 오류 문구가 불친절하므로 먼저 존재를 확인해 안내한다.
    경로는 URI 퍼센트 인코딩 — '?'·'#'·공백이 든 경로에서도 URI 해석이 깨지지 않게.
    """
    db_path = Path(path) if path is not None else get_paths().canonical_db
    if not db_path.is_file():
        raise FileNotFoundError(f"canonical.sqlite 없음: footmemo build-canonical 먼저 실행 ({db_path})")
    conn = sqlite3.connect(f"file:{quote(str(db_path.resolve()))}?mode=ro", uri=True,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn
