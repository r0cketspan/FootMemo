# -*- coding: utf-8 -*-
"""앱 DB ORM 모델(arch 6장) — 메인 API·검증·비용 원장·관리자 기능이 공유하는 테이블 정의(FR-37).

원칙: SQLite/MariaDB 공통 — DB 전용 구문을 쓰지 않는다(NFR-15, test D2 가 이 파일 텍스트를 검사).
시간은 aware datetime 만 받아 UTC 로 저장한다(naive 는 거부). 값 상수는 다른 작업이 import 하므로
값 변경 금지, 추가만(03 spec 2.2). 마이그레이션(migrations/)은 이 모듈을 import 하지 않는다.
"""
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


# ─────────────────────────────────────────────
# 선언적 베이스
# - NAMING_CONVENTION 으로 제약 이름 고정 — Alembic 마이그레이션과 이름 일치 (test G2)
# ─────────────────────────────────────────────
class Base(DeclarativeBase):
    """모든 앱 DB 모델의 베이스. 제약 이름 규칙을 메타데이터에 건다."""
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# ─────────────────────────────────────────────
# 현재 UTC 시각
# - 테스트가 monkeypatch 하는 지점 (test T4)
# ─────────────────────────────────────────────
def utcnow() -> datetime:
    """aware UTC 현재 시각을 반환한다."""
    return datetime.now(timezone.utc)


# ─────────────────────────────────────────────
# 컬럼 기본값용 utcnow 래퍼
# - 호출 시점에 모듈 속성 utcnow 를 조회 — monkeypatch 반영
# ─────────────────────────────────────────────
def _utcnow() -> datetime:
    # 기본값 콜러블이 모듈 속성 utcnow 를 호출 시점에 조회하도록(테스트 monkeypatch 반영)
    """모듈 속성 utcnow 를 호출 시점에 조회해 반환한다.

    default=utcnow 로 직접 넘기면 정의 시점 함수 객체가 고정돼 테스트 교체가 반영되지 않는다.
    """
    return utcnow()


# ─────────────────────────────────────────────
# UTC 저장 datetime 타입
# - bind: None 통과, naive → ValueError, aware → UTC 변환 후 tz 제거 저장 (test T1, T2)
# - result: tz 없는 값에 UTC tzinfo 부착
# - DB 별 timezone 지원 차이를 피하려고 저장은 tz 없는 UTC 로 통일 (NFR-15)
# ─────────────────────────────────────────────
class UTCDateTime(TypeDecorator):
    """aware datetime 만 받아 UTC(tz 없는 값)로 저장하고, 읽을 때 UTC tzinfo 를 붙인다."""

    impl = DateTime(timezone=True)
    cache_ok = True

    # ─────────────────────────────────────────────
    # 저장 값 변환
    # - naive datetime 금지
    # ─────────────────────────────────────────────
    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        """aware datetime 을 tz 없는 UTC 값으로 바꾼다. naive 면 ValueError."""
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime 금지")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    # ─────────────────────────────────────────────
    # 조회 값 변환
    # ─────────────────────────────────────────────
    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        """tz 없는 값에 UTC tzinfo 를 붙여 반환한다."""
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value


# ─────────────────────────────────────────────
# 채팅 로그 (chat_logs)
# - 질문·답변·상태·지연·Memory 호출 수·토큰/비용 (FR-25)
# - status ∈ CHAT_STATUSES, uncertain_reason ∈ UNCERTAIN_REASONS (FR-21)
# - trace·검증·피드백은 cascade 삭제 (test U7)
# ─────────────────────────────────────────────
class ChatLog(Base):
    """사용자 질문 1건의 처리 결과와 비용 기록."""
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


# ─────────────────────────────────────────────
# 채팅 trace 단계 (chat_trace_steps)
# - (chat_log_id, step_no) unique (test U5)
# - kind ∈ TRACE_KINDS, payload 는 JSON (FR-23)
# ─────────────────────────────────────────────
class ChatTraceStep(Base):
    """Executive 처리 단계 하나(엔티티 스냅·하위 질의·Memory 응답 등)."""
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


# ─────────────────────────────────────────────
# AI 검증·관리자 검수 (verifications)
# - 채팅 로그당 1건 unique (test U1)
# - ai_label ∈ VERIFICATION_LABELS(D19), status ∈ VERIFICATION_STATUSES (FR-27)
# - 관리자 삭제 시 admin_user_id SET NULL — 검수 기록 보존 (test U8)
# ─────────────────────────────────────────────
class Verification(Base):
    """채팅 답변의 AI 1차 검증 결과와 관리자 최종 라벨."""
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


# ─────────────────────────────────────────────
# 사용자 피드백 (feedback)
# - 채팅 로그당 1건 unique (test U2), rating ∈ FEEDBACK_RATINGS (FR-34)
# - updated_at 은 수정 시 갱신 (test T4)
# ─────────────────────────────────────────────
class Feedback(Base):
    """답변별 👍/👎 와 선택 코멘트."""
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


# ─────────────────────────────────────────────
# 외부 API 사용 원장 (api_usage)
# - 예약(reserved) → 확정(committed)/실패(failed) 상태로 비용 하드캡 계산 (NFR-07, A3)
# - purpose ∈ USAGE_PURPOSES (D2 사용처 4종)
# ─────────────────────────────────────────────
class ApiUsage(Base):
    """OpenAI 호출 1건의 예약·확정 비용 기록."""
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


# ─────────────────────────────────────────────
# 관리자 계정 (admin_users)
# - username unique (test U3), 비밀번호는 해시만 저장 (NFR-18)
# ─────────────────────────────────────────────
class AdminUser(Base):
    """관리자 로그인 계정."""
    __tablename__ = "admin_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=_utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    sessions: Mapped[list[AdminSession]] = relationship(
        back_populates="admin_user", cascade="all, delete-orphan", passive_deletes=True)


# ─────────────────────────────────────────────
# 관리자 세션 (admin_sessions)
# - 토큰 원문이 아닌 해시만 저장, token_hash unique (test U4)
# - 만료·폐기 시각으로 세션 유효성 판단 (A7)
# ─────────────────────────────────────────────
class AdminSession(Base):
    """관리자 로그인 세션."""
    __tablename__ = "admin_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    admin_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("admin_users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=_utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)

    admin_user: Mapped[AdminUser] = relationship(back_populates="sessions")
