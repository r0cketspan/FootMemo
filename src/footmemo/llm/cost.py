# -*- coding: utf-8 -*-
"""단가·비용 계산·토큰 추정·비용 원장(예약/확정/실패) — llm.client 와 cost report 가 쓴다.

원칙: 누적 확정 + 예약 + 이번 추정이 하드캡을 넘으면 호출 전에 차단한다(D2, NFR-07).
예약은 IMMEDIATE 트랜잭션 엔진에서 '확인+삽입'을 한 트랜잭션으로 처리해 프로세스 간 직렬화한다.
단가는 configs/pricing.yaml(제3자 가격표 기준, 공식 가격 미확인 U-1). tiktoken 은 지연 import.
"""
from __future__ import annotations

import functools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from footmemo.common.config import ConfigError, load_yaml
from footmemo.common.paths import get_paths
from footmemo.db.models import USAGE_PURPOSES, ApiUsage


# ─────────────────────────────────────────────
# 단가 설정 오류
# - exit_code=1
# ─────────────────────────────────────────────
class PricingError(Exception):
    """pricing.yaml 형식 오류 또는 미등록 모델."""
    exit_code = 1


# ─────────────────────────────────────────────
# 비용 하드캡 초과
# - exit_code=4 (cli EXIT_COST_CAP), 웹은 uncertain(cost_cap) (arch 9장)
# - 캡 상향은 사용자 결정 (D2)
# ─────────────────────────────────────────────
class CostCapExceeded(Exception):
    """누적+예약+추정 비용이 하드캡을 넘어 호출을 막았다."""
    exit_code = 4  # cli EXIT_COST_CAP

    # ─────────────────────────────────────────────
    # 캡 계산 값 보관·메시지 구성
    # - test C9: 메시지에 '비용 하드캡 초과'
    # ─────────────────────────────────────────────
    def __init__(self, *, cap_usd: float, committed_usd: float, reserved_usd: float,
                 estimate_usd: float) -> None:
        """캡·누적·예약·추정 값을 저장하고 메시지를 만든다."""
        self.cap_usd = cap_usd
        self.committed_usd = committed_usd
        self.reserved_usd = reserved_usd
        self.estimate_usd = estimate_usd
        super().__init__(
            f"비용 하드캡 초과: 누적 {committed_usd:.4f} + 예약 {reserved_usd:.4f} + 이번 추정 "
            f"{estimate_usd:.4f} > {cap_usd:.2f} USD. `footmemo cost report`로 확인, 상향은 사용자 결정")


# ─────────────────────────────────────────────
# 모델 단가
# - 1M 토큰당 USD
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class ModelPrice:
    """모델 하나의 입력·출력 단가."""
    input_per_1m_usd: float
    output_per_1m_usd: float


# ─────────────────────────────────────────────
# 단가표 + 하드캡
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class Pricing:
    """하드캡·기본 모델·모델별 단가."""
    hard_cap_usd: float
    default_model: str
    models: Mapping[str, ModelPrice]

    # ─────────────────────────────────────────────
    # 모델 단가 조회
    # - 미등록 모델 → PricingError (test P3)
    # ─────────────────────────────────────────────
    def price(self, model: str) -> ModelPrice:
        """모델 단가를 반환한다."""
        try:
            return self.models[model]
        except KeyError:
            raise PricingError(f"단가 미정 모델: {model}") from None


