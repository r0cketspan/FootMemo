# -*- coding: utf-8 -*-
"""03-db-schema 단위테스트: 앱 DB 모델·마이그레이션·세션·백업 스크립트.

원칙: 모든 DB 는 tmp_path SQLite — 실제 data/app/app.db 를 건드리지 않는다(마이그레이션 실행은 사용자 승인 대상).
케이스 ID 는 docs/harness/tasks/03-db-schema/test.md 기준.
"""
from __future__ import annotations

import ast
import os
import sqlite3
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.dialects import mysql
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError, OperationalError, StatementError
from sqlalchemy.schema import CreateTable

from footmemo.db import models
from footmemo.db.models import (AdminSession, AdminUser, ApiUsage, Base, ChatLog, ChatTraceStep,
                                Feedback, Verification)
from footmemo.db.session import make_engine, make_session_factory, session_scope

TABLES = {"admin_users", "admin_sessions", "chat_logs", "chat_trace_steps", "verifications",
          "feedback", "api_usage"}
REPO_ROOT = Path(__file__).resolve().parents[1]
VENV_PY = REPO_ROOT / ".venv" / "bin" / "python"
BACKUP_SH = REPO_ROOT / "scripts" / "backup_app_db.sh"
needs_venv = pytest.mark.skipif(not VENV_PY.exists(), reason=".venv/bin/python 없음")


# ─────────────────────────────────────────────
# Alembic 설정 생성
# - db_url 은 cfg.attributes 로 전달 — env·Settings 보다 우선 (test G6)
# ─────────────────────────────────────────────
def make_cfg(db_url: str) -> Config:
    """저장소 alembic.ini·migrations 기준 Config 에 테스트 DB URL 을 넣는다."""
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["db_url"] = db_url
    return cfg


# ─────────────────────────────────────────────
# tmp SQLite URL
# ─────────────────────────────────────────────
@pytest.fixture
def db_url(tmp_path) -> str:
    """테스트별 tmp SQLite URL."""
    return f"sqlite:///{tmp_path}/t.db"


# ─────────────────────────────────────────────
# 테스트 DB Alembic 설정
# ─────────────────────────────────────────────
@pytest.fixture
def alembic_cfg(db_url) -> Config:
    """db_url 을 쓰는 Alembic Config."""
    return make_cfg(db_url)


# ─────────────────────────────────────────────
# 마이그레이션 완료 엔진
# - upgrade head 후 yield, 종료 시 dispose
# ─────────────────────────────────────────────
@pytest.fixture
def engine(db_url, alembic_cfg):
    """head 까지 마이그레이션한 tmp DB 엔진."""
    eng = make_engine(db_url)
    command.upgrade(alembic_cfg, "head")
    yield eng
    eng.dispose()


# ─────────────────────────────────────────────
# 세션 팩토리
# ─────────────────────────────────────────────
@pytest.fixture
def factory(engine):
    """engine 에 바인딩된 sessionmaker."""
    return make_session_factory(engine)


# ─────────────────────────────────────────────
# 세션
# ─────────────────────────────────────────────
@pytest.fixture
def session(factory):
    """테스트용 세션. 종료 시 close."""
    s = factory()
    yield s
    s.close()


# ─────────────────────────────────────────────
# 모델 ↔ DB 스키마 차이
# ─────────────────────────────────────────────
def _diff(engine) -> list:
    """compare_metadata 결과(차이 목록)를 반환한다."""
    with engine.connect() as conn:
        return compare_metadata(MigrationContext.configure(conn), Base.metadata)


# ─────────────────────────────────────────────
# 테이블 이름 집합
# ─────────────────────────────────────────────
def _tables(engine) -> set[str]:
    """DB 의 테이블 이름 집합을 반환한다."""
    return set(inspect(engine).get_table_names())


# ─────────────────────────────────────────────
# ChatLog 1건 생성
# - flush 로 id 확보
# ─────────────────────────────────────────────
def _chat(session, **kw) -> ChatLog:
    """기본 ChatLog 를 추가하고 반환한다."""
    log = ChatLog(question="q", status="answered", **kw)
    session.add(log)
    session.flush()
    return log


# ---------------------------------------------------------------- 마이그레이션

# ─────────────────────────────────────────────
# upgrade head
# - 03 test.md G1
# ─────────────────────────────────────────────
def test_g1_upgrade_head(engine):
    """head 마이그레이션 후 외래키 강제가 켜져 있다."""
    assert _tables(engine) >= TABLES | {"alembic_version"}
    with engine.connect() as conn:
        assert conn.execute(text("select version_num from alembic_version")).scalar_one() == "0001"


