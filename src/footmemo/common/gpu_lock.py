# -*- coding: utf-8 -*-
"""GPU 배타 락(flock) — Memory 서버·학습·평가 CLI 가 시작 시 잡는다(NFR-02, A2).

원칙: 프로세스가 죽으면 OS 가 락을 해제하므로 stale 락이 남지 않는다(arch 4장).
획득 전 락 파일을 truncate 하지 않는다(실패한 시도가 소유자 정보를 지우지 않게).
락 파일은 삭제하지 않는다. 실패는 GpuLockError(exit_code=3) 로 알리고 호출부가 즉시 종료한다.
"""
from __future__ import annotations

import fcntl
import json
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from footmemo.common.paths import get_paths
from footmemo.common.runmeta import utc_now_iso


# ─────────────────────────────────────────────
# GPU 사용 중 예외
# - exit_code=3 → cli.main 이 메시지 출력 후 종료
# - 소유자 정보를 못 읽으면 '소유자 정보 없음 (<경로>)' (test L9)
# ─────────────────────────────────────────────
class GpuLockError(RuntimeError):
    """다른 프로세스가 GPU 락을 보유 중일 때 발생한다.

    메시지에 소유 프로세스·PID 를 넣어 사용자가 무엇을 종료해야 할지 바로 알게 한다.
    """
    exit_code = 3

    # ─────────────────────────────────────────────
    # 소유자 정보로 메시지 구성
    # ─────────────────────────────────────────────
    def __init__(self, path: Path, owner: dict | None) -> None:
        """락 경로·소유자 정보로 메시지를 만든다."""
        self.path = path
        self.owner = owner
        if owner is None:
            message = f"GPU 사용 중: 소유자 정보 없음 ({path})"
        else:
            message = (f"GPU 사용 중: {owner.get('owner')} (PID {owner.get('pid')}, "
                       f"시작 {owner.get('started_at')}) — 해당 프로세스를 종료한 뒤 다시 실행하세요")
        super().__init__(message)


# ─────────────────────────────────────────────
# 락 파일 소유자 정보 읽기
# - 읽기·파싱 실패나 dict 아님 → None (예외 전파 안 함)
# ─────────────────────────────────────────────
def _read_owner(fd: int) -> dict | None:
    """락 파일 내용을 JSON 으로 읽는다. 실패하면 None."""
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        chunks = []
        while chunk := os.read(fd, 65536):
            chunks.append(chunk)
        owner = json.loads(b"".join(chunks).decode("utf-8"))
    except (OSError, ValueError):
        return None
    return owner if isinstance(owner, dict) else None


# ─────────────────────────────────────────────
# 획득한 GPU 락 핸들
# - fd 를 보유 — fd 가 닫히거나 프로세스가 끝나면 flock 해제
# ─────────────────────────────────────────────
class GpuLock:
    """획득한 락의 경로·소유자·fd 를 보유한다."""
    # ─────────────────────────────────────────────
    # 락 핸들 초기화
    # ─────────────────────────────────────────────
    def __init__(self, path: Path, owner: str, fd: int) -> None:
        """경로·소유자·fd 를 저장한다."""
        self.path = path
        self.owner = owner
        self._fd: int | None = fd

    # ─────────────────────────────────────────────
    # 락 해제
    # - 멱등 (test L5)
    # - 락 파일은 삭제하지 않는다 — 삭제-재생성 경합 방지
    # ─────────────────────────────────────────────
    def release(self) -> None:
        """멱등. flock 해제 + fd close. 락 파일은 삭제하지 않는다."""
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


# ─────────────────────────────────────────────
# GPU 락 획득
# - O_RDWR|O_CREAT 로 열고 truncate 금지 → flock(LOCK_EX|LOCK_NB) (test L8)
# - 실패 시 기존 내용을 읽어 GpuLockError, 성공 시 truncate 후 pid/owner/started_at/cmdline 기록
# - flock 은 open file description 단위 → 같은 프로세스 두 번째 획득도 실패 (test L2)
# ─────────────────────────────────────────────
def acquire_gpu_lock(owner: str, *, lock_path: Path | None = None) -> GpuLock:
    """GPU 배타 락을 획득해 GpuLock 을 반환한다.

    flock 은 파일 내용과 무관하므로 손상된 락 파일도 수동 복구가 필요 없다(02 spec 6장).
    """
    path = Path(lock_path) if lock_path is not None else get_paths().gpu_lock
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        info = _read_owner(fd)
        os.close(fd)
        raise GpuLockError(path, info) from None
    except BaseException:
        os.close(fd)
        raise
    try:
        info = {"pid": os.getpid(), "owner": owner, "started_at": utc_now_iso(),
                "cmdline": " ".join(sys.argv)}
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, json.dumps(info, ensure_ascii=False).encode("utf-8"))
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        raise
    return GpuLock(path, owner, fd)


# ─────────────────────────────────────────────
# GPU 락 context manager
# - 블록 종료 시 항상 release (test L7)
# ─────────────────────────────────────────────
@contextmanager
def gpu_lock(owner: str, *, lock_path: Path | None = None) -> Iterator[GpuLock]:
    """with 블록 동안 GPU 락을 보유한다."""
    lock = acquire_gpu_lock(owner, lock_path=lock_path)
    try:
        yield lock
    finally:
        lock.release()