# ─────────────────────────────────────────────
# 수 판별
# - bool 은 int 하위형이므로 제외
# ─────────────────────────────────────────────
def _number(value: object) -> bool:
    """bool 이 아닌 int/float 인지 판별한다."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# ─────────────────────────────────────────────
# pricing.yaml 로드·검증
# - hard_cap_usd > 0, 단가 ≥ 0, default_model ∈ models 아니면 PricingError (test P4)
# ─────────────────────────────────────────────
def load_pricing(path: Path | None = None) -> Pricing:
    """단가 파일을 읽어 Pricing 으로 검증·변환한다."""
    if path is None:
        path = get_paths().configs / "pricing.yaml"
    try:
        data = load_yaml(path)
    except ConfigError as exc:
        raise PricingError(str(exc)) from None

    cap = data.get("hard_cap_usd")
    if not _number(cap) or cap <= 0:
        raise PricingError(f"hard_cap_usd 는 0 보다 큰 수여야 합니다: {cap!r} ({path})")
    raw_models = data.get("models")
    if not isinstance(raw_models, dict) or not raw_models:
        raise PricingError(f"models 가 비어 있거나 mapping 이 아닙니다 ({path})")
    models: dict[str, ModelPrice] = {}
    for name, entry in raw_models.items():
        if not isinstance(entry, dict):
            raise PricingError(f"모델 단가 형식 오류: {name} ({path})")
        prices = [entry.get("input_per_1m_usd"), entry.get("output_per_1m_usd")]
        if not all(_number(p) and p >= 0 for p in prices):
            raise PricingError(f"단가는 0 이상의 수여야 합니다: {name} ({path})")
        models[str(name)] = ModelPrice(float(prices[0]), float(prices[1]))
    default_model = data.get("default_model")
    if default_model not in models:
        raise PricingError(f"default_model 이 models 에 없습니다: {default_model!r} ({path})")
    return Pricing(hard_cap_usd=float(cap), default_model=default_model, models=models)


# ─────────────────────────────────────────────
# 토큰 → USD 비용
# - test P2
# ─────────────────────────────────────────────
def cost_usd(price: ModelPrice, input_tokens: int, output_tokens: int) -> float:
    """토큰 수와 단가로 비용을 계산한다."""
    return input_tokens * price.input_per_1m_usd / 1e6 + output_tokens * price.output_per_1m_usd / 1e6


# ─────────────────────────────────────────────
# tiktoken 인코딩 캐시
# - 지연 import, 최초 사용 시 인코딩 파일 다운로드(네트워크) — 테스트는 network 마커
# ─────────────────────────────────────────────
@functools.lru_cache(maxsize=4)
def _encoding(encoding_name: str):
    """tiktoken 인코딩 객체를 캐시해 반환한다."""
    import tiktoken  # 최초 사용 시 인코딩 파일 다운로드(네트워크)

    return tiktoken.get_encoding(encoding_name)


# ─────────────────────────────────────────────
# 입력 토큰 추정
# - 메시지당 +4, 전체 +3 오버헤드 근사 — 예약용 상한 추정
# ─────────────────────────────────────────────
def estimate_input_tokens(messages: Sequence[Mapping[str, str]], encoding_name: str = "o200k_base") -> int:
    """메시지 목록의 입력 토큰 수를 추정한다."""
    enc = _encoding(encoding_name)
    return sum(len(enc.encode(m["content"])) + 4 for m in messages) + 3


# ─────────────────────────────────────────────
# 누적 비용 합계
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class UsageTotals:
    """committed 비용 합과 reserved 추정 합."""
    committed_usd: float
    reserved_usd: float


# ─────────────────────────────────────────────
# 전체 기간 누적 비용 조회
# - failed 는 포함하지 않음 (test C4)
# ─────────────────────────────────────────────
def usage_totals(session: Session) -> UsageTotals:
    """전체 기간 committed 비용 합·reserved 추정 합(NULL → 0)."""
    committed = session.scalar(
        select(func.coalesce(func.sum(ApiUsage.cost_usd), 0.0)).where(ApiUsage.status == "committed"))
    reserved = session.scalar(
        select(func.coalesce(func.sum(ApiUsage.estimated_cost_usd), 0.0)).where(ApiUsage.status == "reserved"))
    return UsageTotals(committed_usd=float(committed), reserved_usd=float(reserved))


# ─────────────────────────────────────────────
# 비용 원장 (api_usage)
# - 엔진은 make_engine(url, sqlite_immediate=True) 여야 예약이 프로세스 간 직렬화됨
# - reserved → committed/failed 한 번만 전이 (test C7)
# ─────────────────────────────────────────────
class CostLedger:
    """session_factory 의 엔진은 make_engine(url, sqlite_immediate=True) 여야 예약이 프로세스 간 직렬화된다."""

    # ─────────────────────────────────────────────
    # 세션 팩토리·단가 저장
    # ─────────────────────────────────────────────
    def __init__(self, session_factory: sessionmaker[Session], pricing: Pricing) -> None:
        """세션 팩토리와 단가표를 저장한다."""
        self._session_factory = session_factory
        self._pricing = pricing

    # ─────────────────────────────────────────────
    # 현재 누적 합계
    # ─────────────────────────────────────────────
    def totals(self) -> UsageTotals:
        """누적 committed·reserved 합계를 조회한다."""
        with self._session_factory() as session:
            return usage_totals(session)

    # ─────────────────────────────────────────────
    # 비용 예약
    # - 누적+예약+추정 > 캡 → CostCapExceeded, 행 미생성 (test C1~C3)
    # - 확인과 삽입을 한 트랜잭션에서 — 동시 예약 경합 방지 (stack 6-D)
    # - purpose ∈ USAGE_PURPOSES 아니면 ValueError (test C8)
    # ─────────────────────────────────────────────
    def reserve(self, *, purpose: str, model: str, estimated_cost_usd: float,
                ref_type: str | None = None, ref_id: str | None = None) -> int:
        """하드캡을 확인하고 reserved 행을 만들어 id 를 반환한다."""
        if purpose not in USAGE_PURPOSES:
            raise ValueError(f"미지원 purpose: {purpose!r} (허용: {', '.join(USAGE_PURPOSES)})")
        cap = self._pricing.hard_cap_usd
        with self._session_factory() as session, session.begin():
            totals = usage_totals(session)
            if totals.committed_usd + totals.reserved_usd + estimated_cost_usd > cap:
                raise CostCapExceeded(cap_usd=cap, committed_usd=totals.committed_usd,
                                      reserved_usd=totals.reserved_usd, estimate_usd=estimated_cost_usd)
            row = ApiUsage(purpose=purpose, model=model, status="reserved",
                           estimated_cost_usd=estimated_cost_usd, cost_usd=0.0,
                           ref_type=ref_type, ref_id=ref_id)
            session.add(row)
            session.flush()
            return row.id

    # ─────────────────────────────────────────────
    # 예약 행 종료 공통
    # - reserved 상태가 아니면 ValueError — 이중 확정 방지
    # ─────────────────────────────────────────────
    def _finish(self, usage_id: int, **values: object) -> None:
        """reserved 행을 지정 값으로 갱신한다."""
        with self._session_factory() as session, session.begin():
            row = session.get(ApiUsage, usage_id)
            if row is None or row.status != "reserved":
                state = "없음" if row is None else row.status
                raise ValueError(f"reserved 상태가 아닌 api_usage 행: id={usage_id} ({state})")
            for key, value in values.items():
                setattr(row, key, value)

    # ─────────────────────────────────────────────
    # 예약 확정
    # - 실측 토큰·비용 기록 (test C5)
    # ─────────────────────────────────────────────
    def commit(self, usage_id: int, *, input_tokens: int, output_tokens: int, cost_usd: float) -> None:
        """예약 행을 committed 로 바꾸고 실측 토큰·비용을 기록한다."""
        self._finish(usage_id, status="committed", input_tokens=input_tokens,
                     output_tokens=output_tokens, cost_usd=cost_usd)

    # ─────────────────────────────────────────────
    # 예약 실패 처리
    # - 비용 0 — 실패 호출은 캡에 포함하지 않음 (test C6)
    # ─────────────────────────────────────────────
    def fail(self, usage_id: int) -> None:
        """예약 행을 failed(비용 0)로 바꾼다."""
        self._finish(usage_id, status="failed", cost_usd=0.0)
