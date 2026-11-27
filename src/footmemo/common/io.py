# -*- coding: utf-8 -*-
"""원자적 파일 쓰기, JSONL 읽기/추가, sha256 — 산출물(리포트·metrics·분할 파일)을 쓰는 모든 모듈이 쓴다.

원칙: 원자적 쓰기는 같은 디렉터리 tmp → fsync → os.replace. 어떤 단계에서 실패해도 기존 파일은
변하지 않고 .tmp 잔여가 남지 않는다(arch 9장 공통 장치 b, A10).
JSONL 은 단일 작성자 전제. 깨진 마지막 줄은 쓰는 중인 파일로 보고 무시, 중간 줄 깨짐은 오류.
표준 라이브러리만 의존(02 spec 3.3).
"""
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


# ─────────────────────────────────────────────
# JSONL 파싱 오류 예외
# - path·lineno(1-based) 보유 — 사람이 바로 해당 줄을 찾게 (test I9, I11)
# ─────────────────────────────────────────────
class JsonlDecodeError(ValueError):
    """JSONL 줄 파싱 실패. 파일 경로와 줄 번호를 담는다."""
    # ─────────────────────────────────────────────
    # 오류 위치·사유 메시지 구성
    # ─────────────────────────────────────────────
    def __init__(self, path: Path, lineno: int, reason: str = "") -> None:
        """경로·줄 번호·사유로 메시지를 만든다."""
        self.path = Path(path)
        self.lineno = lineno
        super().__init__(f"JSONL 파싱 실패: {self.path}:{lineno}" + (f": {reason}" if reason else ""))


