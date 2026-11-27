"""OpenAI 호출 래퍼: 비용 예약 → Transport 호출(timeout·재시도) → 비용 확정/실패 기록."""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from footmemo.common.config import get_settings
from footmemo.db.models import USAGE_PURPOSES
from footmemo.db.session import make_engine, make_session_factory
from footmemo.llm.cost import CostLedger, Pricing, cost_usd, estimate_input_tokens, load_pricing

logger = logging.getLogger(__name__)


class LLMError(Exception):
    exit_code = 1


class LLMCallError(LLMError):
    """재시도 후 최종 실패(OpenAI 장애·timeout·4xx 등)."""

    def __init__(self, attempts: int, last_error: str) -> None:
        self.attempts = attempts
        self.last_error = last_error
        super().__init__(f"OpenAI 호출 실패({attempts}회 시도): {last_error}")


class LLMResponseFormatError(LLMError):
    """chat_json 응답이 JSON 파싱 불가/객체 아님. 비용은 이미 확정 기록됨."""

    def __init__(self, result: LLMResult) -> None:
        self.result = result
        super().__init__("JSON 응답 파싱 실패 또는 객체 아님")


class TransportError(Exception):
    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass(frozen=True)
class ChatRequest:
    model: str
    messages: tuple[Mapping[str, str], ...]
    max_tokens: int
    temperature: float
    response_format: Mapping[str, Any] | None
    seed: int | None


@dataclass(frozen=True)
class ChatResponse:
    text: str
    input_tokens: int
    output_tokens: int
    model: str


class Transport(Protocol):
    def __call__(self, request: ChatRequest, *, timeout_s: float) -> ChatResponse: ...


def _map_openai_error(exc: Exception) -> TransportError:
    import openai

    message = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError, openai.RateLimitError)):
        return TransportError(message, retryable=True)
    if isinstance(exc, openai.APIStatusError):
        return TransportError(message, retryable=exc.status_code >= 500)
    return TransportError(message, retryable=False)


class OpenAITransport:
    def __init__(self, api_key: str) -> None:
        from openai import OpenAI

        self._client = OpenAI(api_key=api_key, max_retries=0)  # 재시도는 LLMClient 가 직접

    def __call__(self, request: ChatRequest, *, timeout_s: float) -> ChatResponse:
        import openai

        kwargs: dict[str, Any] = {}
        if request.response_format is not None:
            kwargs["response_format"] = dict(request.response_format)
        if request.seed is not None:
            kwargs["seed"] = request.seed
        try:
            resp = self._client.chat.completions.create(
                model=request.model, messages=[dict(m) for m in request.messages],
                max_completion_tokens=request.max_tokens, temperature=request.temperature,
                timeout=timeout_s, **kwargs)
        except openai.OpenAIError as exc:
            raise _map_openai_error(exc) from exc
        if resp.usage is None:
            raise TransportError("usage 누락", retryable=False)
        return ChatResponse(text=resp.choices[0].message.content or "",
                            input_tokens=resp.usage.prompt_tokens,
                            output_tokens=resp.usage.completion_tokens, model=resp.model)


@dataclass(frozen=True)
class LLMResult:
    text: str
    data: dict | None
    input_tokens: int
    output_tokens: int
    cost_usd: float
    usage_id: int
    model: str
    latency_ms: int
    attempts: int


