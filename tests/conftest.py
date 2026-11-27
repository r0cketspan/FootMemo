"""테스트 격리: 실제 .env·data/·run/ 을 절대 건드리지 않는다(NFR-04, CLAUDE.md §5)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from footmemo.common.config import get_settings


@pytest.fixture(autouse=True)
def isolated_root(tmp_path, monkeypatch) -> Path:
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


@pytest.fixture
def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]
