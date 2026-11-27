"""원자적 파일 쓰기, JSONL 읽기/추가, sha256."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, Callable

logger = logging.getLogger(__name__)


class JsonlDecodeError(ValueError):
    def __init__(self, path: Path, lineno: int, reason: str = "") -> None:
        self.path = Path(path)
        self.lineno = lineno
        super().__init__(f"JSONL 파싱 실패: {self.path}:{lineno}" + (f": {reason}" if reason else ""))


def _remove_quietly(path: str | Path) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _atomic_write(path: Path, write: Callable[[IO[bytes]], Any]) -> Any:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            result = write(f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        _remove_quietly(tmp)
        raise
    return result


def atomic_write_bytes(path: Path, data: bytes) -> None:
    _atomic_write(path, lambda f: f.write(data))


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    _atomic_write(path, lambda f: f.write(text.encode(encoding)))


def atomic_write_json(path: Path, obj: Any, *, indent: int = 2, sort_keys: bool = False) -> None:
    def write(f: IO[bytes]) -> None:
        text = json.dumps(obj, ensure_ascii=False, indent=indent, sort_keys=sort_keys) + "\n"
        f.write(text.encode("utf-8"))

    _atomic_write(path, write)


def atomic_write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> int:
    def write(f: IO[bytes]) -> int:
        count = 0
        for row in rows:
            f.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
            count += 1
        return count

    return _atomic_write(path, write)


@contextmanager
def atomic_path(path: Path) -> Iterator[Path]:
    """같은 디렉터리의 임시 경로(파일 미생성)를 yield 하고, 정상 종료 시 path 로 교체한다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    os.close(fd)
    tmp = Path(tmp_name)
    tmp.unlink()
    try:
        yield tmp
        os.replace(tmp, path)
    except BaseException:
        _remove_quietly(tmp)
        raise


def _repair_tail(path: Path) -> None:
    """마지막 바이트가 개행이 아니면 꼬리 조각을 보존(유효 JSON 객체)하거나 제거한다."""
    with open(path, "r+b") as f:
        size = f.seek(0, os.SEEK_END)
        if size == 0:
            return
        f.seek(size - 1)
        if f.read(1) == b"\n":
            return
        f.seek(0)
        content = f.read()
        start = content.rfind(b"\n") + 1
        fragment = content[start:]
        try:
            valid = isinstance(json.loads(fragment.decode("utf-8")), dict)
        except (UnicodeDecodeError, ValueError):
            valid = False
        if valid:
            f.seek(0, os.SEEK_END)
            f.write(b"\n")
        else:
            f.truncate(start)
            logger.warning("깨진 꼬리 %d바이트 제거: %s", len(fragment), path)
        f.flush()
        os.fsync(f.fileno())


def append_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> int:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        _repair_tail(path)
    count = 0
    with open(path, "ab") as f:
        for row in rows:
            f.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
            count += 1
        f.flush()
        os.fsync(f.fileno())
    return count


def iter_jsonl(path: Path, *, missing_ok: bool = False) -> Iterator[dict]:
    path = Path(path)
    try:
        f = open(path, encoding="utf-8")
    except FileNotFoundError:
        if missing_ok:
            return
        raise
    def parse(lineno: int, line: str, is_last: bool) -> dict | None:
        try:
            obj = json.loads(line)
        except ValueError as exc:
            if is_last:
                logger.warning("JSONL 마지막 줄 파싱 실패, 무시: %s:%d", path, lineno)
                return None
            raise JsonlDecodeError(path, lineno, str(exc)) from None
        if not isinstance(obj, dict):
            raise JsonlDecodeError(path, lineno, "JSON 객체가 아님")
        return obj

    with f:
        pending: tuple[int, str] | None = None  # 다음 비어 있지 않은 줄을 볼 때까지 보류(마지막 줄 판별)
        for lineno, line in enumerate(f, start=1):
            if not line.strip():
                continue
            if pending is not None:
                yield parse(*pending, is_last=False)
            pending = (lineno, line)
        if pending is not None:
            obj = parse(*pending, is_last=True)
            if obj is not None:
                yield obj


def read_jsonl(path: Path, *, missing_ok: bool = False) -> list[dict]:
    return list(iter_jsonl(path, missing_ok=missing_ok))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()
