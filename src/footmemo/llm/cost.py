"""단가·비용 계산·토큰 추정·비용 원장(예약/확정/실패). 누적 하드캡(D2, NFR-07)을 강제한다."""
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


class PricingError(Exception):
    exit_code = 1


class CostCapExceeded(Exception):
    exit_code = 4  # cli EXIT_COST_CAP

    def __init__(self, *, cap_usd: float, committed_usd: float, reserved_usd: float,
                 estimate_usd: float) -> None:
        self.cap_usd = cap_usd
        self.committed_usd = committed_usd
        self.reserved_usd = reserved_usd
        self.estimate_usd = estimate_usd
        super().__init__(
            f"비용 하드캡 초과: 누적 {committed_usd:.4f} + 예약 {reserved_usd:.4f} + 이번 추정 "
            f"{estimate_usd:.4f} > {cap_usd:.2f} USD. `footmemo cost report`로 확인, 상향은 사용자 결정")


@dataclass(frozen=True)
class ModelPrice:
    input_per_1m_usd: float
    output_per_1m_usd: float


@dataclass(frozen=True)
class Pricing:
    hard_cap_usd: float
    default_model: str
    models: Mapping[str, ModelPrice]

    def price(self, model: str) -> ModelPrice:
        try:
            return self.models[model]
        except KeyError:
            raise PricingError(f"단가 미정 모델: {model}") from None


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def load_pricing(path: Path | None = None) -> Pricing:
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


def cost_usd(price: ModelPrice, input_tokens: int, output_tokens: int) -> float:
    return input_tokens * price.input_per_1m_usd / 1e6 + output_tokens * price.output_per_1m_usd / 1e6


@functools.lru_cache(maxsize=4)
def _encoding(encoding_name: str):
    import tiktoken  # 최초 사용 시 인코딩 파일 다운로드(네트워크)

    return tiktoken.get_encoding(encoding_name)


def estimate_input_tokens(messages: Sequence[Mapping[str, str]], encoding_name: str = "o200k_base") -> int:
    enc = _encoding(encoding_name)
    return sum(len(enc.encode(m["content"])) + 4 for m in messages) + 3


@dataclass(frozen=True)
class UsageTotals:
    committed_usd: float
    reserved_usd: float


def usage_totals(session: Session) -> UsageTotals:
    """전체 기간 committed 비용 합·reserved 추정 합(NULL → 0)."""
    committed = session.scalar(
        select(func.coalesce(func.sum(ApiUsage.cost_usd), 0.0)).where(ApiUsage.status == "committed"))
    reserved = session.scalar(
        select(func.coalesce(func.sum(ApiUsage.estimated_cost_usd), 0.0)).where(ApiUsage.status == "reserved"))
    return UsageTotals(committed_usd=float(committed), reserved_usd=float(reserved))


class CostLedger:
    """session_factory 의 엔진은 make_engine(url, sqlite_immediate=True) 여야 예약이 프로세스 간 직렬화된다."""

    def __init__(self, session_factory: sessionmaker[Session], pricing: Pricing) -> None:
        self._session_factory = session_factory
        self._pricing = pricing

    def totals(self) -> UsageTotals:
        with self._session_factory() as session:
            return usage_totals(session)

    def reserve(self, *, purpose: str, model: str, estimated_cost_usd: float,
                ref_type: str | None = None, ref_id: str | None = None) -> int:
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

    def _finish(self, usage_id: int, **values: object) -> None:
        with self._session_factory() as session, session.begin():
            row = session.get(ApiUsage, usage_id)
            if row is None or row.status != "reserved":
                state = "없음" if row is None else row.status
                raise ValueError(f"reserved 상태가 아닌 api_usage 행: id={usage_id} ({state})")
            for key, value in values.items():
                setattr(row, key, value)

    def commit(self, usage_id: int, *, input_tokens: int, output_tokens: int, cost_usd: float) -> None:
        self._finish(usage_id, status="committed", input_tokens=input_tokens,
                     output_tokens=output_tokens, cost_usd=cost_usd)

    def fail(self, usage_id: int) -> None:
        self._finish(usage_id, status="failed", cost_usd=0.0)
