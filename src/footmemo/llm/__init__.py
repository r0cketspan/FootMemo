# -*- coding: utf-8 -*-
"""OpenAI 공통 래퍼 공개 API — 모든 OpenAI 호출은 이 패키지만 한다(arch 2장 규칙 3).

다른 모듈은 openai 를 직접 import 하지 않고 여기서 재노출한 이름만 쓴다 → 비용 하드캡 우회 불가(A3).
"""
from footmemo.llm.client import (
    LLMCallError,
    LLMClient,
    LLMError,
    LLMResponseFormatError,
    LLMResult,
    get_llm_client,
)
from footmemo.llm.cost import CostCapExceeded, PricingError

__all__ = ["CostCapExceeded", "LLMCallError", "LLMClient", "LLMError", "LLMResponseFormatError",
           "LLMResult", "PricingError", "get_llm_client"]
