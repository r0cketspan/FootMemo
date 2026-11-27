# -*- coding: utf-8 -*-
"""OpenAI 호출 래퍼 — QA 생성·AI 검증·평가 채점·Executive 가 OpenAI 를 부를 때 유일하게 거치는 경로(arch 2장 규칙 3, A3).

절차: 비용 예약 → Transport 호출(timeout·재시도) → 비용 확정/실패 기록(04 spec 4.1).
원칙: 하드캡 초과 시 호출하지 않는다(CostCapExceeded 전파). 최종 실패는 LLMCallError 로 알리고
예약 행은 failed(비용 0) 로 정리한다. 메시지 본문·API 키는 로그에 남기지 않는다.
openai 는 함수 안에서만 지연 import(모듈 import 비용·규칙 3 경계 유지).
"""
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


# ─────────────────────────────────────────────
# LLM 래퍼 예외 베이스
# - exit_code=1 → CLI 가 메시지만 출력
# ─────────────────────────────────────────────
class LLMError(Exception):
    """llm 래퍼가 던지는 예외의 공통 베이스."""
    exit_code = 1


# ─────────────────────────────────────────────
# 재시도 후 최종 실패
# - 웹 경로에서는 uncertain(openai_error) 로 바뀐다 (arch 9장)
# ─────────────────────────────────────────────
class LLMCallError(LLMError):
    """재시도 후 최종 실패(OpenAI 장애·timeout·4xx 등)."""

    # ─────────────────────────────────────────────
    # 시도 횟수·마지막 오류 보관
    # ─────────────────────────────────────────────
    def __init__(self, attempts: int, last_error: str) -> None:
        """시도 횟수와 마지막 오류로 메시지를 만든다."""
        self.attempts = attempts
        self.last_error = last_error
        super().__init__(f"OpenAI 호출 실패({attempts}회 시도): {last_error}")


# ─────────────────────────────────────────────
# JSON 응답 형식 오류
# - 토큰은 이미 소비됐으므로 비용은 committed 로 기록된 상태 (test J2)
# - Executive 는 1회 재요청 후 executive_parse_error (arch 9장)
# ─────────────────────────────────────────────
class LLMResponseFormatError(LLMError):
    """chat_json 응답이 JSON 파싱 불가/객체 아님. 비용은 이미 확정 기록됨."""

    # ─────────────────────────────────────────────
    # 실패한 결과 보관
    # ─────────────────────────────────────────────
    def __init__(self, result: LLMResult) -> None:
        """원래 LLMResult 를 보관한다."""
        self.result = result
        super().__init__("JSON 응답 파싱 실패 또는 객체 아님")


# ─────────────────────────────────────────────
# Transport 계층 오류
# - retryable 로 재시도 여부를 LLMClient 에 전달
# ─────────────────────────────────────────────
class TransportError(Exception):
    """Transport 호출 실패. 재시도 가능 여부를 담는다."""
    # ─────────────────────────────────────────────
    # 메시지·재시도 가능 여부 저장
    # ─────────────────────────────────────────────
    def __init__(self, message: str, *, retryable: bool) -> None:
        """메시지와 retryable 을 저장한다."""
        super().__init__(message)
        self.retryable = retryable


# ─────────────────────────────────────────────
# Transport 요청 값
# - response_format None 이면 텍스트 응답
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class ChatRequest:
    """Transport 에 넘기는 채팅 요청."""
    model: str
    messages: tuple[Mapping[str, str], ...]
    max_tokens: int
    temperature: float
    response_format: Mapping[str, Any] | None
    seed: int | None


# ─────────────────────────────────────────────
# Transport 응답 값
# - 토큰 수는 OpenAI usage 실측값
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class ChatResponse:
    """Transport 가 돌려주는 텍스트와 토큰 사용량."""
    text: str
    input_tokens: int
    output_tokens: int
    model: str


# ─────────────────────────────────────────────
# Transport 인터페이스
# - 테스트는 Fake 를 주입해 OpenAI 없이 재시도·비용 흐름 검증 (test L1~L15)
# ─────────────────────────────────────────────
class Transport(Protocol):
    """ChatRequest 를 받아 ChatResponse 를 돌려주는 호출 규약."""
    # ─────────────────────────────────────────────
    # 요청 실행
    # ─────────────────────────────────────────────
    def __call__(self, request: ChatRequest, *, timeout_s: float) -> ChatResponse: ...


# ─────────────────────────────────────────────
# OpenAI 예외 → TransportError 매핑
# - timeout·연결·429 → retryable, 5xx → retryable, 그 외 4xx → 불가 (04 spec 4.3, test E1~E4)
# ─────────────────────────────────────────────
def _map_openai_error(exc: Exception) -> TransportError:
    """OpenAI SDK 예외를 재시도 가능 여부가 붙은 TransportError 로 바꾼다."""
    import openai

    message = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, (openai.APITimeoutError, openai.APIConnectionError, openai.RateLimitError)):
        return TransportError(message, retryable=True)
    if isinstance(exc, openai.APIStatusError):
        return TransportError(message, retryable=exc.status_code >= 500)
    return TransportError(message, retryable=False)


