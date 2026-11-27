"""GPU 배타 락(flock). 프로세스가 죽으면 OS가 해제하므로 stale 락이 남지 않는다(arch 4장)."""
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


class GpuLockError(RuntimeError):
    exit_code = 3

    def __init__(self, path: Path, owner: dict | None) -> None:
        self.path = path
        self.owner = owner
        if owner is None:
            message = f"GPU 사용 중: 소유자 정보 없음 ({path})"
        else:
            message = (f"GPU 사용 중: {owner.get('owner')} (PID {owner.get('pid')}, "
                       f"시작 {owner.get('started_at')}) — 해당 프로세스를 종료한 뒤 다시 실행하세요")
        super().__init__(message)


def _read_owner(fd: int) -> dict | None:
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        chunks = []
        while chunk := os.read(fd, 65536):
            chunks.append(chunk)
        owner = json.loads(b"".join(chunks).decode("utf-8"))
    except (OSError, ValueError):
        return None
    return owner if isinstance(owner, dict) else None


class GpuLock:
    def __init__(self, path: Path, owner: str, fd: int) -> None:
        self.path = path
        self.owner = owner
        self._fd: int | None = fd

    def release(self) -> None:
        """멱등. flock 해제 + fd close. 락 파일은 삭제하지 않는다."""
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def acquire_gpu_lock(owner: str, *, lock_path: Path | None = None) -> GpuLock:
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


@contextmanager
def gpu_lock(owner: str, *, lock_path: Path | None = None) -> Iterator[GpuLock]:
    lock = acquire_gpu_lock(owner, lock_path=lock_path)
    try:
        yield lock
    finally:
        lock.release()
