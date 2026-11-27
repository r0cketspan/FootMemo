"""Fjelstul World Cup Database 지정 커밋 취득·검증·SOURCE.json 기록(FR-01, NFR-03, NFR-06, P-2)."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from footmemo.common.io import atomic_write_json, file_sha256
from footmemo.common.paths import ProjectPaths, get_paths
from footmemo.common.runmeta import collect_run_meta, write_run_meta

logger = logging.getLogger(__name__)

FJELSTUL_REPO_URL = "https://github.com/jfjelstul/worldcup.git"
DEFAULT_COMMIT = "35a8667f518b07469182ae16d35574dd0e7a00fb"  # 2026-11-28 master HEAD
CSV_SUBDIR = "data-csv"
REQUIRED_CSV_FILES = (
    "tournaments.csv", "teams.csv", "players.csv", "managers.csv", "matches.csv", "goals.csv",
    "penalty_kicks.csv", "squads.csv", "player_appearances.csv", "awards.csv", "award_winners.csv",
    "manager_appointments.csv", "qualified_teams.csv", "tournament_standings.csv",
)  # 06 schema_map.REQUIRED_COLUMNS 의 키 집합과 같아야 한다(06 테스트에서 검증)
LICENSE_NOTE = ("WMP:44 기록: GitHub README CC BY-NC-SA 4.0 vs WorldCups.ai CC BY-SA 4.0 불일치. "
                "실제 조건은 readme_license_section 원문 참조. 비상업적 개인 연구로 사용 제한(NFR-06), "
                "데이터셋·모델 공개 전 별도 검토.")
SOURCE_NAME = "Fjelstul World Cup Database"
USAGE_RESTRICTION = "non-commercial personal research (NFR-06)"
_COMMIT_RE = re.compile(r"[0-9a-f]{40}")
_LICENSE_HEADER_RE = re.compile(r"^##\s+the license\s*$", re.IGNORECASE)


class FetchError(Exception):
    exit_code = 1


@dataclass(frozen=True)
class FetchResult:
    repo_dir: Path
    commit: str
    skipped: bool
    source_json: Path
    previous_dir: Path | None


GitRunner = Callable[[Sequence[str], "Path | None"], str]


def run_git(args: Sequence[str], cwd: Path | None) -> str:
    try:
        result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        raise FetchError(f"git {' '.join(args)} 실패: {exc}") from exc
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        raise FetchError(f"git {' '.join(args)} 실패: {lines[-1] if lines else result.returncode}")
    return result.stdout.strip()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _rel(path: Path, root: Path) -> str:
    try:
        return Path(path).resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def checkout_commit(repo_url: str, commit: str, dest: Path, git: GitRunner) -> None:
    git(["init", "-q", str(dest)], None)
    git(["remote", "add", "origin", repo_url], dest)
    git(["fetch", "-q", "--depth", "1", "origin", commit], dest)
    git(["checkout", "-q", "--detach", "FETCH_HEAD"], dest)
    head = git(["rev-parse", "HEAD"], dest)
    if head != commit:
        raise FetchError(f"체크아웃 커밋 불일치: 기대 {commit}, 실제 {head}")


def current_commit(repo_dir: Path, git: GitRunner) -> str | None:
    if not (Path(repo_dir) / ".git").exists():
        return None
    try:
        return git(["rev-parse", "HEAD"], repo_dir)
    except FetchError:
        return None


def is_clean(repo_dir: Path, git: GitRunner) -> bool:
    try:
        return git(["status", "--porcelain"], repo_dir) == ""
    except FetchError:
        return False


def check_required_csv(repo_dir: Path) -> list[str]:
    csv_dir = Path(repo_dir) / CSV_SUBDIR
    return [name for name in REQUIRED_CSV_FILES if not (csv_dir / name).is_file()]


def read_license_section(readme: Path) -> str | None:
    try:
        lines = Path(readme).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    start = next((i for i, line in enumerate(lines) if _LICENSE_HEADER_RE.match(line)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[start:end]).strip()


def build_source_meta(repo_dir: Path, *, commit: str, repo_url: str, fetched_at: datetime,
                      root: Path, git: GitRunner) -> dict:
    repo_dir = Path(repo_dir)
    csv_dir = repo_dir / CSV_SUBDIR
    license_section = read_license_section(repo_dir / "README.md")
    if license_section is None:
        logger.warning("README.md 에서 '## The license' 절을 찾지 못함: %s", repo_dir)
    return {
        "schema_version": 1,
        "source_name": SOURCE_NAME,
        "repo_url": repo_url,
        "commit": commit,
        "commit_date": git(["log", "-1", "--format=%cI"], repo_dir),
        "fetched_at": fetched_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "local_path": _rel(repo_dir, root),
        "csv_dir": _rel(csv_dir, root),
        "csv_files": [{"name": p.name, "sha256": file_sha256(p), "size_bytes": p.stat().st_size}
                      for p in sorted(csv_dir.glob("*.csv"), key=lambda p: p.name)],
        "readme_license_section": license_section,
        "license_note": LICENSE_NOTE,
        "usage_restriction": USAGE_RESTRICTION,
    }


def _source_commit(source_json: Path) -> str | None:
    try:
        return json.loads(source_json.read_text(encoding="utf-8")).get("commit")
    except (FileNotFoundError, ValueError, AttributeError):
        return None


def fetch_fjelstul(*, commit: str = DEFAULT_COMMIT, repo_url: str = FJELSTUL_REPO_URL,
                   paths: ProjectPaths | None = None, force: bool = False,
                   git: GitRunner = run_git, now: Callable[[], datetime] = _utc_now) -> FetchResult:
    if not isinstance(commit, str) or not _COMMIT_RE.fullmatch(commit):
        raise FetchError(f"commit 은 40자 소문자 hex 여야 합니다(브랜치·태그 이름 불가): {commit!r}")
    paths = paths or get_paths()
    root, dest, src_json = paths.root, paths.raw_repo, paths.source_json

    if dest.exists():
        head = current_commit(dest, git)
        clean = head is not None and is_clean(dest, git)
        if head == commit and clean:
            missing = check_required_csv(dest)
            if missing:
                raise FetchError(f"{_rel(dest, root)} 손상: 필수 CSV 누락 {missing} (사용자 확인 필요)")
            if _source_commit(src_json) == commit:
                logger.info("이미 취득됨: %s", commit)
                return FetchResult(dest, commit, True, src_json, None)
            logger.info("SOURCE.json 재작성")
            atomic_write_json(src_json, build_source_meta(dest, commit=commit, repo_url=repo_url,
                                                          fetched_at=now(), root=root, git=git))
            return FetchResult(dest, commit, True, src_json, None)
        if not force:
            raise FetchError(f"{_rel(dest, root)} 이 다른 상태입니다(commit={head}, clean={clean}). "
                             f"재취득하려면 --force (이전 디렉터리는 worldcup.prev-<ts>로 보존)")

    tmp = paths.raw / f".worldcup.tmp-{os.getpid()}"
    if tmp.exists():
        raise FetchError(f"이전 실패 잔해가 있습니다: {tmp} (확인 후 삭제하세요)")
    previous_dir: Path | None = None
    if dest.exists():
        previous_dir = paths.raw / f"worldcup.prev-{now().astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"
        if previous_dir.exists():
            raise FetchError(f"보존 경로가 이미 있습니다: {previous_dir}")
    paths.raw.mkdir(parents=True, exist_ok=True)
    try:
        checkout_commit(repo_url, commit, tmp, git)
        missing = check_required_csv(tmp)
        if missing:
            raise FetchError(f"필수 CSV 누락: {', '.join(missing)}")
        if previous_dir is not None:
            dest.rename(previous_dir)
        tmp.rename(dest)
    except BaseException:
        if tmp.exists():
            shutil.rmtree(tmp)
        raise
    atomic_write_json(src_json, build_source_meta(dest, commit=commit, repo_url=repo_url,
                                                  fetched_at=now(), root=root, git=git))
    write_run_meta(paths.raw, collect_run_meta(command="fetch-data",
                                               extra={"commit": commit, "repo_url": repo_url}),
                   filename="SOURCE.run_meta.json")
    logger.info("취득 완료: %s", commit)
    return FetchResult(dest, commit, False, src_json, previous_dir)


def register(subparsers) -> None:
    parser = subparsers.add_parser("fetch-data", help="Fjelstul World Cup Database 지정 커밋 취득")
    parser.add_argument("--commit", default=DEFAULT_COMMIT, help="40자 커밋 SHA (기본: 고정 커밋)")
    parser.add_argument("--force", action="store_true",
                        help="다른 상태의 data/raw/worldcup 을 worldcup.prev-<ts> 로 보존하고 재취득")
    parser.set_defaults(func=run)


def run(args) -> int:
    paths = get_paths()
    result = fetch_fjelstul(commit=args.commit, paths=paths, force=args.force)
    if result.skipped:
        print(f"이미 취득됨: {result.commit}")
    else:
        print(f"취득 완료: {result.commit} → {_rel(result.repo_dir, paths.root)}")
    if result.previous_dir is not None:
        print(f"이전 체크아웃 보존: {_rel(result.previous_dir, paths.root)}")
    print(f"SOURCE.json: {_rel(result.source_json, paths.root)}")
    return 0
