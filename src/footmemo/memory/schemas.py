# -*- coding: utf-8 -*-
"""Memory API 계약(FR-19, arch 7.3) — Memory 서버(13)가 구현하고 메인 API·Executive(14)가 소비한다.

원칙: 메인 API 가 import 하므로 torch/transformers 금지(규칙 1 전이 검사 대상).
클라이언트는 연결 실패·timeout·비200·스키마 위반을 모두 memory_unavailable 로 취급(02 spec 3.7).
pydantic(v2) 만 의존. 모델 클래스에는 docstring 을 두지 않는다 — OpenAPI description 에 노출되기 때문.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MEMORY_API_PREFIX = "/api/v1/memory"
MEMORY_QUERY_PATH = f"{MEMORY_API_PREFIX}/query"
MEMORY_HEALTH_PATH = f"{MEMORY_API_PREFIX}/health"
MAX_QUESTION_CHARS = 2000


# ─────────────────────────────────────────────
# Memory 질의 요청
# - extra=forbid — 알 수 없는 필드는 422 (test M4)
# - question: 앞뒤 공백 strip 후 1~MAX_QUESTION_CHARS 자 (test M1~M3)
# ─────────────────────────────────────────────
class MemoryQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                               max_length=MAX_QUESTION_CHARS)]


# ─────────────────────────────────────────────
# Memory 질의 응답
# - answer 빈 문자열 허용 (모델 출력 그대로, strip 만, test M5)
# - model_version 은 불투명 문자열, 소비 측은 그대로 저장
# ─────────────────────────────────────────────
class MemoryQueryResponse(BaseModel):
    answer: Annotated[str, StringConstraints(strip_whitespace=True)]
    model_version: str = Field(min_length=1)


# ─────────────────────────────────────────────
# Memory health 응답
# - status 는 'ok' 만 — 모델 로드 완료 후에만 서버가 요청을 받으므로 (test M6)
# ─────────────────────────────────────────────
class MemoryHealthResponse(BaseModel):
    status: Literal["ok"]
    model_version: str = Field(min_length=1)
