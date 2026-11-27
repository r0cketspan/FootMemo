"""Memory API 계약(FR-19, arch 7.3). 메인 API가 import 하므로 torch/transformers 금지."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

MEMORY_API_PREFIX = "/api/v1/memory"
MEMORY_QUERY_PATH = f"{MEMORY_API_PREFIX}/query"
MEMORY_HEALTH_PATH = f"{MEMORY_API_PREFIX}/health"
MAX_QUESTION_CHARS = 2000


class MemoryQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                               max_length=MAX_QUESTION_CHARS)]


class MemoryQueryResponse(BaseModel):
    answer: Annotated[str, StringConstraints(strip_whitespace=True)]
    model_version: str = Field(min_length=1)


class MemoryHealthResponse(BaseModel):
    status: Literal["ok"]
    model_version: str = Field(min_length=1)