class LLMClient:
    def __init__(self, *, transport: Transport, ledger: CostLedger, pricing: Pricing,
                 token_counter: Callable[[Sequence[Mapping[str, str]]], int] = estimate_input_tokens,
                 timeout_s: float = 30.0, max_retries: int = 2, backoff_s: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._transport = transport
        self._ledger = ledger
        self._pricing = pricing
        self._token_counter = token_counter
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._backoff_s = backoff_s
        self._sleep = sleep
        self._clock = clock

    def chat(self, *, purpose: str, messages: Sequence[Mapping[str, str]], model: str | None = None,
             max_tokens: int = 512, temperature: float = 0.0, seed: int | None = None,
             ref_type: str | None = None, ref_id: str | None = None,
             deadline: float | None = None) -> LLMResult:
        return self._call(purpose=purpose, messages=messages, model=model, max_tokens=max_tokens,
                          temperature=temperature, seed=seed, response_format=None,
                          ref_type=ref_type, ref_id=ref_id, deadline=deadline)

    def chat_json(self, *, purpose: str, messages: Sequence[Mapping[str, str]],
                  json_schema: Mapping[str, Any], schema_name: str, model: str | None = None,
                  max_tokens: int = 512, temperature: float = 0.0, seed: int | None = None,
                  ref_type: str | None = None, ref_id: str | None = None,
                  deadline: float | None = None) -> LLMResult:
        response_format = {"type": "json_schema",
                           "json_schema": {"name": schema_name, "schema": json_schema, "strict": True}}
        result = self._call(purpose=purpose, messages=messages, model=model, max_tokens=max_tokens,
                            temperature=temperature, seed=seed, response_format=response_format,
                            ref_type=ref_type, ref_id=ref_id, deadline=deadline)
        try:
            data = json.loads(result.text)
        except ValueError:
            raise LLMResponseFormatError(result) from None
        if not isinstance(data, dict):
            raise LLMResponseFormatError(result)
        return LLMResult(text=result.text, data=data, input_tokens=result.input_tokens,
                         output_tokens=result.output_tokens, cost_usd=result.cost_usd,
                         usage_id=result.usage_id, model=result.model,
                         latency_ms=result.latency_ms, attempts=result.attempts)

    def _call(self, *, purpose: str, messages: Sequence[Mapping[str, str]], model: str | None,
              max_tokens: int, temperature: float, seed: int | None,
              response_format: Mapping[str, Any] | None, ref_type: str | None, ref_id: str | None,
              deadline: float | None) -> LLMResult:
        # 1. 입력 검증(실패 시 예약 없음)
        if purpose not in USAGE_PURPOSES:
            raise ValueError(f"미지원 purpose: {purpose!r} (허용: {', '.join(USAGE_PURPOSES)})")
        if not messages:
            raise ValueError("messages 가 비어 있습니다")
        model = model or self._pricing.default_model
        price = self._pricing.price(model)

        # 2~3. 추정 → 예약(하드캡 초과 시 CostCapExceeded 전파, Transport 미호출)
        estimate = cost_usd(price, self._token_counter(messages), max_tokens)
        usage_id = self._ledger.reserve(purpose=purpose, model=model, estimated_cost_usd=estimate,
                                        ref_type=ref_type, ref_id=ref_id)

        request = ChatRequest(model=model, messages=tuple(messages), max_tokens=max_tokens,
                              temperature=temperature, response_format=response_format, seed=seed)
        attempts = 0
        last_error = "deadline 경과"
        for attempt in range(1, self._max_retries + 2):
            timeout = self._timeout_s
            if deadline is not None:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    last_error = "deadline 경과"
                    break
                timeout = min(timeout, remaining)
            attempts = attempt
            started = self._clock()
            try:
                resp = self._transport(request, timeout_s=timeout)
            except TransportError as exc:
                last_error = str(exc)
                if not exc.retryable or attempt == self._max_retries + 1:
                    break
                backoff = self._backoff_s * 2 ** (attempt - 1)
                if deadline is not None and not self._clock() + backoff < deadline:
                    break
                self._sleep(backoff)
                continue
            except Exception:
                self._ledger.fail(usage_id)
                logger.info("llm 실패 purpose=%s model=%s attempts=%d error=unexpected",
                            purpose, model, attempts)
                raise
            latency_ms = int((self._clock() - started) * 1000)
            cost = cost_usd(price, resp.input_tokens, resp.output_tokens)
            self._ledger.commit(usage_id, input_tokens=resp.input_tokens,
                                output_tokens=resp.output_tokens, cost_usd=cost)
            logger.info("llm 성공 purpose=%s model=%s in=%d out=%d cost_usd=%.6f attempts=%d",
                        purpose, model, resp.input_tokens, resp.output_tokens, cost, attempts)
            return LLMResult(text=resp.text, data=None, input_tokens=resp.input_tokens,
                             output_tokens=resp.output_tokens, cost_usd=cost, usage_id=usage_id,
                             model=model, latency_ms=latency_ms, attempts=attempts)

        self._ledger.fail(usage_id)
        logger.info("llm 실패 purpose=%s model=%s attempts=%d cost_usd=0", purpose, model, attempts)
        raise LLMCallError(attempts, last_error)


def get_llm_client() -> LLMClient:
    settings = get_settings()
    api_key = settings.require_openai_api_key()
    pricing = load_pricing()
    ledger = CostLedger(make_session_factory(make_engine(settings.app_db_url, sqlite_immediate=True)), pricing)
    return LLMClient(transport=OpenAITransport(api_key), ledger=ledger, pricing=pricing)