# ─────────────────────────────────────────────
# 모델·마이그레이션 일치
# - 03 test.md G2
# ─────────────────────────────────────────────
def test_g2_metadata_matches(engine):
    """마이그레이션 결과와 ORM 메타데이터 차이가 없다."""
    assert _diff(engine) == []


# ─────────────────────────────────────────────
# downgrade base
# - 03 test.md G3
# ─────────────────────────────────────────────
def test_g3_downgrade_base(engine, alembic_cfg):
    """base 로 내리면 7개 테이블이 사라진다."""
    command.downgrade(alembic_cfg, "base")
    engine.dispose()
    assert not (_tables(engine) & TABLES)


# ─────────────────────────────────────────────
# upgrade·downgrade 왕복
# - 03 test.md G4
# ─────────────────────────────────────────────
def test_g4_roundtrip(engine, alembic_cfg):
    """왕복 후에도 모델과 일치한다."""
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")
    engine.dispose()
    assert _diff(engine) == []


# ─────────────────────────────────────────────
# upgrade 멱등
# - 03 test.md G5
# ─────────────────────────────────────────────
def test_g5_idempotent(engine, alembic_cfg):
    """upgrade 를 두 번 해도 예외가 없다."""
    command.upgrade(alembic_cfg, "head")
    assert _tables(engine) >= TABLES


# ─────────────────────────────────────────────
# URL 우선순위
# - 03 test.md G6
# ─────────────────────────────────────────────
def test_g6_url_priority(engine, isolated_root):
    """cfg.attributes db_url 이 기본 app.db 보다 우선한다."""
    assert not (isolated_root / "data" / "app" / "app.db").exists()
    assert not (isolated_root / "data").exists()


# ---------------------------------------------------------------- 제약·타입

# ─────────────────────────────────────────────
# verifications unique
# - 03 test.md U1
# ─────────────────────────────────────────────
def test_u1_verification_unique(session):
    """채팅당 검증 2건은 IntegrityError."""
    log = _chat(session)
    session.add_all([Verification(chat_log_id=log.id), Verification(chat_log_id=log.id)])
    with pytest.raises(IntegrityError):
        session.commit()


# ─────────────────────────────────────────────
# feedback unique
# - 03 test.md U2
# ─────────────────────────────────────────────
def test_u2_feedback_unique(session):
    """채팅당 피드백 2건은 IntegrityError."""
    log = _chat(session)
    session.add_all([Feedback(chat_log_id=log.id, rating="up"),
                     Feedback(chat_log_id=log.id, rating="down")])
    with pytest.raises(IntegrityError):
        session.commit()


# ─────────────────────────────────────────────
# admin username unique
# - 03 test.md U3
# ─────────────────────────────────────────────
def test_u3_username_unique(session):
    """같은 관리자 이름은 IntegrityError."""
    session.add_all([AdminUser(username="admin", password_hash="h1"),
                     AdminUser(username="admin", password_hash="h2")])
    with pytest.raises(IntegrityError):
        session.commit()


# ─────────────────────────────────────────────
# token_hash unique
# - 03 test.md U4
# ─────────────────────────────────────────────
def test_u4_token_hash_unique(session):
    """같은 세션 토큰 해시는 IntegrityError."""
    user = AdminUser(username="admin", password_hash="h")
    session.add(user)
    session.flush()
    exp = datetime(2030, 1, 1, tzinfo=timezone.utc)
    session.add_all([AdminSession(token_hash="a" * 64, admin_user_id=user.id, expires_at=exp),
                     AdminSession(token_hash="a" * 64, admin_user_id=user.id, expires_at=exp)])
    with pytest.raises(IntegrityError):
        session.commit()


# ─────────────────────────────────────────────
# trace step unique
# - 03 test.md U5
# ─────────────────────────────────────────────
def test_u5_trace_step_unique(session):
    """같은 채팅의 같은 step_no 는 IntegrityError."""
    log = _chat(session)
    session.add_all([ChatTraceStep(chat_log_id=log.id, step_no=1, kind="final"),
                     ChatTraceStep(chat_log_id=log.id, step_no=1, kind="final")])
    with pytest.raises(IntegrityError):
        session.commit()


# ─────────────────────────────────────────────
# FK 강제
# - 03 test.md U6
# ─────────────────────────────────────────────
def test_u6_fk_enforced(session):
    """없는 chat_log_id 참조는 IntegrityError."""
    session.add(ChatTraceStep(chat_log_id=999, step_no=1, kind="final"))
    with pytest.raises(IntegrityError):
        session.commit()


