"""`footmemo train` — Unsloth 4bit QLoRA SFT. torch/unsloth 는 run_training 안에서만 import 한다."""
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

def _from_dict(cls, d: object, where: str):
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


@dataclass(frozen=True)
class LoraConfig:
    r: int
    alpha: int
    dropout: float
    target_modules: tuple[str, ...]


@dataclass(frozen=True)
class TrainArgs:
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


@dataclass(frozen=True)
class ValEmConfig:
    max_samples: int
    max_new_tokens: int


@dataclass(frozen=True)
class DataConfig:
    train_path: str
    val_path: str


@dataclass(frozen=True)
class TrainConfig:
    model_name: str
    load_in_4bit: bool
    max_seq_len: int
    lora: LoraConfig
    train: TrainArgs
    val_em: ValEmConfig
    data: DataConfig

    @staticmethod
    def from_dict(d: dict) -> "TrainConfig":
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


def load_train_config(path: Path | None = None) -> TrainConfig:
    return TrainConfig.from_dict(load_yaml(path if path is not None else get_paths().configs / "training.yaml"))


def make_run_id(tag: str, now: datetime | None = None) -> str:
    if not RUN_ID_RE.match(tag):
        raise ValueError(f"tag 는 [a-z0-9-]만 허용: {tag!r}")
    return f"{(now or datetime.now()).strftime('%Y%m%d-%H%M%S')}-{tag}"


def oom_suggestion(cfg: TrainConfig) -> str | None:
    if cfg.max_seq_len > 512:
        return f"max_seq_len {cfg.max_seq_len}→512"
    if cfg.lora.r > 8:
        return f"lora.r {cfg.lora.r}→8 (alpha {2 * 8})"
    return None


# ---------------------------------------------------------------- val EM

def normalize_answer(s: str) -> str:
    """12 내부 val EM 전용(val_em_normalized_exact). 21 평가 지표와 별개."""
    s = unicodedata.normalize("NFKC", s).casefold()
    return "".join(ch for ch in s if not ch.isspace() and not unicodedata.category(ch).startswith("P"))


def exact_match(pred: str, gold: str) -> bool:
    return normalize_answer(pred) == normalize_answer(gold)


def generate_answers(model, tokenizer, questions: list[str], max_new_tokens: int) -> list[str]:
    from unsloth import FastLanguageModel

    FastLanguageModel.for_inference(model)
    answers = []
    for question in questions:
        prompt = render_chat(tokenizer, [{"role": "user", "content": question}], add_generation_prompt=True)
        inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
        output = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        answers.append(tokenizer.decode(output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip())
    return answers


def _qa_pairs(rows: list[list[dict]]) -> list[tuple[str, str]]:
    pairs = []
    for messages in rows:
        user = [m["content"] for m in messages[:-1] if m["role"] == "user"]
        pairs.append((user[-1], messages[-1]["content"]))
    return pairs


def _checkpoint_dirs(ckpt_root: Path) -> list[Path]:
    found = []
    for p in ckpt_root.glob("checkpoint-*"):
        suffix = p.name.split("-", 1)[1]
        if p.is_dir() and suffix.isdigit():
            found.append((int(suffix), p))
    return [p for _, p in sorted(found)]


def _eval_checkpoints(model, tokenizer, ckpt_root: Path, val_rows: list[list[dict]], cfg: TrainConfig,
                      writer: MetricsWriter, global_step: int, max_steps: int) -> list[dict]:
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


def _checkpoint_epoch(ckpt: Path) -> float | None:
    import json

    try:
        return json.loads((ckpt / "trainer_state.json").read_text(encoding="utf-8")).get("epoch")
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- GPU 경계(테스트에서 monkeypatch)

class TrainingError(Exception):
    def __init__(self, exit_code: int, message: str, *, run_dir_created: bool) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.run_dir_created = run_dir_created


def _init_runtime() -> dict:
    """unsloth 를 transformers/trl 보다 먼저 import(torch 도 여기서 로드)하고 CUDA 를 확인한다."""
    import unsloth  # noqa: F401
    import torch
    from unsloth import is_bfloat16_supported

    if not torch.cuda.is_available():
        raise TrainingError(EXIT_NO_CUDA, "GPU 없음", run_dir_created=False)
    torch.cuda.reset_peak_memory_stats()
    return {"bf16": bool(is_bfloat16_supported()), "gpu_name": torch.cuda.get_device_name(0)}


def _make_tb_writer(tb_dir: Path):
    from torch.utils.tensorboard import SummaryWriter

    return SummaryWriter(log_dir=str(tb_dir))


def _load_model(cfg: TrainConfig):
    from unsloth import FastLanguageModel

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=cfg.model_name, max_seq_length=cfg.max_seq_len, load_in_4bit=cfg.load_in_4bit, dtype=None)
    model = FastLanguageModel.get_peft_model(
        model, r=cfg.lora.r, lora_alpha=cfg.lora.alpha, target_modules=list(cfg.lora.target_modules),
        lora_dropout=cfg.lora.dropout, bias="none", use_gradient_checkpointing=cfg.train.gradient_checkpointing,
        random_state=cfg.train.seed, max_seq_length=cfg.max_seq_len)
    return model, tokenizer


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


def _vram_peaks() -> tuple[float | None, float | None]:
    torch = sys.modules.get("torch")
    if torch is None or not torch.cuda.is_available():
        return None, None
    return (round(torch.cuda.max_memory_allocated() / 2**20, 1),
            round(torch.cuda.max_memory_reserved() / 2**20, 1))


def _rel(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(get_paths().root.resolve()))
    except ValueError:
        return str(path)


# ---------------------------------------------------------------- 학습

def run_training(cfg: TrainConfig, *, train_path: Path, val_path: Path | None, run_id: str,
                 max_steps: int | None = None, resume: bool = False, config_path: Path | None = None) -> dict:
    """성공 시 summary 반환. 실패는 기록을 남긴 뒤 TrainingError(exit_code) 로 올린다. GpuLockError 는 그대로."""
    lock = acquire_gpu_lock("train")
    try:
        return _run_locked(cfg, train_path=train_path, val_path=val_path, run_id=run_id, max_steps=max_steps,
                           resume=resume, config_path=config_path)
    finally:
        lock.release()


def _run_locked(cfg: TrainConfig, *, train_path: Path, val_path: Path | None, run_id: str,
                max_steps: int | None, resume: bool, config_path: Path | None) -> dict:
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


def _record_failure(writer: MetricsWriter, summary: dict, exp: Path, trainer, status: str,
                    error_kind: str | None, message: str | None, suggestion: str | None) -> None:
    state = getattr(trainer, "state", None)
    step = int(getattr(state, "global_step", 0) or 0)
    max_steps = getattr(state, "max_steps", None) or summary["max_steps"]
    summary.update(status=status, ended_at=utc_now_iso(), global_step=step, max_steps=max_steps)
    summary["peak_vram_mib"], summary["peak_vram_reserved_mib"] = _vram_peaks()
    atomic_write_json(exp / "summary.json", summary)
    writer.status(status, step=step, max_steps=max_steps, error_kind=error_kind, message=message,
                  suggestion=suggestion)


# ---------------------------------------------------------------- CLI

def register(subparsers) -> None:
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


def _resolve(path: Path | str) -> Path:
    path = Path(path)
    return path if path.is_absolute() else get_paths().root / path


def run(args: argparse.Namespace) -> int:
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
