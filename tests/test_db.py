"""03-db-schema: 앱 DB 모델·마이그레이션·세션·백업 스크립트. 모든 DB 는 tmp_path SQLite."""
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


def make_cfg(db_url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["db_url"] = db_url
    return cfg


@pytest.fixture
def db_url(tmp_path) -> str:
    return f"sqlite:///{tmp_path}/t.db"


@pytest.fixture
def alembic_cfg(db_url) -> Config:
    return make_cfg(db_url)


@pytest.fixture
def engine(db_url, alembic_cfg):
    eng = make_engine(db_url)
    command.upgrade(alembic_cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture
def factory(engine):
    return make_session_factory(engine)


@pytest.fixture
def session(factory):
    s = factory()
    yield s
    s.close()


def _diff(engine) -> list:
    with engine.connect() as conn:
        return compare_metadata(MigrationContext.configure(conn), Base.metadata)


def _tables(engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def _chat(session, **kw) -> ChatLog:
    log = ChatLog(question="q", status="answered", **kw)
    session.add(log)
    session.flush()
    return log


# ---------------------------------------------------------------- 마이그레이션

def test_g1_upgrade_head(engine):
    assert _tables(engine) >= TABLES | {"alembic_version"}
    with engine.connect() as conn:
        assert conn.execute(text("select version_num from alembic_version")).scalar_one() == "0001"


def test_g2_metadata_matches(engine):
    assert _diff(engine) == []


def test_g3_downgrade_base(engine, alembic_cfg):
    command.downgrade(alembic_cfg, "base")
    engine.dispose()
    assert not (_tables(engine) & TABLES)


def test_g4_roundtrip(engine, alembic_cfg):
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")
    engine.dispose()
    assert _diff(engine) == []


def test_g5_idempotent(engine, alembic_cfg):
    command.upgrade(alembic_cfg, "head")
    assert _tables(engine) >= TABLES


def test_g6_url_priority(engine, isolated_root):
    assert not (isolated_root / "data" / "app" / "app.db").exists()
    assert not (isolated_root / "data").exists()


# ---------------------------------------------------------------- 제약·타입

def test_u1_verification_unique(session):
    log = _chat(session)
    session.add_all([Verification(chat_log_id=log.id), Verification(chat_log_id=log.id)])
    with pytest.raises(IntegrityError):
        session.commit()


def test_u2_feedback_unique(session):
    log = _chat(session)
    session.add_all([Feedback(chat_log_id=log.id, rating="up"),
                     Feedback(chat_log_id=log.id, rating="down")])
    with pytest.raises(IntegrityError):
        session.commit()


def test_u3_username_unique(session):
    session.add_all([AdminUser(username="admin", password_hash="h1"),
                     AdminUser(username="admin", password_hash="h2")])
    with pytest.raises(IntegrityError):
        session.commit()


def test_u4_token_hash_unique(session):
    user = AdminUser(username="admin", password_hash="h")
    session.add(user)
    session.flush()
    exp = datetime(2030, 1, 1, tzinfo=timezone.utc)
    session.add_all([AdminSession(token_hash="a" * 64, admin_user_id=user.id, expires_at=exp),
                     AdminSession(token_hash="a" * 64, admin_user_id=user.id, expires_at=exp)])
    with pytest.raises(IntegrityError):
        session.commit()


def test_u5_trace_step_unique(session):
    log = _chat(session)
    session.add_all([ChatTraceStep(chat_log_id=log.id, step_no=1, kind="final"),
                     ChatTraceStep(chat_log_id=log.id, step_no=1, kind="final")])
    with pytest.raises(IntegrityError):
        session.commit()


def test_u6_fk_enforced(session):
    session.add(ChatTraceStep(chat_log_id=999, step_no=1, kind="final"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_u7_cascade(session, factory):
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


def test_u8_set_null(session, factory):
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


def test_j1_json_roundtrip(session, factory):
    payload = {"entities": [{"name": "Lionel Messi", "matched": False}], "메모": "한글", "n": 1.5}
    log = _chat(session)
    session.add(ChatTraceStep(chat_log_id=log.id, step_no=1, kind="entity_snap", payload=payload))
    session.commit()
    with factory() as s2:
        assert s2.scalars(select(ChatTraceStep)).one().payload == payload


def test_j2_evidence_null(session, factory):
    log = _chat(session)
    session.add(Verification(chat_log_id=log.id, evidence=None))
    session.commit()
    with factory() as s2:
        assert s2.scalars(select(Verification)).one().evidence is None


def test_t1_utc_conversion(session, factory):
    _chat(session, created_at=datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("Asia/Seoul")))
    session.commit()
    with factory() as s2:
        loaded = s2.scalars(select(ChatLog)).one().created_at
    assert loaded == datetime(2026, 11, 28, 0, 0, tzinfo=timezone.utc)
    assert loaded.tzinfo is not None
    assert loaded.utcoffset() == timedelta(0)


def test_t2_naive_rejected(session):
    session.add(ChatLog(question="q", status="answered", created_at=datetime(2026, 1, 1)))
    with pytest.raises((ValueError, StatementError)) as excinfo:
        session.flush()
    err = excinfo.value
    assert isinstance(err, ValueError) or isinstance(err.orig, ValueError)


def test_t3_defaults(session, factory):
    _chat(session)
    session.commit()
    with factory() as s2:
        log = s2.scalars(select(ChatLog)).one()
    assert log.created_at.tzinfo is not None and log.created_at.utcoffset() == timedelta(0)
    assert log.answer == ""
    assert (log.latency_ms, log.memory_calls, log.iterations,
            log.input_tokens, log.output_tokens, log.cost_usd) == (0, 0, 0, 0, 0, 0.0)


def test_t4_updated_at(session, factory, monkeypatch):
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

def test_d1_mariadb_ddl_compiles():
    dialect = mysql.dialect()
    for table in Base.metadata.sorted_tables:
        assert str(CreateTable(table).compile(dialect=dialect))


def test_d2_no_sqlite_specific_syntax():
    files = [REPO_ROOT / "src/footmemo/db/models.py", *sorted((REPO_ROOT / "migrations").rglob("*.py"))]
    banned = ["PRAGMA", "AUTOINCREMENT", "sqlite_", "INSERT OR", "datetime('now')",
              "dialects.sqlite", "op.execute("]
    for path in files:
        content = path.read_text(encoding="utf-8")
        for word in banned:
            assert word not in content, f"{path}: {word}"


def test_d3_migration_does_not_import_footmemo():
    tree = ast.parse((REPO_ROOT / "migrations/versions/0001_initial.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(a.name.split(".")[0] == "footmemo" for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] != "footmemo"


def test_d4_constants():
    assert models.VERIFICATION_LABELS == ("correct", "incorrect", "unsupported", "partial")
    assert set(models.VERIFICATION_LABELS_KO) == set(models.VERIFICATION_LABELS)
    assert models.USAGE_PURPOSES == ("qa_gen", "verify", "eval", "executive")
    assert models.UNCERTAIN_REASONS == ("memory_unavailable", "timeout", "iteration_limit",
                                        "cost_cap", "openai_error", "executive_parse_error")


# ---------------------------------------------------------------- 세션

def test_s1_session_scope_commit(factory):
    with session_scope(factory) as s:
        s.add(AdminUser(username="u1", password_hash="h"))
    with factory() as s2:
        assert s2.scalars(select(AdminUser.username)).all() == ["u1"]


def test_s2_session_scope_rollback(factory):
    with pytest.raises(RuntimeError):
        with session_scope(factory) as s:
            s.add(AdminUser(username="u1", password_hash="h"))
            s.flush()
            raise RuntimeError("boom")
    with factory() as s2:
        assert s2.scalars(select(AdminUser)).all() == []


def test_s3_immediate_serializes(engine, db_url):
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


def test_s4_creates_parent_dir(tmp_path):
    eng = make_engine("sqlite:///" + str(tmp_path / "a/b/c.db"))
    with eng.connect():
        pass
    eng.dispose()
    assert (tmp_path / "a" / "b").is_dir()


def test_s5_foreign_keys_pragma(engine):
    with engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1


# ---------------------------------------------------------------- 백업 스크립트

def _run_backup(env_extra: dict[str, str]) -> subprocess.CompletedProcess:
    env = {**os.environ, **env_extra}
    return subprocess.run(["bash", str(BACKUP_SH)], env=env, capture_output=True, text=True,
                          timeout=60)


def test_b1_syntax():
    assert subprocess.run(["bash", "-n", str(BACKUP_SH)]).returncode == 0


@needs_venv
def test_b2_no_db(isolated_root):
    result = _run_backup({"FOOTMEMO_ROOT": str(isolated_root)})
    assert result.returncode == 0, result.stderr
    assert "백업할 DB 없음" in result.stdout
    assert not (isolated_root / "data").exists()


@needs_venv
def test_b3_backup_created(isolated_root):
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


@needs_venv
def test_b4_non_sqlite(isolated_root):
    result = _run_backup({"FOOTMEMO_ROOT": str(isolated_root),
                          "FOOTMEMO_APP_DB_URL": "mysql+pymysql://u@h/d"})
    assert result.returncode == 1
    assert "sqlite 전용" in result.stdout + result.stderr
