# -*- coding: utf-8 -*-
"""`footmemo train` — Unsloth 4bit QLoRA SFT 학습 CLI(FR-15~17, D16).

원칙: GPU 락("train")을 잡은 뒤에만 학습한다(NFR-02). run 디렉터리는 덮어쓰지 않고 run_id 단위로 새로 만든다(A10).
실패(OOM·중단·예외)는 summary.json·metrics 에 기록을 남긴 뒤 TrainingError(exit_code) 로 올린다 —
OOM 이면 다음 시도 설정(max_seq_len 1024→512, 필요 시 rank 16→8)을 제안한다(FR-16, arch 9장).
어댑터는 adapter.tmp 에 저장 후 rename(원자적). torch/unsloth/trl 은 함수 안에서만 import 한다
(GPU 경계 함수는 테스트에서 monkeypatch).
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import shutil
import sys
import unicodedata
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path

from footmemo.common.config import load_yaml
from footmemo.common.gpu_lock import acquire_gpu_lock
from footmemo.common.io import atomic_write_json
from footmemo.common.paths import get_paths
from footmemo.common.runmeta import collect_run_meta, utc_now_iso, write_run_meta
from footmemo.common.seed import set_seed
from footmemo.training.data import DataFormatError, DataStats, build_dataset, load_messages_jsonl, render_chat
from footmemo.training.metrics import MetricsWriter, make_metrics_callback

logger = logging.getLogger(__name__)

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_OOM, EXIT_NO_CUDA, EXIT_INTERRUPTED = 0, 1, 2, 5, 6, 130
RUN_ID_RE = re.compile(r"^[a-z0-9-]+$")
QWEN_INSTRUCTION_PART = "<|im_start|>user\n"
QWEN_RESPONSE_PART = "<|im_start|>assistant\n"


# ---------------------------------------------------------------- config

# ─────────────────────────────────────────────
# 설정 dict 키 검증
# - 모르는 키·누락 키 모두 ValueError (12 test #2)
# ─────────────────────────────────────────────
def _from_dict(cls, d: object, where: str):
    """d 가 dataclass cls 의 필드와 정확히 같은 키를 갖는지 검사한다.

    오타 키를 조용히 무시하면 의도와 다른 하이퍼파라미터로 학습하게 되므로 엄격히 거부한다.
    """
    if not isinstance(d, dict):
        raise ValueError(f"{where}: mapping 이어야 합니다")
    names = {f.name for f in fields(cls)}
    unknown = sorted(set(d) - names)
    missing = sorted(names - set(d))
    if unknown:
        raise ValueError(f"{where}: 모르는 키 {unknown}")
    if missing:
        raise ValueError(f"{where}: 누락 키 {missing}")
    return d


# ─────────────────────────────────────────────
# LoRA 설정
# - r·alpha·dropout·target_modules (FR-15, OOM 시 r 16→8 — FR-16)
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class LoraConfig:
    """LoRA 어댑터 하이퍼파라미터."""
    r: int
    alpha: int
    dropout: float
    target_modules: tuple[str, ...]


# ─────────────────────────────────────────────
# SFT 학습 인자
# - configs/training.yaml train 절과 1:1
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class TrainArgs:
    """SFTConfig 로 넘기는 학습 인자."""
    per_device_train_batch_size: int
    gradient_accumulation_steps: int
    num_train_epochs: float
    learning_rate: float
    optim: str
    gradient_checkpointing: str
    lr_scheduler_type: str
    warmup_steps: int
    logging_steps: int
    eval_steps: int
    save_strategy: str
    seed: int
    train_on_responses_only: bool


# ─────────────────────────────────────────────
# 체크포인트 val EM 설정
# - 표본 수·생성 길이 상한
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class ValEmConfig:
    """체크포인트별 val EM 측정 설정."""
    max_samples: int
    max_new_tokens: int


# ─────────────────────────────────────────────
# 기본 데이터 경로
# - CLI --train/--val 미지정 시 사용
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class DataConfig:
    """기본 train/val 파일 경로."""
    train_path: str
    val_path: str


# ─────────────────────────────────────────────
# 학습 설정 전체
# - configs/training.yaml 로 관리 (FR-15)
# ─────────────────────────────────────────────
@dataclass(frozen=True)
class TrainConfig:
    """학습 설정 최상위."""
    model_name: str
    load_in_4bit: bool
    max_seq_len: int
    lora: LoraConfig
    train: TrainArgs
    val_em: ValEmConfig
    data: DataConfig

    # ─────────────────────────────────────────────
    # dict → TrainConfig
    # - 절마다 _from_dict 로 키 검증
    # ─────────────────────────────────────────────
    @staticmethod
    def from_dict(d: dict) -> "TrainConfig":
        """YAML dict 를 검증해 TrainConfig 로 만든다."""
        top = _from_dict(TrainConfig, d, "training")
        lora = dict(_from_dict(LoraConfig, top["lora"], "lora"))
        lora["target_modules"] = tuple(lora["target_modules"])
        return TrainConfig(
            model_name=top["model_name"], load_in_4bit=top["load_in_4bit"], max_seq_len=top["max_seq_len"],
            lora=LoraConfig(**lora),
            train=TrainArgs(**_from_dict(TrainArgs, top["train"], "train")),
            val_em=ValEmConfig(**_from_dict(ValEmConfig, top["val_em"], "val_em")),
            data=DataConfig(**_from_dict(DataConfig, top["data"], "data")),
        )


# ─────────────────────────────────────────────
# training.yaml 로드
# - 기본 configs/training.yaml (12 test #1)
# ─────────────────────────────────────────────
def load_train_config(path: Path | None = None) -> TrainConfig:
    """학습 설정 파일을 읽어 TrainConfig 로 만든다."""
    return TrainConfig.from_dict(load_yaml(path if path is not None else get_paths().configs / "training.yaml"))


# ─────────────────────────────────────────────
# run_id 생성
# - '<YYYYmmdd-HHMMSS>-<tag>', tag 는 [a-z0-9-] (12 test #3)
# ─────────────────────────────────────────────
def make_run_id(tag: str, now: datetime | None = None) -> str:
    """시각과 tag 로 run_id 를 만든다."""
    if not RUN_ID_RE.match(tag):
        raise ValueError(f"tag 는 [a-z0-9-]만 허용: {tag!r}")
    return f"{(now or datetime.now()).strftime('%Y%m%d-%H%M%S')}-{tag}"


# ─────────────────────────────────────────────
# OOM 시 다음 설정 제안
# - max_seq_len 먼저 512 로, 이미 512 이하면 lora.r 8 로 (FR-16, 12 test #4)
# ─────────────────────────────────────────────
def oom_suggestion(cfg: TrainConfig) -> str | None:
    """OOM 후 다음 시도에 쓸 설정 변경을 제안한다. 더 줄일 게 없으면 None."""
    if cfg.max_seq_len > 512:
        return f"max_seq_len {cfg.max_seq_len}→512"
    if cfg.lora.r > 8:
        return f"lora.r {cfg.lora.r}→8 (alpha {2 * 8})"
    return None


# ---------------------------------------------------------------- val EM

# ─────────────────────────────────────────────
# val EM 정규화
# - NFKC + casefold + 공백·구두점 제거
# - 21 평가 지표와 별개
# ─────────────────────────────────────────────
def normalize_answer(s: str) -> str:
    """12 내부 val EM 전용(val_em_normalized_exact). 21 평가 지표와 별개."""
    s = unicodedata.normalize("NFKC", s).casefold()
    return "".join(ch for ch in s if not ch.isspace() and not unicodedata.category(ch).startswith("P"))


# ─────────────────────────────────────────────
# 정규화 후 일치
# - 12 test #20
# ─────────────────────────────────────────────
def exact_match(pred: str, gold: str) -> bool:
    """정규화한 예측과 정답이 같은지 반환한다."""
    return normalize_answer(pred) == normalize_answer(gold)


# ─────────────────────────────────────────────
# val 질문 답변 생성
# - 학습과 같은 render_chat, greedy — Memory 서버 생성과 동일 조건
# ─────────────────────────────────────────────
def generate_answers(model, tokenizer, questions: list[str], max_new_tokens: int) -> list[str]:
    """질문 목록에 대해 현재 어댑터로 답변을 생성한다."""
    from unsloth import FastLanguageModel

    FastLanguageModel.for_inference(model)
    answers = []
    for question in questions:
        prompt = render_chat(tokenizer, [{"role": "user", "content": question}], add_generation_prompt=True)
        inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
        output = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        answers.append(tokenizer.decode(output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip())
    return answers


# ─────────────────────────────────────────────
# messages → (질문, 정답)
# - 마지막 assistant 앞의 마지막 user 를 질문으로
# ─────────────────────────────────────────────
def _qa_pairs(rows: list[list[dict]]) -> list[tuple[str, str]]:
    """각 행에서 (질문, 정답) 쌍을 뽑는다."""
    pairs = []
    for messages in rows:
        user = [m["content"] for m in messages[:-1] if m["role"] == "user"]
        pairs.append((user[-1], messages[-1]["content"]))
    return pairs


# ─────────────────────────────────────────────
# 체크포인트 디렉터리 목록
# - checkpoint-<숫자> 만, step 오름차순
# ─────────────────────────────────────────────
def _checkpoint_dirs(ckpt_root: Path) -> list[Path]:
    """체크포인트 디렉터리를 step 순으로 반환한다."""
    found = []
    for p in ckpt_root.glob("checkpoint-*"):
        suffix = p.name.split("-", 1)[1]
        if p.is_dir() and suffix.isdigit():
            found.append((int(suffix), p))
    return [p for _, p in sorted(found)]


# ─────────────────────────────────────────────
# 체크포인트별 val EM
# - 체크포인트 어댑터를 추가 로드 → 측정 → default 로 복귀 후 삭제
# - 기록 step 은 global_step(비감소) — metrics.jsonl 계약 유지 (FR-17)
# ─────────────────────────────────────────────
def _eval_checkpoints(model, tokenizer, ckpt_root: Path, val_rows: list[list[dict]], cfg: TrainConfig,
                      writer: MetricsWriter, global_step: int, max_steps: int) -> list[dict]:
    """각 체크포인트의 val EM 을 측정해 기록하고 결과 목록을 반환한다.

    Loss 만으로 지식 습득을 판단하지 않기 위해(NFR-13) 체크포인트별 정답률을 함께 남긴다.
    """
    pairs = _qa_pairs(val_rows)[: cfg.val_em.max_samples]
    results = []
    for ckpt in _checkpoint_dirs(ckpt_root):
        step = int(ckpt.name.split("-", 1)[1])
        name = f"ckpt{step}"
        model.load_adapter(str(ckpt), adapter_name=name)
        model.set_adapter(name)
        preds = generate_answers(model, tokenizer, [q for q, _ in pairs], cfg.val_em.max_new_tokens)
        val_em = round(sum(exact_match(p, g) for p, (_, g) in zip(preds, pairs)) / len(pairs), 4)
        epoch = _checkpoint_epoch(ckpt)
        writer.write({"type": "checkpoint", "step": global_step, "checkpoint": ckpt.name, "checkpoint_step": step,
                      "epoch": epoch, "val_em": val_em, "val_n": len(pairs), "max_steps": max_steps})
        results.append({"checkpoint": ckpt.name, "step": step, "val_em": val_em, "val_n": len(pairs)})
        model.set_adapter("default")
        model.delete_adapter(name)
    return results


# ─────────────────────────────────────────────
# 체크포인트 epoch 조회
# - trainer_state.json 없음·손상 → None
# ─────────────────────────────────────────────
def _checkpoint_epoch(ckpt: Path) -> float | None:
    """체크포인트의 epoch 값을 읽는다."""
    import json

    try:
        return json.loads((ckpt / "trainer_state.json").read_text(encoding="utf-8")).get("epoch")
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- GPU 경계(테스트에서 monkeypatch)

# ─────────────────────────────────────────────
# 학습 실패 예외
# - exit_code: 2 사용법, 5 OOM, 6 GPU 없음, 130 중단, 1 기타
# - run_dir_created 면 CLI 가 run_id 를 출력 — 사용자가 기록 위치를 찾게
# ─────────────────────────────────────────────
class TrainingError(Exception):
    """학습 실패. 종료코드와 run 디렉터리 생성 여부를 담는다."""
    # ─────────────────────────────────────────────
    # 종료코드·메시지 저장
    # ─────────────────────────────────────────────
    def __init__(self, exit_code: int, message: str, *, run_dir_created: bool) -> None:
        """종료코드·메시지·run 디렉터리 생성 여부를 저장한다."""
        super().__init__(message)
        self.exit_code = exit_code
        self.run_dir_created = run_dir_created


# ─────────────────────────────────────────────
# GPU 런타임 초기화
# - unsloth 를 transformers/trl 보다 먼저 import (패치 순서)
# - CUDA 없음 → EXIT_NO_CUDA
# ─────────────────────────────────────────────
def _init_runtime() -> dict:
    """unsloth 를 transformers/trl 보다 먼저 import(torch 도 여기서 로드)하고 CUDA 를 확인한다."""
    import unsloth  # noqa: F401
    import torch
    from unsloth import is_bfloat16_supported

    if not torch.cuda.is_available():
        raise TrainingError(EXIT_NO_CUDA, "GPU 없음", run_dir_created=False)
    torch.cuda.reset_peak_memory_stats()
    return {"bf16": bool(is_bfloat16_supported()), "gpu_name": torch.cuda.get_device_name(0)}


# ─────────────────────────────────────────────
# TensorBoard writer 생성
# - logdir = experiments/<run_id>/tb (NFR-17)
# ─────────────────────────────────────────────
def _make_tb_writer(tb_dir: Path):
    """TensorBoard SummaryWriter 를 만든다."""
    from torch.utils.tensorboard import SummaryWriter

    return SummaryWriter(log_dir=str(tb_dir))


# ─────────────────────────────────────────────
# 베이스 4bit 로드 + LoRA 부착
# - FR-15 QLoRA 고정 (D16)
# ─────────────────────────────────────────────
def _load_model(cfg: TrainConfig):
    """베이스 모델을 로드하고 LoRA 어댑터를 붙인다."""
    from unsloth import FastLanguageModel

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=cfg.model_name, max_seq_length=cfg.max_seq_len, load_in_4bit=cfg.load_in_4bit, dtype=None)
    model = FastLanguageModel.get_peft_model(
        model, r=cfg.lora.r, lora_alpha=cfg.lora.alpha, target_modules=list(cfg.lora.target_modules),
        lora_dropout=cfg.lora.dropout, bias="none", use_gradient_checkpointing=cfg.train.gradient_checkpointing,
        random_state=cfg.train.seed, max_seq_length=cfg.max_seq_len)
    return model, tokenizer


# ─────────────────────────────────────────────
# SFTTrainer 구성
# - report_to=none — 기록은 MetricsWriter 가 담당 (W&B 미사용, NFR-17)
# - train_on_responses_only 없으면 경고 후 전체 토큰 loss 로 진행 (D26)
# ─────────────────────────────────────────────
def _make_trainer(cfg: TrainConfig, model, tokenizer, train_ds, eval_ds, *, output_dir: Path,
                  max_steps: int | None, bf16: bool, callback):
    """(trainer, train_on_responses_only 적용 여부)."""
    from trl import SFTConfig, SFTTrainer

    t = cfg.train
    args = SFTConfig(
        output_dir=str(output_dir), per_device_train_batch_size=t.per_device_train_batch_size,
        gradient_accumulation_steps=t.gradient_accumulation_steps, num_train_epochs=t.num_train_epochs,
        max_steps=max_steps if max_steps is not None else -1, learning_rate=t.learning_rate, optim=t.optim,
        lr_scheduler_type=t.lr_scheduler_type, warmup_steps=t.warmup_steps, logging_steps=t.logging_steps,
        eval_strategy="steps" if eval_ds is not None else "no", eval_steps=t.eval_steps,
        save_strategy=t.save_strategy, seed=t.seed, bf16=bf16, fp16=not bf16, report_to="none",
        dataset_text_field="text", max_length=cfg.max_seq_len, packing=False,
        include_num_input_tokens_seen=True)
    trainer = SFTTrainer(model=model, processing_class=tokenizer, train_dataset=train_ds, eval_dataset=eval_ds,
                         args=args, callbacks=[callback])
    applied = False
    if t.train_on_responses_only:
        try:
            from unsloth.chat_templates import train_on_responses_only
        except ImportError:
            logger.warning("unsloth.chat_templates.train_on_responses_only 없음 — 전체 토큰 loss 로 진행")
        else:
            trainer = train_on_responses_only(trainer, instruction_part=QWEN_INSTRUCTION_PART,
                                              response_part=QWEN_RESPONSE_PART)
            applied = True
    return trainer, applied


# ─────────────────────────────────────────────
# peak VRAM 할당·예약
# - torch 미로드면 (None, None)
# ─────────────────────────────────────────────
def _vram_peaks() -> tuple[float | None, float | None]:
    """peak 할당·예약 VRAM(MiB)을 반환한다."""
    torch = sys.modules.get("torch")
    if torch is None or not torch.cuda.is_available():
        return None, None
    return (round(torch.cuda.max_memory_allocated() / 2**20, 1),
            round(torch.cuda.max_memory_reserved() / 2**20, 1))


# ─────────────────────────────────────────────
# 루트 기준 상대경로
# ─────────────────────────────────────────────
def _rel(path: Path) -> str:
    """경로를 프로젝트 루트 기준 상대경로로 표시한다."""
    try:
        return str(Path(path).resolve().relative_to(get_paths().root.resolve()))
    except ValueError:
        return str(path)


# ---------------------------------------------------------------- 학습

# ─────────────────────────────────────────────
# 학습 진입점 (GPU 락 보유)
# - acquire_gpu_lock('train') 실패 시 GpuLockError 그대로 (12 test #21)
# - 락은 성공·실패 모두 해제
# ─────────────────────────────────────────────
def run_training(cfg: TrainConfig, *, train_path: Path, val_path: Path | None, run_id: str,
                 max_steps: int | None = None, resume: bool = False, config_path: Path | None = None) -> dict:
    """성공 시 summary 반환. 실패는 기록을 남긴 뒤 TrainingError(exit_code) 로 올린다. GpuLockError 는 그대로."""
    lock = acquire_gpu_lock("train")
    try:
        return _run_locked(cfg, train_path=train_path, val_path=val_path, run_id=run_id, max_steps=max_steps,
                           resume=resume, config_path=config_path)
    finally:
        lock.release()


# ─────────────────────────────────────────────
# 락 보유 상태의 학습 본체
# - run 디렉터리 존재 시 덮어쓰기 금지, resume 은 어댑터 미저장 run 만 (12 test #22)
# - 데이터 오류는 run 디렉터리를 만들기 전에 실패
# - 어댑터 adapter.tmp → os.replace (원자적, 12 test G2)
# - OOM → 제안 포함 EXIT_OOM, Ctrl+C → 마지막 체크포인트 안내 EXIT_INTERRUPTED (12 test #23, #24)
# ─────────────────────────────────────────────
def _run_locked(cfg: TrainConfig, *, train_path: Path, val_path: Path | None, run_id: str,
                max_steps: int | None, resume: bool, config_path: Path | None) -> dict:
    """데이터 검증 → 모델 로드 → 학습 → 어댑터 저장 → 체크포인트 val EM → summary 기록.

    실패해도 summary.json 과 metrics 마지막 status 줄을 남겨 관리자 화면·사용자가 원인을 볼 수 있게 한다.
    """
    paths = get_paths()
    exp = paths.experiments / run_id
    out = paths.memory_models / run_id
    adapter_dir = out / "adapter"
    if resume:
        if not (exp.is_dir() and out.is_dir()):
            raise TrainingError(EXIT_USAGE, f"resume 대상 run 없음: {run_id}", run_dir_created=False)
        if adapter_dir.exists():
            raise TrainingError(EXIT_USAGE, f"이미 어댑터가 저장된 run: {adapter_dir}", run_dir_created=False)
    elif exp.exists() or out.exists():
        raise TrainingError(EXIT_USAGE, f"run 디렉터리가 이미 존재(덮어쓰기 금지): {run_id}", run_dir_created=False)

    try:
        train_rows = load_messages_jsonl(train_path)
        val_rows = load_messages_jsonl(val_path) if val_path is not None else None
    except (DataFormatError, OSError) as exc:
        raise TrainingError(EXIT_USAGE, f"데이터 오류: {exc}", run_dir_created=False) from None

    runtime = _init_runtime()
    set_seed(cfg.train.seed)
    exp.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    writer = MetricsWriter(exp, run_id, tb_writer=_make_tb_writer(exp / "tb"))
    started_at = utc_now_iso()
    summary: dict = {"run_id": run_id, "status": "running", "started_at": started_at, "ended_at": None,
                     "train_runtime_sec": None, "max_steps": max_steps, "global_step": 0, "final_train_loss": None,
                     "peak_vram_mib": None, "peak_vram_reserved_mib": None, "checkpoints": [],
                     "best_checkpoint": None, "adapter_path": None, "config": asdict(cfg), "data_stats": None,
                     "bf16": runtime["bf16"], "oom_suggestion": None}
    writer.status("running", step=0, max_steps=max_steps, error_kind=None, message=None, suggestion=None)
    trainer = None
    try:
        model, tokenizer = _load_model(cfg)
        train_ds, train_stats = build_dataset(train_rows, tokenizer, cfg.max_seq_len)
        eval_ds, val_stats = (build_dataset(val_rows, tokenizer, cfg.max_seq_len)
                              if val_rows is not None else (None, None))
        data_stats = {"train": asdict(train_stats), "val": asdict(val_stats) if val_stats else None}
        summary["data_stats"] = data_stats
        callback = make_metrics_callback(writer)
        trainer, responses_only = _make_trainer(cfg, model, tokenizer, train_ds, eval_ds, output_dir=out / "checkpoints",
                                                max_steps=max_steps, bf16=runtime["bf16"], callback=callback)
        meta = collect_run_meta(
            command="train", config=asdict(cfg),
            config_files=[config_path if config_path is not None else paths.configs / "training.yaml"],
            data_files=[p for p in (train_path, val_path) if p is not None], seed=cfg.train.seed,
            extra={"run_id": run_id, "resume": resume, "bf16": runtime["bf16"], "gpu_name": runtime["gpu_name"],
                   "data_stats": data_stats, "max_steps": max_steps,
                   "train_on_responses_only_applied": responses_only})
        write_run_meta(exp, meta, filename=f"run_meta.resume-{utc_now_iso().replace(':', '')}.json"
                       if resume else "run_meta.json")

        result = trainer.train(resume_from_checkpoint=True if resume else None)
        state = trainer.state
        summary["train_runtime_sec"] = round(float(result.metrics.get("train_runtime", 0.0)), 1)
        summary["max_steps"] = state.max_steps
        summary["global_step"] = state.global_step
        losses = [h["loss"] for h in state.log_history if "loss" in h]
        summary["final_train_loss"] = losses[-1] if losses else None
        summary["peak_vram_mib"], summary["peak_vram_reserved_mib"] = _vram_peaks()

        tmp = out / "adapter.tmp"
        if tmp.exists():
            shutil.rmtree(tmp)
        model.save_pretrained(str(tmp))
        tokenizer.save_pretrained(str(tmp))
        os.replace(tmp, adapter_dir)
        summary["adapter_path"] = _rel(adapter_dir)

        if val_rows is not None:
            summary["checkpoints"] = _eval_checkpoints(model, tokenizer, out / "checkpoints", val_rows, cfg,
                                                       writer, state.global_step, state.max_steps)
            if summary["checkpoints"]:
                summary["best_checkpoint"] = max(summary["checkpoints"], key=lambda c: c["val_em"])["checkpoint"]
        summary["status"] = "completed"
        summary["ended_at"] = utc_now_iso()
        atomic_write_json(exp / "summary.json", summary)
        writer.status("completed", step=state.global_step, max_steps=state.max_steps,
                      error_kind=None, message=None, suggestion=None)
        return summary
    except KeyboardInterrupt:
        ckpts = _checkpoint_dirs(out / "checkpoints")
        message = f"마지막 체크포인트: {_rel(ckpts[-1])}" if ckpts else "체크포인트 없음"
        _record_failure(writer, summary, exp, trainer, "interrupted", None, message, None)
        raise TrainingError(EXIT_INTERRUPTED, f"중단됨 ({message})", run_dir_created=True) from None
    except Exception as exc:
        if type(exc).__name__ == "OutOfMemoryError":
            suggestion = oom_suggestion(cfg)
            summary["oom_suggestion"] = suggestion
            _record_failure(writer, summary, exp, trainer, "failed", "cuda_oom", str(exc), suggestion)
            hint = (f"다음 시도: configs/training.yaml 에서 {suggestion} 후 새 run" if suggestion
                    else "자동 제안 없음 — 다른 GPU 사용 프로세스 확인 후 판단")
            raise TrainingError(EXIT_OOM, f"CUDA OOM. {hint}", run_dir_created=True) from None
        _record_failure(writer, summary, exp, trainer, "failed", "exception", f"{type(exc).__name__}: {exc}", None)
        raise TrainingError(EXIT_ERROR, f"학습 실패: {type(exc).__name__}: {exc}", run_dir_created=True) from exc
    finally:
        writer.close()


# ─────────────────────────────────────────────
# 실패 기록
# - summary.json 원자적 기록 + status 레코드
# ─────────────────────────────────────────────
def _record_failure(writer: MetricsWriter, summary: dict, exp: Path, trainer, status: str,
                    error_kind: str | None, message: str | None, suggestion: str | None) -> None:
    """실패 상태를 summary.json 과 metrics 에 기록한다."""
    state = getattr(trainer, "state", None)
    step = int(getattr(state, "global_step", 0) or 0)
    max_steps = getattr(state, "max_steps", None) or summary["max_steps"]
    summary.update(status=status, ended_at=utc_now_iso(), global_step=step, max_steps=max_steps)
    summary["peak_vram_mib"], summary["peak_vram_reserved_mib"] = _vram_peaks()
    atomic_write_json(exp / "summary.json", summary)
    writer.status(status, step=step, max_steps=max_steps, error_kind=error_kind, message=message,
                  suggestion=suggestion)


# ---------------------------------------------------------------- CLI

# ─────────────────────────────────────────────
# `train` 서브커맨드 등록
# - --tag/--run-id/--resume 상호 배타, --val/--no-val 상호 배타
# ─────────────────────────────────────────────
def register(subparsers) -> None:
    """train 서브커맨드를 등록한다."""
    p = subparsers.add_parser("train", help="QLoRA SFT 학습(GPU)")
    p.add_argument("--config", type=Path, default=None, help="기본 configs/training.yaml")
    p.add_argument("--train", type=Path, default=None, help="기본 config data.train_path")
    val = p.add_mutually_exclusive_group()
    val.add_argument("--val", type=Path, default=None, help="기본 config data.val_path")
    val.add_argument("--no-val", action="store_true")
    ident = p.add_mutually_exclusive_group()
    ident.add_argument("--tag", default="run", help="run_id 접미사 [a-z0-9-] (기본 run)")
    ident.add_argument("--run-id", default=None)
    ident.add_argument("--resume", metavar="RUN_ID", default=None)
    p.add_argument("--max-steps", type=int, default=None)
    p.set_defaults(func=run)


# ─────────────────────────────────────────────
# 상대경로 → 루트 기준 절대경로
# ─────────────────────────────────────────────
def _resolve(path: Path | str) -> Path:
    """상대경로를 프로젝트 루트 기준으로 바꾼다."""
    path = Path(path)
    return path if path.is_absolute() else get_paths().root / path


# ─────────────────────────────────────────────
# `train` 실행
# - 인자·설정 오류는 학습 전에 EXIT_USAGE
# - TrainingError 는 메시지 + run_id 출력 후 해당 종료코드
# ─────────────────────────────────────────────
def run(args: argparse.Namespace) -> int:
    """인자를 해석해 run_training 을 실행하고 결과를 출력한다."""
    config_path = _resolve(args.config) if args.config is not None else get_paths().configs / "training.yaml"
    try:
        cfg = load_train_config(config_path)
    except ValueError as exc:
        print(f"오류: 설정 오류: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if args.resume is not None:
        run_id, resume = args.resume, True
    elif args.run_id is not None:
        run_id, resume = args.run_id, False
    else:
        try:
            run_id, resume = make_run_id(args.tag), False
        except ValueError as exc:
            print(f"오류: {exc}", file=sys.stderr)
            return EXIT_USAGE
    if not RUN_ID_RE.match(run_id):
        print(f"오류: run_id 는 [a-z0-9-]만 허용: {run_id!r}", file=sys.stderr)
        return EXIT_USAGE
    if args.max_steps is not None and args.max_steps < 1:
        print("오류: --max-steps 는 1 이상", file=sys.stderr)
        return EXIT_USAGE
    train_path = _resolve(args.train if args.train is not None else cfg.data.train_path)
    if args.no_val:
        val_path = None
    else:
        val_path = _resolve(args.val if args.val is not None else cfg.data.val_path)

    try:
        summary = run_training(cfg, train_path=train_path, val_path=val_path, run_id=run_id,
                               max_steps=args.max_steps, resume=resume, config_path=config_path)
    except TrainingError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        if exc.run_dir_created:
            print(f"run_id={run_id}")
        return exc.exit_code
    print(f"adapter: {summary['adapter_path']}")
    print(f"peak_vram_mib: {summary['peak_vram_mib']} (reserved {summary['peak_vram_reserved_mib']})")
    print(f"train_runtime_sec: {summary['train_runtime_sec']}  final_train_loss: {summary['final_train_loss']}")
    print(f"run_id={run_id}")
    return EXIT_OK
