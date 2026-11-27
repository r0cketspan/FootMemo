# -*- coding: utf-8 -*-
"""앱 DB 엔진·세션 팩토리 — 메인 API·CLI·비용 원장(llm.cost)이 앱 DB 에 접근할 때 쓴다(FR-37, A9).

원칙: DB URL 만 바꾸면 SQLite → MariaDB 로 이전 가능해야 한다(NFR-15). SQLite 일 때만 드라이버
설정(외래키 강제·트랜잭션 레시피·busy timeout)을 추가한다. session_scope 는 예외 시 rollback 후 재발생.
sqlalchemy 만 의존(03 spec 3장).
"""
from __future__ import annotations

import functools
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from footmemo.common.config import get_settings


# ─────────────────────────────────────────────
# 앱 DB 엔진 생성
# - url 미지정 → Settings.app_db_url
# - 비-sqlite 는 기본 create_engine 그대로 (NFR-15)
# - sqlite: 부모 디렉터리 생성(test S4), check_same_thread=False(FastAPI 스레드풀), busy timeout
# - sqlite_immediate=True → BEGIN IMMEDIATE — 04 비용 원장 '확인+예약' 직렬화 (test S3)
# ─────────────────────────────────────────────
def make_engine(url: str | None = None, *, echo: bool = False,
                sqlite_immediate: bool = False, sqlite_busy_timeout_s: float = 30.0) -> Engine:
    """DB URL 로 엔진을 만들고, SQLite 면 외래키·트랜잭션 이벤트를 건다.

    pysqlite 기본 동작(자동 BEGIN 지연)은 잠금 시점이 늦어 예약 경합을 막지 못하므로
    SQLAlchemy 문서의 트랜잭션 레시피로 BEGIN 시점을 직접 제어한다.
    """
    if url is None:
        url = get_settings().app_db_url
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite":
        return create_engine(url, echo=echo)

    database = parsed.database
    if database and database != ":memory:" and not database.startswith("file:"):
        Path(database).parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(url, echo=echo, connect_args={
        "check_same_thread": False, "timeout": sqlite_busy_timeout_s})

    # pysqlite 트랜잭션 레시피: 드라이버 자동 BEGIN 을 끄고 SQLAlchemy begin 시점에 직접 BEGIN.
    # ─────────────────────────────────────────────
    # 연결 시 SQLite 설정
    # - 드라이버 자동 BEGIN 비활성(isolation_level=None)
    # - 외래키 강제 ON (test S5, U6)
    # ─────────────────────────────────────────────
    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, connection_record):
        """새 DBAPI 연결마다 자동 BEGIN 을 끄고 외래키 강제를 켠다."""
        dbapi_conn.isolation_level = None
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # ─────────────────────────────────────────────
    # 트랜잭션 시작 시 BEGIN 발행
    # - sqlite_immediate 면 즉시 쓰기 잠금 획득
    # ─────────────────────────────────────────────
    @event.listens_for(engine, "begin")
    def _on_begin(conn):
        """SQLAlchemy begin 시점에 BEGIN(또는 BEGIN IMMEDIATE)을 직접 실행한다."""
        conn.exec_driver_sql("BEGIN IMMEDIATE" if sqlite_immediate else "BEGIN")

    return engine


# ─────────────────────────────────────────────
# 세션 팩토리 생성
# - expire_on_commit=False — commit 후에도 객체 속성 접근 가능 (03 spec 3장)
# ─────────────────────────────────────────────
def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    """엔진에 바인딩된 sessionmaker 를 만든다."""
    return sessionmaker(bind=engine, expire_on_commit=False)


# ─────────────────────────────────────────────
# 프로세스 단위 기본 엔진
# - lru_cache — 설정 기준 엔진 1개 재사용
# ─────────────────────────────────────────────
@functools.lru_cache(maxsize=1)
def get_engine() -> Engine:
    """Settings.app_db_url 기준 엔진을 캐시해 반환한다."""
    return make_engine(get_settings().app_db_url)


# ─────────────────────────────────────────────
# 프로세스 단위 기본 세션 팩토리
# - lru_cache
# ─────────────────────────────────────────────
@functools.lru_cache(maxsize=1)
def get_sessionmaker() -> sessionmaker[Session]:
    """기본 엔진에 바인딩된 sessionmaker 를 캐시해 반환한다."""
    return make_session_factory(get_engine())


# ─────────────────────────────────────────────
# 트랜잭션 범위 세션
# - 정상 종료 → commit, 예외(BaseException 포함) → rollback 후 재발생, 항상 close (test S1, S2)
# ─────────────────────────────────────────────
@contextmanager
def session_scope(factory: sessionmaker[Session] | None = None) -> Iterator[Session]:
    """with 블록 단위로 세션을 열고 commit/rollback 을 처리한다."""
    session = (factory or get_sessionmaker())()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