# ─────────────────────────────────────────────
# 실제 OpenAI Transport
# - SDK 내부 재시도 끔(max_retries=0) — 재시도는 LLMClient 가 직접 (횟수 테스트 가능)
# ─────────────────────────────────────────────
class OpenAITransport:
    """openai SDK 로 chat.completions 를 호출하는 Transport."""
    # ─────────────────────────────────────────────
    # OpenAI 클라이언트 생성
    # - openai 지연 import
    # ─────────────────────────────────────────────
    def __init__(self, api_key: str) -> None:
        """API 키로 OpenAI 클라이언트를 만든다."""
        from openai import OpenAI

        self._client = OpenAI(api_key=api_key, max_retries=0)  # 재시도는 LLMClient 가 직접

    # ─────────────────────────────────────────────
    # chat.completions 호출
    # - max_completion_tokens 사용 (04 spec 4.3, gpt-4o-mini 동작 차이 미확인)
    # - usage 누락 시 추정값으로 대체하지 않고 retryable=False 오류 — 비용 기록 왜곡 방지
    # ─────────────────────────────────────────────
    def __call__(self, request: ChatRequest, *, timeout_s: float) -> ChatResponse:
        """요청을 OpenAI 로 보내고 텍스트·토큰 사용량을 돌려준다."""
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


# ─────────────────────────────────────────────
# LLM 호출 결과
# - usage_id = api_usage.id (FR-25 로그 연결)
# - latency_ms 는 성공 시도의 Transport 호출 시간
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class LLMResult:
    """호출 결과 텍스트·파싱 데이터·토큰·비용·시도 횟수."""
    text: str
    data: dict | None
    input_tokens: int
    output_tokens: int
    cost_usd: float
    usage_id: int
    model: str
    latency_ms: int
    attempts: int


# ─────────────────────────────────────────────
# 비용 원장 연동 LLM 클라이언트
# - transport·ledger·sleep·clock 주입 — 결정적 테스트 가능
# - 기본 timeout 30초, 재시도 2회, 지수 백오프 1초 (NFR-10 timeout·재시도 한도)
# ─────────────────────────────────────────────
class LLMClient:
    """비용 예약·재시도·확정을 묶은 OpenAI 호출 클라이언트."""
    # ─────────────────────────────────────────────
    # 의존성 주입
    # ─────────────────────────────────────────────
    def __init__(self, *, transport: Transport, ledger: CostLedger, pricing: Pricing,
                 token_counter: Callable[[Sequence[Mapping[str, str]]], int] = estimate_input_tokens,
                 timeout_s: float = 30.0, max_retries: int = 2, backoff_s: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """Transport·원장·단가와 재시도 설정을 저장한다."""
        self._transport = transport
        self._ledger = ledger
        self._pricing = pricing
        self._token_counter = token_counter
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._backoff_s = backoff_s
        self._sleep = sleep
        self._clock = clock

    # ─────────────────────────────────────────────
    # 텍스트 채팅 호출
    # - _call 에 response_format=None 으로 위임
    # ─────────────────────────────────────────────
    def chat(self, *, purpose: str, messages: Sequence[Mapping[str, str]], model: str | None = None,
             max_tokens: int = 512, temperature: float = 0.0, seed: int | None = None,
             ref_type: str | None = None, ref_id: str | None = None,
             deadline: float | None = None) -> LLMResult:
        """텍스트 응답 채팅을 호출한다."""
        return self._call(purpose=purpose, messages=messages, model=model, max_tokens=max_tokens,
                          temperature=temperature, seed=seed, response_format=None,
                          ref_type=ref_type, ref_id=ref_id, deadline=deadline)

    # ─────────────────────────────────────────────
    # JSON 스키마 채팅 호출
    # - strict json_schema response_format (04 spec 4.2, test J1)
    # - 파싱 실패·비객체 → LLMResponseFormatError (비용은 이미 committed)
    # ─────────────────────────────────────────────
    def chat_json(self, *, purpose: str, messages: Sequence[Mapping[str, str]],
                  json_schema: Mapping[str, Any], schema_name: str, model: str | None = None,
                  max_tokens: int = 512, temperature: float = 0.0, seed: int | None = None,
                  ref_type: str | None = None, ref_id: str | None = None,
                  deadline: float | None = None) -> LLMResult:
        """JSON 스키마 응답을 요청하고 파싱한 dict 를 data 에 담아 반환한다."""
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

    # ─────────────────────────────────────────────
    # 예약 → 호출·재시도 → 확정/실패 공통 절차
    # - 입력 검증 실패 시 예약 없음 (test L9, L10)
    # - 추정 비용 = 입력 토큰 추정 + max_tokens 를 출력으로 가정 — 상한 기준 예약 (test L2)
    # - deadline 이 있으면 timeout 을 남은 시간으로 줄이고, 백오프가 deadline 을 넘으면 재시도 안 함 (test L11~L13)
    # - 예상 밖 예외는 원장 fail 후 원 예외 재발생 (test L8)
    # ─────────────────────────────────────────────
    def _call(self, *, purpose: str, messages: Sequence[Mapping[str, str]], model: str | None,
              max_tokens: int, temperature: float, seed: int | None,
              response_format: Mapping[str, Any] | None, ref_type: str | None, ref_id: str | None,
              deadline: float | None) -> LLMResult:
        # 1. 입력 검증(실패 시 예약 없음)
        """04 spec 4.1 처리 순서대로 비용 예약·호출·확정을 수행한다.

        예약을 먼저 해 두어야 동시에 여러 호출이 들어와도 누적+예약 기준으로 하드캡을 넘지 않는다.
        """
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


# ─────────────────────────────────────────────
# 기본 LLMClient 생성
# - 키 없으면 ConfigError, 원장 엔진은 sqlite_immediate=True (예약 직렬화)
# - 캐시하지 않음 — 호출 측이 보관
# ─────────────────────────────────────────────
def get_llm_client() -> LLMClient:
    """설정·단가·앱 DB 원장으로 실제 OpenAI 클라이언트를 만든다."""
    settings = get_settings()
    api_key = settings.require_openai_api_key()
    pricing = load_pricing()
    ledger = CostLedger(make_session_factory(make_engine(settings.app_db_url, sqlite_immediate=True)), pricing)
    return LLMClient(transport=OpenAITransport(api_key), ledger=ledger, pricing=pricing)
