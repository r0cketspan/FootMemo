"""앱 DB ORM 모델(arch 6장). SQLite/MariaDB 공통 — SQLite 전용 구문 미사용(NFR-15)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (JSON, DateTime, Float, ForeignKey, Integer, MetaData, String, Text,
                        TypeDecorator, UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# 값 상수: 다른 작업이 import 해서 사용한다. 값 변경 금지, 추가만.
CHAT_STATUSES = ("answered", "uncertain")
UNCERTAIN_REASONS = ("memory_unavailable", "timeout", "iteration_limit", "cost_cap",
                     "openai_error", "executive_parse_error")
TRACE_KINDS = ("entity_plan", "entity_snap", "sub_query", "memory_answer", "judge", "final", "error")
VERIFICATION_STATUSES = ("pending", "done", "failed")
VERIFICATION_LABELS = ("correct", "incorrect", "unsupported", "partial")
VERIFICATION_LABELS_KO = {"correct": "정답", "incorrect": "오답", "unsupported": "근거없음", "partial": "부분정답"}
FEEDBACK_RATINGS = ("up", "down")
USAGE_PURPOSES = ("qa_gen", "verify", "eval", "executive")
USAGE_STATUSES = ("reserved", "committed", "failed")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utcnow() -> datetime:
    # 기본값 콜러블이 모듈 속성 utcnow 를 호출 시점에 조회하도록(테스트 monkeypatch 반영)
    return utcnow()


class UTCDateTime(TypeDecorator):
    """aware datetime 만 받아 UTC(tz 없는 값)로 저장하고, 읽을 때 UTC tzinfo 를 붙인다."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime 금지")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


class ChatLog(Base):
    __tablename__ = "chat_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=_utcnow, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    uncertain_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    memory_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    iterations: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    memory_model_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    executive_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    trace_steps: Mapped[list[ChatTraceStep]] = relationship(
        back_populates="chat_log", order_by="ChatTraceStep.step_no",
        cascade="all, delete-orphan", passive_deletes=True)
    verification: Mapped[Verification | None] = relationship(
        back_populates="chat_log", uselist=False, cascade="all, delete-orphan", passive_deletes=True)
    feedback: Mapped[Feedback | None] = relationship(
        back_populates="chat_log", uselist=False, cascade="all, delete-orphan", passive_deletes=True)


class ChatTraceStep(Base):
    __tablename__ = "chat_trace_steps"
    __table_args__ = (UniqueConstraint("chat_log_id", "step_no"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_log_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("chat_logs.id", ondelete="CASCADE"), nullable=False, index=True)
    step_no: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[Any] = mapped_column(JSON, nullable=False, default=dict)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    chat_log: Mapped[ChatLog] = relationship(back_populates="trace_steps")


class Verification(Base):
    __tablename__ = "verifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_log_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("chat_logs.id", ondelete="CASCADE"), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=_utcnow)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    ai_label: Mapped[str | None] = mapped_column(String(16), nullable=True)
    ai_rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    ai_prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ai_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    admin_label: Mapped[str | None] = mapped_column(String(16), nullable=True)
    admin_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    admin_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    chat_log: Mapped[ChatLog] = relationship(back_populates="verification")


class Feedback(Base):
    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_log_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("chat_logs.id", ondelete="CASCADE"), nullable=False, unique=True)
    rating: Mapped[str] = mapped_column(String(8), nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=_utcnow, onupdate=_utcnow)

    chat_log: Mapped[ChatLog] = relationship(back_populates="feedback")


class ApiUsage(Base):
    __tablename__ = "api_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=_utcnow, index=True)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    estimated_cost_usd: Mapped[float] = mapped_column(Float, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    ref_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ref_id: Mapped[str | None] = mapped_column(String(64), nullable=True)


class AdminUser(Base):
    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=_utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    sessions: Mapped[list[AdminSession]] = relationship(
        back_populates="admin_user", cascade="all, delete-orphan", passive_deletes=True)


class AdminSession(Base):
    __tablename__ = "admin_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    admin_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    admin_user: Mapped[AdminUser] = relationship(back_populates="sessions")