# ─────────────────────────────────────────────
# cascade 삭제
# - 03 test.md U7
# ─────────────────────────────────────────────
def test_u7_cascade(session, factory):
    """채팅 삭제 시 trace·검증·피드백이 함께 삭제된다."""
    log = _chat(session)
    session.add_all([ChatTraceStep(chat_log_id=log.id, step_no=1, kind="entity_plan"),
                     ChatTraceStep(chat_log_id=log.id, step_no=2, kind="final"),
                     Verification(chat_log_id=log.id),
                     Feedback(chat_log_id=log.id, rating="up")])
    session.commit()
    session.delete(log)
    session.commit()
    with factory() as s2:
        for model in (ChatLog, ChatTraceStep, Verification, Feedback):
            assert s2.scalars(select(model)).all() == []


# ─────────────────────────────────────────────
# 관리자 삭제 SET NULL
# - 03 test.md U8
# ─────────────────────────────────────────────
def test_u8_set_null(session, factory):
    """관리자 삭제 시 검증은 남고 admin_user_id 만 NULL."""
    user = AdminUser(username="admin", password_hash="h")
    log = _chat(session)
    session.add(user)
    session.flush()
    session.add_all([Verification(chat_log_id=log.id, admin_user_id=user.id),
                     AdminSession(token_hash="b" * 64, admin_user_id=user.id,
                                  expires_at=datetime(2030, 1, 1, tzinfo=timezone.utc))])
    session.commit()
    session.delete(user)
    session.commit()
    with factory() as s2:
        ver = s2.scalars(select(Verification)).one()
        assert ver.admin_user_id is None
        assert s2.scalars(select(AdminSession)).all() == []


# ─────────────────────────────────────────────
# JSON 왕복
# - 03 test.md J1
# ─────────────────────────────────────────────
def test_j1_json_roundtrip(session, factory):
    """JSON 컬럼 값(한글 포함)이 그대로 복원된다."""
    payload = {"entities": [{"name": "Lionel Messi", "matched": False}], "메모": "한글", "n": 1.5}
    log = _chat(session)
    session.add(ChatTraceStep(chat_log_id=log.id, step_no=1, kind="entity_snap", payload=payload))
    session.commit()
    with factory() as s2:
        assert s2.scalars(select(ChatTraceStep)).one().payload == payload


# ─────────────────────────────────────────────
# evidence null
# - 03 test.md J2
# ─────────────────────────────────────────────
def test_j2_evidence_null(session, factory):
    """evidence None 은 None 그대로."""
    log = _chat(session)
    session.add(Verification(chat_log_id=log.id, evidence=None))
    session.commit()
    with factory() as s2:
        assert s2.scalars(select(Verification)).one().evidence is None


# ─────────────────────────────────────────────
# UTC 변환
# - 03 test.md T1
# ─────────────────────────────────────────────
def test_t1_utc_conversion(session, factory):
    """KST aware 값이 UTC aware 로 복원된다."""
    _chat(session, created_at=datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("Asia/Seoul")))
    session.commit()
    with factory() as s2:
        loaded = s2.scalars(select(ChatLog)).one().created_at
    assert loaded == datetime(2026, 11, 28, 0, 0, tzinfo=timezone.utc)
    assert loaded.tzinfo is not None
    assert loaded.utcoffset() == timedelta(0)


# ─────────────────────────────────────────────
# naive 거부
# - 03 test.md T2
# ─────────────────────────────────────────────
def test_t2_naive_rejected(session):
    """naive datetime 은 flush 시 ValueError."""
    session.add(ChatLog(question="q", status="answered", created_at=datetime(2026, 1, 1)))
    with pytest.raises((ValueError, StatementError)) as excinfo:
        session.flush()
    err = excinfo.value
    assert isinstance(err, ValueError) or isinstance(err.orig, ValueError)


# ─────────────────────────────────────────────
# 컬럼 기본값
# - 03 test.md T3
# ─────────────────────────────────────────────
def test_t3_defaults(session, factory):
    """created_at·answer·수치 컬럼 기본값이 채워진다."""
    _chat(session)
    session.commit()
    with factory() as s2:
        log = s2.scalars(select(ChatLog)).one()
    assert log.created_at.tzinfo is not None and log.created_at.utcoffset() == timedelta(0)
    assert log.answer == ""
    assert (log.latency_ms, log.memory_calls, log.iterations,
            log.input_tokens, log.output_tokens, log.cost_usd) == (0, 0, 0, 0, 0, 0.0)


