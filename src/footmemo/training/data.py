# -*- coding: utf-8 -*-
"""학습 입력(messages JSONL) 검증·렌더링·데이터셋 구성 — 학습 CLI(train.py)와 Memory 모델(memory.model)이 쓴다(FR-11, FR-15).

원칙: 학습 입력은 엄격하게 검사한다(깨진 줄을 무시하지 않음 — 02 iter_jsonl 과 다름).
torch 없이 import 가능, 토크나이저는 인자로 받고 datasets 는 build_dataset 안에서만 import 한다.
학습과 추론이 같은 render_chat 을 써서 채팅 템플릿 불일치를 막는다.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import datasets

logger = logging.getLogger(__name__)

ROLES = ("system", "user", "assistant")


# ─────────────────────────────────────────────
# 학습 입력 형식 오류
# - 메시지에 경로:줄 번호 포함 (12 test #6)
# ─────────────────────────────────────────────
class DataFormatError(ValueError):
    """messages JSONL 형식 위반."""
    pass


# ─────────────────────────────────────────────
# 데이터셋 토큰 통계
# - truncated: max_seq_len 초과 행 수 (12 test #7)
# - run_meta·summary 에 기록 (NFR-03)
# ─────────────────────────────────────────────
@dataclass
class DataStats:
    """렌더링 후 토큰 길이 통계."""
    n_rows: int
    truncated: int
    max_tokens: int
    mean_tokens: float
    total_tokens: int


# ─────────────────────────────────────────────
# messages 한 행 검증
# - role ∈ ROLES, content 비어 있지 않은 문자열, 마지막은 assistant, user 최소 1개
# ─────────────────────────────────────────────
def _validate(obj: object) -> str | None:
    """위반 사유 문자열, 정상이면 None."""
    if not isinstance(obj, dict) or not isinstance(obj.get("messages"), list):
        return "{\"messages\": [...]} 형식이 아님"
    messages = obj["messages"]
    if not messages:
        return "messages 가 비어 있음"
    for i, msg in enumerate(messages):
        if not isinstance(msg, dict):
            return f"messages[{i}] 가 객체가 아님"
        if msg.get("role") not in ROLES:
            return f"messages[{i}].role 이 {ROLES} 중 하나가 아님: {msg.get('role')!r}"
        content = msg.get("content")
        if not isinstance(content, str) or not content.strip():
            return f"messages[{i}].content 가 비어 있지 않은 문자열이 아님"
    if messages[-1]["role"] != "assistant":
        return "마지막 메시지 role 이 assistant 가 아님"
    if not any(m["role"] == "user" for m in messages):
        return "user 메시지 없음"
    return None


# ─────────────────────────────────────────────
# messages JSONL 엄격 로드
# - 깨진 줄·형식 위반 → DataFormatError(경로:줄), 빈 파일도 오류 (12 test #5, #6)
# - 학습 데이터 손상을 조용히 넘기면 결과 해석이 틀어지므로 무시하지 않는다
# ─────────────────────────────────────────────
def load_messages_jsonl(path: Path) -> list[list[dict]]:
    """학습 입력은 엄격하게 검사한다(깨진 줄을 무시하지 않음). 빈 줄만 건너뛴다."""
    path = Path(path)
    rows: list[list[dict]] = []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except ValueError as exc:
                raise DataFormatError(f"{path}:{lineno}: JSON 파싱 실패: {exc}") from None
            reason = _validate(obj)
            if reason is not None:
                raise DataFormatError(f"{path}:{lineno}: {reason}")
            rows.append(obj["messages"])
    if not rows:
        raise DataFormatError(f"{path}: 행이 없음")
    return rows


# ─────────────────────────────────────────────
# 채팅 템플릿 렌더링
# - Memory 서버(13)·val EM 생성도 같은 함수 사용 — 학습/추론 프롬프트 일치
# ─────────────────────────────────────────────
def render_chat(tokenizer, messages: list[dict], *, add_generation_prompt: bool = False) -> str:
    """system 메시지가 없으면 Qwen 템플릿 기본 system 이 삽입된다. Memory 서버(13)도 같은 방식으로 프롬프트를 만든다."""
    return tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=add_generation_prompt)


# ─────────────────────────────────────────────
# datasets.Dataset 구성 + 통계
# - max_seq_len 초과 행은 경고만 (학습 시 잘림, 12 test #7)
# - datasets 지연 import
# ─────────────────────────────────────────────
def build_dataset(rows: list[list[dict]], tokenizer, max_seq_len: int) -> tuple["datasets.Dataset", DataStats]:
    """행들을 텍스트로 렌더링해 Dataset 과 토큰 통계를 만든다."""
    import datasets

    texts = [render_chat(tokenizer, messages) for messages in rows]
    lengths = [len(tokenizer.encode(text, add_special_tokens=False)) for text in texts]
    truncated = sum(1 for n in lengths if n > max_seq_len)
    if truncated:
        logger.warning("max_seq_len(%d) 초과 %d행 — 학습 시 잘림", max_seq_len, truncated)
    total = sum(lengths)
    stats = DataStats(n_rows=len(texts), truncated=truncated, max_tokens=max(lengths, default=0),
                      mean_tokens=round(total / len(lengths), 2) if lengths else 0.0, total_tokens=total)
    return datasets.Dataset.from_dict({"text": texts}), stats
