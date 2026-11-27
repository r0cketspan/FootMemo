# -*- coding: utf-8 -*-
"""Memory 모델(베이스 Qwen 4bit + 선택적 LoRA 어댑터) 로드·생성 — Memory 서버(13)와 평가 in-process 경로(21)가 쓴다(FR-19, A11).

원칙: torch/unsloth/peft 는 MemoryModel.load·generate 안에서만 import 한다(모듈 import 는 가볍게).
어댑터 경로가 잘못되면 로드 전에 AdapterLoadError — 서버는 기동 실패로 드러난다(arch 9장).
생성은 greedy 고정(재현성, NFR-03). Canonical 을 import 하지 않는다(arch 2장 규칙 2).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from footmemo.training.data import render_chat

MAX_SEQ_LENGTH = 1024


# ─────────────────────────────────────────────
# 어댑터 경로 오류
# - 13 test #9, #10
# ─────────────────────────────────────────────
class AdapterLoadError(RuntimeError):
    """어댑터 디렉터리·adapter_config.json 이 없다."""
    pass


# ─────────────────────────────────────────────
# 생성 설정
# - max_new_tokens 기본 128 (D26, OOM 시 축소 — arch 9장)
# - greedy 고정 — do_sample=False (NFR-03)
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class GenerationConfig:
    """Memory 생성 설정."""
    max_new_tokens: int = 128
    # greedy 고정(do_sample=False, temperature 미사용) — 재현성(NFR-03)


# ─────────────────────────────────────────────
# model_version 문자열 결정
# - 어댑터 없음 = 베이스 모델 ID, 있음 = '<베이스>+<run_id>' (02 spec 3.7 권장 형식, 13 test #11)
# ─────────────────────────────────────────────
def model_version_for(base_model: str, adapter_path: Path | None) -> str:
    """베이스 모델과 어댑터 경로로 model_version 을 만든다.

    어댑터 경로는 models/memory/<run_id>/adapter 규약이므로 부모 디렉터리 이름이 run_id 다.
    """
    if adapter_path is None:
        return base_model
    return f"{base_model}+{Path(adapter_path).parent.name}"


# ─────────────────────────────────────────────
# 어댑터 경로 사전 검증
# - GPU 로드 전에 실패시켜 원인을 명확히 (13 test #9)
# ─────────────────────────────────────────────
def validate_adapter_path(adapter_path: Path) -> None:
    """어댑터 디렉터리와 adapter_config.json 존재를 확인한다."""
    adapter_path = Path(adapter_path)
    if not adapter_path.is_dir():
        raise AdapterLoadError(f"어댑터 디렉터리 없음: {adapter_path}")
    if not (adapter_path / "adapter_config.json").is_file():
        raise AdapterLoadError(f"adapter_config.json 없음: {adapter_path}")


# ─────────────────────────────────────────────
# 로드된 Memory 모델
# - 서버·평가가 같은 생성 함수를 공유 (A11)
# ─────────────────────────────────────────────
class MemoryModel:
    """모델·토크나이저·버전·생성 설정을 묶은 추론 객체."""
    # ─────────────────────────────────────────────
    # 모델 객체 보관
    # ─────────────────────────────────────────────
    def __init__(self, model, tokenizer, model_version: str, gen: GenerationConfig) -> None:
        """로드된 모델과 토크나이저를 저장한다."""
        self.model = model
        self.tokenizer = tokenizer
        self._version = model_version
        self.gen = gen

    # ─────────────────────────────────────────────
    # 베이스 + 어댑터 로드
    # - unsloth 를 transformers/peft 보다 먼저 import (unsloth 패치 적용 순서)
    # - 4bit 로드, max_seq_length=MAX_SEQ_LENGTH (FR-15, NFR-01 8GB)
    # ─────────────────────────────────────────────
    @classmethod
    def load(cls, base_model: str, adapter_path: Path | None, gen: GenerationConfig) -> "MemoryModel":
        """베이스 모델을 4bit 로 올리고, 어댑터가 있으면 PEFT 로 붙인다."""
        if adapter_path is not None:
            validate_adapter_path(adapter_path)
        from unsloth import FastLanguageModel  # transformers/peft 보다 먼저

        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=base_model, max_seq_length=MAX_SEQ_LENGTH, load_in_4bit=True, dtype=None)
        if adapter_path is not None:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, str(adapter_path))
        FastLanguageModel.for_inference(model)
        return cls(model, tokenizer, model_version_for(base_model, adapter_path), gen)

    # ─────────────────────────────────────────────
    # 질문 → 채팅 프롬프트
    # - 학습과 동일한 render_chat 사용 — 학습/추론 템플릿 불일치 방지 (13 test #12)
    # ─────────────────────────────────────────────
    def build_prompt(self, question: str) -> str:
        """질문을 user 메시지 하나로 채팅 템플릿에 넣는다."""
        return render_chat(self.tokenizer, [{"role": "user", "content": question}], add_generation_prompt=True)

    # ─────────────────────────────────────────────
    # 단일 질문 생성
    # - inference_mode + greedy, 프롬프트 토큰을 제외한 생성분만 디코드
    # ─────────────────────────────────────────────
    def generate(self, question: str) -> str:
        """질문에 대한 답변 텍스트를 생성한다."""
        import torch

        inputs = self.tokenizer(self.build_prompt(question), return_tensors="pt",
                                add_special_tokens=False).to(self.model.device)
        with torch.inference_mode():
            output = self.model.generate(**inputs, max_new_tokens=self.gen.max_new_tokens, do_sample=False)
        return self.tokenizer.decode(output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()

    # ─────────────────────────────────────────────
    # 여러 질문 생성
    # - 순차 처리 — 8GB VRAM 에서 배치 OOM 회피
    # ─────────────────────────────────────────────
    def generate_batch(self, questions: list[str]) -> list[str]:
        """질문 목록을 하나씩 생성한다."""
        return [self.generate(q) for q in questions]

    # ─────────────────────────────────────────────
    # model_version 조회
    # ─────────────────────────────────────────────
    @property
    def version(self) -> str:
        """model_version 문자열."""
        return self._version