# ─────────────────────────────────────────────
# 파일 삭제 (없으면 무시)
# - 실패 경로 정리용 — 정리 단계에서 새 예외로 원래 예외를 가리지 않게
# ─────────────────────────────────────────────
def _remove_quietly(path: str | Path) -> None:
    """파일을 지우고, 이미 없으면 조용히 넘어간다."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


# ─────────────────────────────────────────────
# 원자적 쓰기 공통 골격
# - mkstemp(같은 디렉터리) → write → flush → fsync → os.replace (02 spec 3.3 규칙 2)
# - BaseException 포함 모든 실패 시 tmp 삭제 후 재발생 — 원본 불변 (test I2, I3)
# ─────────────────────────────────────────────
def _atomic_write(path: Path, write: Callable[[IO[bytes]], Any]) -> Any:
    """임시 파일에 쓴 뒤 rename 으로 교체한다. write 콜백의 반환값을 돌려준다.

    같은 디렉터리에 tmp 를 두어야 os.replace 가 같은 파일시스템 안에서 원자적이다.
    """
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


# ─────────────────────────────────────────────
# 바이트 원자적 쓰기
# ─────────────────────────────────────────────
def atomic_write_bytes(path: Path, data: bytes) -> None:
    """bytes 를 원자적으로 기록한다."""
    _atomic_write(path, lambda f: f.write(data))


# ─────────────────────────────────────────────
# 텍스트 원자적 쓰기
# ─────────────────────────────────────────────
def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """텍스트를 인코딩해 원자적으로 기록한다."""
    _atomic_write(path, lambda f: f.write(text.encode(encoding)))


# ─────────────────────────────────────────────
# JSON 원자적 쓰기
# - ensure_ascii=False — 한글 그대로 저장, 끝 개행 (test I4)
# - 직렬화도 tmp 쓰기 안에서 수행 → 직렬화 예외 시에도 원본 불변
# ─────────────────────────────────────────────
def atomic_write_json(path: Path, obj: Any, *, indent: int = 2, sort_keys: bool = False) -> None:
    """객체를 JSON 으로 원자적으로 기록한다."""
    # ─────────────────────────────────────────────
    # JSON 직렬화 콜백
    # ─────────────────────────────────────────────
    def write(f: IO[bytes]) -> None:
        """직렬화한 JSON 을 tmp 파일에 쓴다."""
        text = json.dumps(obj, ensure_ascii=False, indent=indent, sort_keys=sort_keys) + "\n"
        f.write(text.encode("utf-8"))

    _atomic_write(path, write)


# ─────────────────────────────────────────────
# JSONL 전체 원자적 쓰기
# - rows 순회 중 예외도 원본 불변 (test I2)
# - 반환 = 기록 행 수
# ─────────────────────────────────────────────
def atomic_write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> int:
    """행들을 JSONL 로 원자적으로 기록하고 행 수를 반환한다."""
    # ─────────────────────────────────────────────
    # JSONL 행 기록 콜백
    # ─────────────────────────────────────────────
    def write(f: IO[bytes]) -> int:
        """행을 한 줄씩 tmp 파일에 쓰고 개수를 센다."""
        count = 0
        for row in rows:
            f.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
            count += 1
        return count

    return _atomic_write(path, write)


# ─────────────────────────────────────────────
# 외부 도구용 원자적 경로
# - 파일 미생성 상태의 tmp 경로를 yield — sqlite3 등이 직접 파일을 만들 때 사용 (06)
# - 정상 종료 시 os.replace, 예외 시 tmp 삭제 후 재발생 (test I5, I6)
# ─────────────────────────────────────────────
@contextmanager
def atomic_path(path: Path) -> Iterator[Path]:
    """같은 디렉터리의 임시 경로(파일 미생성)를 yield 하고, 정상 종료 시 path 로 교체한다.

    mkstemp 로 고유 이름만 확보하고 파일은 지운다 — 외부 도구가 '새 파일'로 만들게 하기 위함.
    """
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


# ─────────────────────────────────────────────
# JSONL 꼬리 복구
# - 마지막 바이트가 개행이 아닐 때만 동작
# - 꼬리 조각이 유효 JSON 객체면 개행만 덧붙여 보존, 아니면 truncate + warning (test I12, I13)
# - 유효 레코드는 잃지 않는다 (02 spec 6장)
# ─────────────────────────────────────────────
def _repair_tail(path: Path) -> None:
    """마지막 바이트가 개행이 아니면 꼬리 조각을 보존(유효 JSON 객체)하거나 제거한다.

    중단된 append 의 잔해 뒤에 새 행을 이어 쓰면 두 행이 한 줄로 붙어 파일 전체가 깨지므로
    추가 전에 정리한다.
    """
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


# ─────────────────────────────────────────────
# JSONL 추가 쓰기
# - 추가 전 _repair_tail 로 꼬리 정리, 모든 행 쓴 뒤 flush+fsync
# - 단일 작성자 전제 (동시 append 잠금 없음)
# ─────────────────────────────────────────────
def append_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> int:
    """행들을 JSONL 끝에 추가하고 추가한 행 수를 반환한다."""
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


# ─────────────────────────────────────────────
# JSONL 순회 읽기
# - 빈 줄 skip, 마지막 비어 있지 않은 줄 파싱 실패만 무시+warning (쓰는 중인 metrics.jsonl 대응)
# - 그 외 파싱 실패·비객체 줄 → JsonlDecodeError(lineno)
# - missing_ok=False 면 FileNotFoundError, True 면 빈 반복 (test I14)
# ─────────────────────────────────────────────
def iter_jsonl(path: Path, *, missing_ok: bool = False) -> Iterator[dict]:
    """JSONL 을 dict 단위로 순회한다.

    마지막 줄 판별을 위해 한 줄씩 보류(pending)했다가 다음 줄을 본 뒤 yield 한다.
    """
    path = Path(path)
    try:
        f = open(path, encoding="utf-8")
    except FileNotFoundError:
        if missing_ok:
            return
        raise
    # ─────────────────────────────────────────────
    # 한 줄 파싱
    # - is_last=True 일 때만 실패를 무시(None 반환)
    # ─────────────────────────────────────────────
    def parse(lineno: int, line: str, is_last: bool) -> dict | None:
        """한 줄을 dict 로 파싱한다. 마지막 줄 실패는 None."""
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


# ─────────────────────────────────────────────
# JSONL 전체 읽기
# ─────────────────────────────────────────────
def read_jsonl(path: Path, *, missing_ok: bool = False) -> list[dict]:
    """iter_jsonl 결과를 리스트로 반환한다."""
    return list(iter_jsonl(path, missing_ok=missing_ok))


# ─────────────────────────────────────────────
# 파일 sha256
# - 1 MiB 청크 — 큰 파일(canonical.sqlite 등)도 메모리 일정
# - 소문자 hex (test I15)
# ─────────────────────────────────────────────
def file_sha256(path: Path) -> str:
    """파일의 sha256 hex 를 계산한다."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()