# ─────────────────────────────────────────────
# updated_at 갱신
# - 03 test.md T4
# ─────────────────────────────────────────────
def test_t4_updated_at(session, factory, monkeypatch):
    """수정 시 updated_at 만 증가한다."""
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    t1 = t0 + timedelta(hours=1)
    monkeypatch.setattr(models, "utcnow", lambda: t0)
    log = _chat(session)
    fb = Feedback(chat_log_id=log.id, rating="up")
    session.add(fb)
    session.commit()
    monkeypatch.setattr(models, "utcnow", lambda: t1)
    fb.rating = "down"
    session.commit()
    with factory() as s2:
        loaded = s2.scalars(select(Feedback)).one()
    assert loaded.created_at == t0
    assert loaded.updated_at == t1


# ---------------------------------------------------------------- 이식성(NFR-15)

# ─────────────────────────────────────────────
# MariaDB DDL 컴파일
# - 03 test.md D1
# ─────────────────────────────────────────────
def test_d1_mariadb_ddl_compiles():
    """모든 테이블 DDL 이 MySQL 방언으로 컴파일된다(NFR-15)."""
    dialect = mysql.dialect()
    for table in Base.metadata.sorted_tables:
        assert str(CreateTable(table).compile(dialect=dialect))


# ─────────────────────────────────────────────
# DB 전용 구문 미사용
# - 03 test.md D2
# ─────────────────────────────────────────────
def test_d2_no_sqlite_specific_syntax():
    """models.py·migrations 에 금지 문자열이 없다."""
    files = [REPO_ROOT / "src/footmemo/db/models.py", *sorted((REPO_ROOT / "migrations").rglob("*.py"))]
    banned = ["PRAGMA", "AUTOINCREMENT", "sqlite_", "INSERT OR", "datetime('now')",
              "dialects.sqlite", "op.execute("]
    for path in files:
        content = path.read_text(encoding="utf-8")
        for word in banned:
            assert word not in content, f"{path}: {word}"


