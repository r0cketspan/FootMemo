"""Memory 모델(베이스 Qwen 4bit + 선택적 LoRA 어댑터) 로드·생성. torch/unsloth 는 MemoryModel.load 안에서만 import 한다."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from footmemo.training.data import render_chat

MAX_SEQ_LENGTH = 1024


class AdapterLoadError(RuntimeError):
    pass


@dataclass(frozen=True)
class GenerationConfig:
    max_new_tokens: int = 128
    # greedy 고정(do_sample=False, temperature 미사용) — 재현성(NFR-03)


def model_version_for(base_model: str, adapter_path: Path | None) -> str:
    if adapter_path is None:
        return base_model
    return f"{base_model}+{Path(adapter_path).parent.name}"


def validate_adapter_path(adapter_path: Path) -> None:
    adapter_path = Path(adapter_path)
    if not adapter_path.is_dir():
        raise AdapterLoadError(f"어댑터 디렉터리 없음: {adapter_path}")
    if not (adapter_path / "adapter_config.json").is_file():
        raise AdapterLoadError(f"adapter_config.json 없음: {adapter_path}")


class MemoryModel:
    def __init__(self, model, tokenizer, model_version: str, gen: GenerationConfig) -> None:
        self.model = model
        self.tokenizer = tokenizer
        self._version = model_version
        self.gen = gen

    @classmethod
    def load(cls, base_model: str, adapter_path: Path | None, gen: GenerationConfig) -> "MemoryModel":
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

    def build_prompt(self, question: str) -> str:
        return render_chat(self.tokenizer, [{"role": "user", "content": question}], add_generation_prompt=True)

    def generate(self, question: str) -> str:
        import torch

        inputs = self.tokenizer(self.build_prompt(question), return_tensors="pt",
                                add_special_tokens=False).to(self.model.device)
        with torch.inference_mode():
            output = self.model.generate(**inputs, max_new_tokens=self.gen.max_new_tokens, do_sample=False)
        return self.tokenizer.decode(output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()

    def generate_batch(self, questions: list[str]) -> list[str]:
        return [self.generate(q) for q in questions]

    @property
    def version(self) -> str:
        return self._version
