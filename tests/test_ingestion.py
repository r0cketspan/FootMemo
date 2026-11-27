# -*- coding: utf-8 -*-
"""05-ingestion 단위테스트: 로컬 git 저장소 fixture 로 취득 흐름 검증(네트워크 0).

원칙: GitHub 에 접속하지 않는다 — upstream 은 tmp 의 로컬 git 저장소. git 바이너리가 없으면 전체 skip.
케이스 ID 는 docs/harness/tasks/05-ingestion/test.md 기준.
"""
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


# ─────────────────────────────────────────────
# 테스트용 git 실행
# - 사용자 git 설정과 무관하게 작성자·서명 옵션 고정
# ─────────────────────────────────────────────
def _git(repo: Path, *args: str) -> str:
    """repo 에서 git 명령을 실행하고 stdout 을 반환한다."""
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args]
    return subprocess.run(cmd, cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


# ─────────────────────────────────────────────
# 변경 후 커밋
# ─────────────────────────────────────────────
def add_commit(repo: Path, change) -> str:
    """change(repo) 를 적용해 커밋하고 새 SHA 를 반환한다."""
    change(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    return _git(repo, "rev-parse", "HEAD")


# ─────────────────────────────────────────────
# 가짜 Fjelstul upstream 저장소
# - 필수 CSV 14개 + 여분 CSV + 라이선스 절 README
# ─────────────────────────────────────────────
@pytest.fixture
def upstream(tmp_path) -> tuple[Path, str]:
    """로컬 upstream 저장소와 첫 커밋 SHA 를 만든다."""
    repo = tmp_path / "upstream"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "master")

    # ─────────────────────────────────────────────
    # 초기 파일 작성
    # ─────────────────────────────────────────────
    def populate(r: Path) -> None:
        """data-csv/ 와 README.md 를 만든다."""
        csv_dir = r / "data-csv"
        csv_dir.mkdir()
        for name in (*REQUIRED_CSV_FILES, "stadiums.csv"):
            (csv_dir / name).write_text("key_id\n1\n")
        (r / "README.md").write_text(README)

    return repo, add_commit(repo, populate)


# ─────────────────────────────────────────────
# HEAD SHA
# ─────────────────────────────────────────────
def _head(repo: Path) -> str:
    """저장소의 HEAD 커밋을 반환한다."""
    return _git(repo, "rev-parse", "HEAD")


# ─────────────────────────────────────────────
# tmp 잔해 디렉터리 목록
# ─────────────────────────────────────────────
def _tmp_dirs() -> list[Path]:
    """data/raw 아래 .worldcup.tmp-* 목록."""
    raw = get_paths().raw
    return list(raw.glob(".worldcup.tmp-*")) if raw.exists() else []


# ─────────────────────────────────────────────
# upstream 기준 취득 호출
# ─────────────────────────────────────────────
def _fetch(upstream, commit=None, **kw):
    """로컬 upstream 을 repo_url 로 fetch_fjelstul 을 호출한다."""
    repo, tip = upstream
    return fetch_fjelstul(commit=commit or tip, repo_url=str(repo), **kw)


# ─────────────────────────────────────────────
# 최초 취득
# - 05 test.md F1
# ─────────────────────────────────────────────
def test_f1_first_fetch(upstream):
    """지정 커밋을 data/raw/worldcup 에 체크아웃한다."""
    result = _fetch(upstream)
    paths = get_paths()
    assert result.skipped is False
    assert (paths.raw_repo / "data-csv" / "matches.csv").is_file()
    assert _head(paths.raw_repo) == upstream[1]
    assert _tmp_dirs() == []
    assert result.previous_dir is None


# ─────────────────────────────────────────────
# SOURCE.json 필드
# - 05 test.md F2
# ─────────────────────────────────────────────
def test_f2_source_json_fields(upstream):
    """키 집합·커밋·CSV 해시가 spec 과 일치한다."""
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


# ─────────────────────────────────────────────
# 라이선스 절 기록
# - 05 test.md F3
# ─────────────────────────────────────────────
def test_f3_license_section(upstream):
    """README 라이선스 절 원문과 불일치 메모가 기록된다."""
    _fetch(upstream)
    meta = json.loads(get_paths().source_json.read_text(encoding="utf-8"))
    section = meta["readme_license_section"]
    assert section.startswith("## The license")
    assert "CC-BY-SA 4.0" in section
    assert "## Next" not in section and "other" not in section
    assert meta["license_note"] == LICENSE_NOTE


# ─────────────────────────────────────────────
# 재실행 건너뜀
# - 05 test.md F4
# ─────────────────────────────────────────────
def test_f4_rerun_skips(upstream):
    """같은 커밋 재실행은 git fetch 없이 건너뛰고 SOURCE.json 불변."""
    _fetch(upstream)
    src = get_paths().source_json
    mtime, content = src.stat().st_mtime_ns, src.read_bytes()
    calls: list[list[str]] = []

    # ─────────────────────────────────────────────
    # git 호출 기록 대역
    # ─────────────────────────────────────────────
    def recording(args, cwd):
        """git 인자를 기록하고 실제 git 을 실행한다."""
        calls.append(list(args))
        return run_git(args, cwd)

    result = _fetch(upstream, git=recording)
    assert result.skipped is True
    assert src.stat().st_mtime_ns == mtime and src.read_bytes() == content
    assert not any("fetch" in c for c in calls)


# ─────────────────────────────────────────────
# SOURCE.json 재작성
# - 05 test.md F5
# ─────────────────────────────────────────────
def test_f5_source_json_rewritten(upstream):
    """SOURCE.json 만 없으면 체크아웃 없이 다시 쓴다."""
    _fetch(upstream)
    src = get_paths().source_json
    src.unlink()
    result = _fetch(upstream)
    assert result.skipped is True
    assert json.loads(src.read_text(encoding="utf-8"))["commit"] == upstream[1]


# ─────────────────────────────────────────────
# 다른 커밋 거부
# - 05 test.md F6
# ─────────────────────────────────────────────
def test_f6_other_commit_rejected(upstream):
    """--force 없이 다른 커밋 요청은 FetchError."""
    repo, sha1 = upstream
    _fetch(upstream)
    src = get_paths().source_json
    before = src.read_bytes()
    sha2 = add_commit(repo, lambda r: (r / "README.md").write_text(README + "more\n"))
    with pytest.raises(FetchError, match="--force"):
        _fetch(upstream, commit=sha2)
    assert _head(get_paths().raw_repo) == sha1
    assert src.read_bytes() == before


# ─────────────────────────────────────────────
# --force 교체
# - 05 test.md F7
# ─────────────────────────────────────────────
def test_f7_force_replaces(upstream):
    """이전 체크아웃을 prev-<ts> 로 보존하고 교체한다."""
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


# ─────────────────────────────────────────────
# dirty 거부
# - 05 test.md F8
# ─────────────────────────────────────────────
def test_f8_dirty_rejected(upstream):
    """작업 트리가 수정됐으면 FetchError."""
    _fetch(upstream)
    (get_paths().raw_repo / "data-csv" / "matches.csv").write_text("changed\n")
    with pytest.raises(FetchError, match="clean=False"):
        _fetch(upstream)


# ─────────────────────────────────────────────
# 필수 CSV 누락
# - 05 test.md F9
# ─────────────────────────────────────────────
def test_f9_missing_required_csv(upstream):
    """필수 CSV 가 없으면 FetchError, dest·tmp 미생성."""
    repo, _ = upstream
    tip = add_commit(repo, lambda r: (r / "data-csv" / "goals.csv").unlink())
    with pytest.raises(FetchError, match="goals.csv"):
        _fetch(upstream, commit=tip)
    assert not get_paths().raw_repo.exists()
    assert _tmp_dirs() == []


# ─────────────────────────────────────────────
# 존재하지 않는 커밋
# - 05 test.md F10
# ─────────────────────────────────────────────
def test_f10_nonexistent_commit(upstream):
    """없는 커밋은 FetchError, 잔해 없음."""
    with pytest.raises(FetchError):
        _fetch(upstream, commit="0" * 40)
    assert not get_paths().raw_repo.exists()
    assert _tmp_dirs() == []


# ─────────────────────────────────────────────
# 커밋 형식 오류
# - 05 test.md F11
# ─────────────────────────────────────────────
@pytest.mark.parametrize("bad", ["master", "a" * 39, "A" * 40])
def test_f11_bad_commit_format(upstream, bad):
    """40자 hex 가 아니면 git 호출 없이 FetchError."""
    calls = []
    with pytest.raises(FetchError, match="40자"):
        _fetch(upstream, commit=bad, git=lambda a, c: calls.append(a) or "")
    assert calls == []


# ─────────────────────────────────────────────
# tmp 잔해
# - 05 test.md F12
# ─────────────────────────────────────────────
def test_f12_tmp_leftover(upstream):
    """이전 실패 잔해가 있으면 지우지 않고 FetchError."""
    leftover = get_paths().raw / f".worldcup.tmp-{os.getpid()}"
    leftover.mkdir(parents=True)
    (leftover / "keep").write_text("x")
    with pytest.raises(FetchError, match=re.escape(str(leftover))):
        _fetch(upstream)
    assert (leftover / "keep").is_file()


# ─────────────────────────────────────────────
# 라이선스 절 없음
# - 05 test.md F13
# ─────────────────────────────────────────────
def test_f13_license_section_missing(tmp_path):
    """절이 없으면 None."""
    readme = tmp_path / "README.md"
    readme.write_text("# worldcup\n## Other\ntext\n")
    assert read_license_section(readme) is None


# ─────────────────────────────────────────────
# 라이선스 절 대소문자
# - 05 test.md F14
# ─────────────────────────────────────────────
def test_f14_license_section_case_insensitive(tmp_path):
    """제목 대소문자와 무관하게 추출한다."""
    readme = tmp_path / "README.md"
    readme.write_text("# x\n## THE LICENSE\nCC-BY-SA 4.0\n## Next\nother\n")
    assert read_license_section(readme) == "## THE LICENSE\nCC-BY-SA 4.0"


# ─────────────────────────────────────────────
# CLI 인자
# - 05 test.md F15
# ─────────────────────────────────────────────
def test_f15_cli_parse(upstream):
    """fetch-data 인자가 파싱되고 run 에 연결된다."""
    tip = upstream[1]
    args = build_parser().parse_args(["fetch-data", "--commit", tip, "--force"])
    assert args.commit == tip
    assert args.force is True
    assert args.func is fetch.run


# ─────────────────────────────────────────────
# run_meta 기록
# - 05 test.md F16
# ─────────────────────────────────────────────
def test_f16_run_meta(upstream):
    """SOURCE.run_meta.json 이 command fetch-data 로 기록된다."""
    _fetch(upstream)
    meta = json.loads((get_paths().raw / "SOURCE.run_meta.json").read_text(encoding="utf-8"))
    assert meta["command"] == "fetch-data"
    assert meta["extra"]["commit"] == upstream[1]


# ─────────────────────────────────────────────
# 필수 CSV 상수
# - 05 test.md F17
# ─────────────────────────────────────────────
def test_f17_required_csv_constant():
    """14개, 중복 없음, 모두 .csv."""
    assert len(REQUIRED_CSV_FILES) == 14
    assert len(set(REQUIRED_CSV_FILES)) == 14
    assert all(name.endswith(".csv") for name in REQUIRED_CSV_FILES)
