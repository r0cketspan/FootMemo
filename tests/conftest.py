# -*- coding: utf-8 -*-
"""pytest 공통 fixture — 테스트 격리: 실제 .env·data/·run/ 을 절대 건드리지 않는다(NFR-04, CLAUDE.md §5).

autouse isolated_root 가 FOOTMEMO_ROOT 를 tmp 로 바꾸고 관련 env 를 제거한다(02 spec 3.9).
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from footmemo.common.config import get_settings


# ─────────────────────────────────────────────
# autouse 격리 루트
# - FOOTMEMO_* · OPENAI_API_KEY · MEMORY_ADAPTER_PATH 제거, FOOTMEMO_ROOT=tmp/root
# - get_settings 캐시를 전·후 비움 — 테스트 간 설정 누수 방지
# ─────────────────────────────────────────────
@pytest.fixture(autouse=True)
def isolated_root(tmp_path, monkeypatch) -> Path:
    """테스트마다 격리된 프로젝트 루트를 만들고 반환한다."""
    root = tmp_path / "root"
    root.mkdir()
    for key in list(os.environ):
        if key.startswith("FOOTMEMO_"):
            monkeypatch.delenv(key)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("MEMORY_ADAPTER_PATH", raising=False)
    monkeypatch.setenv("FOOTMEMO_ROOT", str(root))
    get_settings.cache_clear()
    yield root
    get_settings.cache_clear()


# ─────────────────────────────────────────────
# 실제 저장소 루트
# - configs/·src/ 읽기 전용 참조용
# ─────────────────────────────────────────────
@pytest.fixture
def repo_root() -> Path:
    """실제 저장소 루트 경로를 반환한다."""
    return Path(__file__).resolve().parents[1]
