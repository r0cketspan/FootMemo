"""05-ingestion: 로컬 git 저장소 fixture 로 취득 흐름 검증(네트워크 0)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from footmemo.cli import build_parser
from footmemo.common.io import file_sha256
from footmemo.common.paths import get_paths
from footmemo.ingestion import fetch
from footmemo.ingestion.fetch import (LICENSE_NOTE, REQUIRED_CSV_FILES, FetchError, fetch_fjelstul,
                                      read_license_section, run_git)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git 바이너리 없음")

README = ("# worldcup\nintro\n## The license\n"
          "The Fjelstul World Cup Database ... CC-BY-SA 4.0 license ...\n## Next\nother\n")
SOURCE_KEYS = {"schema_version", "source_name", "repo_url", "commit", "commit_date", "fetched_at",
               "local_path", "csv_dir", "csv_files", "readme_license_section", "license_note",
               "usage_restriction"}


def _git(repo: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args]
    return subprocess.run(cmd, cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def add_commit(repo: Path, change) -> str:
    change(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def upstream(tmp_path) -> tuple[Path, str]:
    repo = tmp_path / "upstream"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")

    def populate(r: Path) -> None:
        csv_dir = r / "data-csv"
        csv_dir.mkdir()
        for name in (*REQUIRED_CSV_FILES, "stadiums.csv"):
            (csv_dir / name).write_text("key_id\n1\n")
        (r / "README.md").write_text(README)

    return repo, add_commit(repo, populate)


def _head(repo: Path) -> str:
    return _git(repo, "rev-parse", "HEAD")


def _tmp_dirs() -> list[Path]:
    raw = get_paths().raw
    return list(raw.glob(".worldcup.tmp-*")) if raw.exists() else []


def _fetch(upstream, commit=None, **kw):
    repo, tip = upstream
    return fetch_fjelstul(commit=commit or tip, repo_url=str(repo), **kw)


def test_f1_first_fetch(upstream):
    result = _fetch(upstream)
    paths = get_paths()
    assert result.skipped is False
    assert (paths.raw_repo / "data-csv" / "matches.csv").is_file()
    assert _head(paths.raw_repo) == upstream[1]
    assert _tmp_dirs() == []
    assert result.previous_dir is None


def test_f2_source_json_fields(upstream):
    _fetch(upstream)
    paths = get_paths()
    meta = json.loads(paths.source_json.read_text(encoding="utf-8"))
    assert set(meta) == SOURCE_KEYS
    assert meta["commit"] == upstream[1]
    assert meta["schema_version"] == 1
    assert meta["local_path"] == "data/raw/worldcup"
    assert meta["csv_dir"] == "data/raw/worldcup/data-csv"
    names = [f["name"] for f in meta["csv_files"]]
    assert len(names) == 15 and names == sorted(names)
    for entry in meta["csv_files"]:
        csv = paths.raw_repo / "data-csv" / entry["name"]
        assert entry["sha256"] == file_sha256(csv)
        assert entry["size_bytes"] == csv.stat().st_size
    assert meta["fetched_at"].endswith("Z")
    assert meta["commit_date"]
    assert meta["usage_restriction"] == "non-commercial personal research (NFR-06)"


def test_f3_license_section(upstream):
    _fetch(upstream)
    meta = json.loads(get_paths().source_json.read_text(encoding="utf-8"))
    section = meta["readme_license_section"]
    assert section.startswith("## The license")
    assert "CC-BY-SA 4.0" in section
    assert "## Next" not in section and "other" not in section
    assert meta["license_note"] == LICENSE_NOTE


def test_f4_rerun_skips(upstream):
    _fetch(upstream)
    src = get_paths().source_json
    mtime, content = src.stat().st_mtime_ns, src.read_bytes()
    calls: list[list[str]] = []

    def recording(args, cwd):
        calls.append(list(args))
        return run_git(args, cwd)

    result = _fetch(upstream, git=recording)
    assert result.skipped is True
    assert src.stat().st_mtime_ns == mtime and src.read_bytes() == content
    assert not any("fetch" in c for c in calls)


def test_f5_source_json_rewritten(upstream):
    _fetch(upstream)
    src = get_paths().source_json
    src.unlink()
    result = _fetch(upstream)
    assert result.skipped is True
    assert json.loads(src.read_text(encoding="utf-8"))["commit"] == upstream[1]


def test_f6_other_commit_rejected(upstream):
    repo, sha1 = upstream
    _fetch(upstream)
    src = get_paths().source_json
    before = src.read_bytes()
    sha2 = add_commit(repo, lambda r: (r / "README.md").write_text(README + "more\n"))
    with pytest.raises(FetchError, match="--force"):
        _fetch(upstream, commit=sha2)
    assert _head(get_paths().raw_repo) == sha1
    assert src.read_bytes() == before


def test_f7_force_replaces(upstream):
    repo, sha1 = upstream
    _fetch(upstream)
    sha2 = add_commit(repo, lambda r: (r / "README.md").write_text(README + "more\n"))
    result = _fetch(upstream, commit=sha2, force=True)
    paths = get_paths()
    assert _head(paths.raw_repo) == sha2
    prevs = list(paths.raw.glob("worldcup.prev-*"))
    assert len(prevs) == 1 and _head(prevs[0]) == sha1
    assert result.previous_dir == prevs[0]
    assert json.loads(paths.source_json.read_text(encoding="utf-8"))["commit"] == sha2


def test_f8_dirty_rejected(upstream):
    _fetch(upstream)
    (get_paths().raw_repo / "data-csv" / "matches.csv").write_text("changed\n")
    with pytest.raises(FetchError, match="clean=False"):
        _fetch(upstream)


def test_f9_missing_required_csv(upstream):
    repo, _ = upstream
    tip = add_commit(repo, lambda r: (r / "data-csv" / "goals.csv").unlink())
    with pytest.raises(FetchError, match="goals.csv"):
        _fetch(upstream, commit=tip)
    assert not get_paths().raw_repo.exists()
    assert _tmp_dirs() == []


def test_f10_nonexistent_commit(upstream):
    with pytest.raises(FetchError):
        _fetch(upstream, commit="0" * 40)
    assert not get_paths().raw_repo.exists()
    assert _tmp_dirs() == []


@pytest.mark.parametrize("bad", ["master", "a" * 39, "A" * 40])
def test_f11_bad_commit_format(upstream, bad):
    calls = []
    with pytest.raises(FetchError, match="40자"):
        _fetch(upstream, commit=bad, git=lambda a, c: calls.append(a) or "")
    assert calls == []


def test_f12_tmp_leftover(upstream):
    leftover = get_paths().raw / f".worldcup.tmp-{os.getpid()}"
    leftover.mkdir(parents=True)
    (leftover / "keep").write_text("x")
    with pytest.raises(FetchError, match=re.escape(str(leftover))):
        _fetch(upstream)
    assert (leftover / "keep").is_file()


def test_f13_license_section_missing(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text("# worldcup\n## Other\ntext\n")
    assert read_license_section(readme) is None


def test_f14_license_section_case_insensitive(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text("# x\n## THE LICENSE\nCC-BY-SA 4.0\n## Next\nother\n")
    assert read_license_section(readme) == "## THE LICENSE\nCC-BY-SA 4.0"


def test_f15_cli_parse(upstream):
    tip = upstream[1]
    args = build_parser().parse_args(["fetch-data", "--commit", tip, "--force"])
    assert args.commit == tip
    assert args.force is True
    assert args.func is fetch.run


def test_f16_run_meta(upstream):
    _fetch(upstream)
    meta = json.loads((get_paths().raw / "SOURCE.run_meta.json").read_text(encoding="utf-8"))
    assert meta["command"] == "fetch-data"
    assert meta["extra"]["commit"] == upstream[1]


def test_f17_required_csv_constant():
    assert len(REQUIRED_CSV_FILES) == 14
    assert len(set(REQUIRED_CSV_FILES)) == 14
    assert all(name.endswith(".csv") for name in REQUIRED_CSV_FILES)