# ─────────────────────────────────────────────
# 마이그레이션 footmemo 미참조
# - 03 test.md D3
# ─────────────────────────────────────────────
def test_d3_migration_does_not_import_footmemo():
    """초기 마이그레이션이 footmemo 를 import 하지 않는다."""
    tree = ast.parse((REPO_ROOT / "migrations/versions/0001_initial.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(a.name.split(".")[0] == "footmemo" for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] != "footmemo"


# ─────────────────────────────────────────────
# 값 상수
# - 03 test.md D4
# ─────────────────────────────────────────────
def test_d4_constants():
    """검증 라벨 등 값 상수가 계약과 같다."""
    assert models.VERIFICATION_LABELS == ("correct", "incorrect", "unsupported", "partial")
    assert set(models.VERIFICATION_LABELS_KO) == set(models.VERIFICATION_LABELS)
    assert models.USAGE_PURPOSES == ("qa_gen", "verify", "eval", "executive")
    assert models.UNCERTAIN_REASONS == ("memory_unavailable", "timeout", "iteration_limit",
                                        "cost_cap", "openai_error", "executive_parse_error")


# ---------------------------------------------------------------- 세션

# ─────────────────────────────────────────────
# session_scope commit
# - 03 test.md S1
# ─────────────────────────────────────────────
def test_s1_session_scope_commit(factory):
    """블록 정상 종료 시 커밋된다."""
    with session_scope(factory) as s:
        s.add(AdminUser(username="u1", password_hash="h"))
    with factory() as s2:
        assert s2.scalars(select(AdminUser.username)).all() == ["u1"]


# ─────────────────────────────────────────────
# session_scope rollback
# - 03 test.md S2
# ─────────────────────────────────────────────
def test_s2_session_scope_rollback(factory):
    """블록 예외 시 롤백되고 예외가 전파된다."""
    with pytest.raises(RuntimeError):
        with session_scope(factory) as s:
            s.add(AdminUser(username="u1", password_hash="h"))
            s.flush()
            raise RuntimeError("boom")
    with factory() as s2:
        assert s2.scalars(select(AdminUser)).all() == []


# ─────────────────────────────────────────────
# IMMEDIATE 직렬화
# - 03 test.md S3
# ─────────────────────────────────────────────
def test_s3_immediate_serializes(engine, db_url):
    """한쪽이 쓰기 잠금을 잡으면 다른 쪽 BEGIN 이 잠금 오류."""
    eng_a = make_engine(db_url, sqlite_immediate=True)
    eng_b = make_engine(db_url, sqlite_immediate=True, sqlite_busy_timeout_s=0.2)
    conn = eng_a.connect()
    trans = conn.begin()
    try:
        with pytest.raises(OperationalError, match="database is locked"):
            with eng_b.begin() as conn_b:
                conn_b.execute(text("select 1"))
    finally:
        trans.rollback()
        conn.close()
        eng_a.dispose()
        eng_b.dispose()


# ─────────────────────────────────────────────
# 부모 디렉터리 생성
# - 03 test.md S4
# ─────────────────────────────────────────────
def test_s4_creates_parent_dir(tmp_path):
    """SQLite 파일 부모 디렉터리를 만든다."""
    eng = make_engine("sqlite:///" + str(tmp_path / "a/b/c.db"))
    with eng.connect():
        pass
    eng.dispose()
    assert (tmp_path / "a" / "b").is_dir()


# ─────────────────────────────────────────────
# 외래키 pragma
# - 03 test.md S5
# ─────────────────────────────────────────────
def test_s5_foreign_keys_pragma(engine):
    """연결마다 외래키 강제가 켜진다."""
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


# ---------------------------------------------------------------- 백업 스크립트

# ─────────────────────────────────────────────
# 백업 스크립트 실행
# - env_extra 로 FOOTMEMO_ROOT 등 격리
# ─────────────────────────────────────────────
def _run_backup(env_extra: dict[str, str]) -> subprocess.CompletedProcess:
    """backup_app_db.sh 를 bash 로 실행한다."""
    env = {**os.environ, **env_extra}
    return subprocess.run(["bash", str(BACKUP_SH)], env=env, capture_output=True, text=True,
                          timeout=60)


# ─────────────────────────────────────────────
# 백업 스크립트 문법
# - 03 test.md B1
# ─────────────────────────────────────────────
def test_b1_syntax():
    """bash -n 검사가 통과한다."""
    assert subprocess.run(["bash", "-n", str(BACKUP_SH)]).returncode == 0


# ─────────────────────────────────────────────
# DB 없음
# - 03 test.md B2
# ─────────────────────────────────────────────
@needs_venv
def test_b2_no_db(isolated_root):
    """DB 파일이 없으면 안내 후 rc 0."""
    result = _run_backup({"FOOTMEMO_ROOT": str(isolated_root)})
    assert result.returncode == 0, result.stderr
    assert "백업할 DB 없음" in result.stdout
    assert not (isolated_root / "data").exists()


# ─────────────────────────────────────────────
# 백업 생성
# - 03 test.md B3
# ─────────────────────────────────────────────
@needs_venv
def test_b3_backup_created(isolated_root):
    """backups/ 에 테이블 7개를 가진 사본이 생긴다."""
    db_path = isolated_root / "data" / "app" / "app.db"
    command.upgrade(make_cfg(f"sqlite:///{db_path}"), "head")
    result = _run_backup({"FOOTMEMO_ROOT": str(isolated_root)})
    assert result.returncode == 0, result.stderr
    backups = list((isolated_root / "data" / "app" / "backups").glob("app.*.db"))
    assert len(backups) == 1
    assert result.stdout.strip() == str(backups[0])
    conn = sqlite3.connect(backups[0])
    try:
        names = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}
    finally:
        conn.close()
    assert names >= TABLES


# ─────────────────────────────────────────────
# 기존 백업 보존
# - 03 test.md B3 변형 (덮어쓰기 금지)
# ─────────────────────────────────────────────
@needs_venv
def test_b3b_existing_backup_kept(isolated_root, tmp_path):
    """대상 이미 존재 → exit 1, 기존 백업 보존. date 를 고정하는 가짜 date 를 PATH 앞에 둔다."""
    db_path = isolated_root / "data" / "app" / "app.db"
    command.upgrade(make_cfg(f"sqlite:///{db_path}"), "head")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "date").write_text("#!/bin/sh\necho 20260101T000000Z\n")
    (fake_bin / "date").chmod(0o755)
    existing = isolated_root / "data" / "app" / "backups" / "app.20260101T000000Z.db"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"keep")
    result = _run_backup({"FOOTMEMO_ROOT": str(isolated_root),
                          "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}"})
    assert result.returncode == 1
    assert existing.read_bytes() == b"keep"


# ─────────────────────────────────────────────
# 비-sqlite URL
# - 03 test.md B4
# ─────────────────────────────────────────────
@needs_venv
def test_b4_non_sqlite(isolated_root):
    """sqlite 가 아니면 'sqlite 전용' 으로 rc 1."""
    result = _run_backup({"FOOTMEMO_ROOT": str(isolated_root),
                          "FOOTMEMO_APP_DB_URL": "mysql+pymysql://u@h/d"})
    assert result.returncode == 1
    assert "sqlite 전용" in result.stdout + result.stderr
