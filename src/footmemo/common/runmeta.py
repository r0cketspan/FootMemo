"""실행 메타(run_meta.json) 수집·기록. 패키지는 import 하지 않고 버전만 조회한다."""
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


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_info(root: Path | None = None) -> dict:
    cwd = root if root is not None else get_paths().root

    def git(*args: str) -> str | None:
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


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _file_entries(files: Sequence[Path], root: Path) -> list[dict]:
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


def collect_run_meta(*, command: str,
                     config: Mapping[str, Any] | None = None,
                     config_files: Sequence[Path] = (),
                     prompt_files: Sequence[Path] = (),
                     data_files: Sequence[Path] = (),
                     seed: int = DEFAULT_SEED,
                     extra: Mapping[str, Any] | None = None) -> dict:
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


def write_run_meta(out_dir: Path, meta: Mapping[str, Any], filename: str = "run_meta.json") -> Path:
    path = Path(out_dir) / filename
    atomic_write_json(path, dict(meta))
    return path
