# -*- coding: utf-8 -*-
"""실행 메타(run_meta.json) 수집·기록 — 산출물을 만드는 CLI(학습·ETL·평가 등)가 산출물 옆에 남긴다(NFR-03).

원칙: 패키지는 import 하지 않고 importlib.metadata 로 버전만 조회한다(torch 로드 방지, 규칙 1).
git 정보 조회 실패는 예외 대신 None. 비밀값(Settings)은 넣지 않는다 — 호출자가 YAML 설정만 전달.
"""
from __future__ import annotations

import importlib.metadata
import platform
import subprocess
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from footmemo.common.io import atomic_write_json, file_sha256
from footmemo.common.paths import get_paths
from footmemo.common.seed import DEFAULT_SEED

RUNMETA_PACKAGES = ("torch", "transformers", "trl", "peft", "bitsandbytes", "unsloth", "accelerate",
                    "datasets", "openai", "tiktoken", "fastapi", "sqlalchemy", "alembic", "pandas",
                    "rapidfuzz", "pyyaml", "pydantic", "numpy")


# ─────────────────────────────────────────────
# UTC 현재 시각 문자열
# - 초 단위 ISO8601 + 'Z' (02 spec 3.6)
# ─────────────────────────────────────────────
def utc_now_iso() -> str:
    """UTC 현재 시각을 'YYYY-MM-DDTHH:MM:SSZ' 로 반환한다."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ─────────────────────────────────────────────
# git 커밋·dirty 조회
# - git 없음·저장소 아님·timeout → commit/dirty 모두 None, 예외 전파 안 함 (test R5)
# ─────────────────────────────────────────────
def git_info(root: Path | None = None) -> dict:
    """rev-parse HEAD 와 status 로 커밋 해시·dirty 여부를 구한다.

    메타 수집 실패가 실제 작업(학습·ETL)을 멈추게 해서는 안 되므로 None 으로 기록한다.
    """
    cwd = root if root is not None else get_paths().root

    # ─────────────────────────────────────────────
    # git 명령 실행
    # - 실패·비0 종료 → None
    # ─────────────────────────────────────────────
    def git(*args: str) -> str | None:
        """git 명령 stdout 을 반환한다. 실패하면 None."""
        try:
            result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout if result.returncode == 0 else None

    commit = git("rev-parse", "HEAD")
    status = git("status", "--porcelain") if commit is not None else None
    if commit is None or status is None:
        return {"commit": None, "dirty": None}
    return {"commit": commit.strip(), "dirty": bool(status.strip())}


# ─────────────────────────────────────────────
# 패키지 버전 조회
# - import 하지 않음, 미설치면 None (test R4)
# ─────────────────────────────────────────────
def _package_version(name: str) -> str | None:
    """설치된 패키지 버전을 메타데이터로만 조회한다."""
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


# ─────────────────────────────────────────────
# 파일 경로·sha256 목록
# - 루트 기준 상대경로(루트 밖이면 절대경로)
# - 파일 없으면 sha256 None (test R3)
# ─────────────────────────────────────────────
def _file_entries(files: Sequence[Path], root: Path) -> list[dict]:
    """파일 목록을 {path, sha256} 항목으로 만든다."""
    entries = []
    for file in files:
        file = Path(file)
        absolute = file if file.is_absolute() else root / file
        try:
            shown = str(absolute.resolve().relative_to(root.resolve()))
        except ValueError:
            shown = str(absolute.resolve())
        sha = file_sha256(absolute) if absolute.is_file() else None
        entries.append({"path": shown, "sha256": sha})
    return entries


# ─────────────────────────────────────────────
# 실행 메타 dict 수집
# - 키 집합·schema_version 1 은 02 spec 3.6 스키마가 계약 (test R1)
# - 데이터·프롬프트·설정 파일 해시로 재현성 기록 (NFR-03)
# ─────────────────────────────────────────────
def collect_run_meta(*, command: str,
                     config: Mapping[str, Any] | None = None,
                     config_files: Sequence[Path] = (),
                     prompt_files: Sequence[Path] = (),
                     data_files: Sequence[Path] = (),
                     seed: int = DEFAULT_SEED,
                     extra: Mapping[str, Any] | None = None) -> dict:
    """명령·시각·seed·git·패키지 버전·설정·파일 해시를 모은다."""
    root = get_paths().root
    return {
        "schema_version": 1,
        "command": command,
        "created_at": utc_now_iso(),
        "seed": seed,
        "git": git_info(root),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": {name: _package_version(name) for name in RUNMETA_PACKAGES},
        "config": dict(config or {}),
        "config_files": _file_entries(config_files, root),
        "prompt_files": _file_entries(prompt_files, root),
        "data_files": _file_entries(data_files, root),
        "extra": dict(extra or {}),
    }


# ─────────────────────────────────────────────
# 실행 메타 기록
# - atomic_write_json — 중간 실패 시 이전 파일 유지
# ─────────────────────────────────────────────
def write_run_meta(out_dir: Path, meta: Mapping[str, Any], filename: str = "run_meta.json") -> Path:
    """메타를 out_dir/filename 에 원자적으로 쓰고 경로를 반환한다."""
    path = Path(out_dir) / filename
    atomic_write_json(path, dict(meta))
    return path
