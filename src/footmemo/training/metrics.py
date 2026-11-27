"""학습 metrics 기록(JSONL·CSV·TensorBoard). 모듈 상단에서 torch/transformers 를 import 하지 않는다.

metrics.jsonl 은 관리자 학습 현황(FR-29)의 계약이다: 한 줄 = JSON 객체, append 전용, step 비감소.
"""
from __future__ import annotations

import csv
import json
import os
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from footmemo.common.runmeta import utc_now_iso

METRICS_SCHEMA_VERSION = 1
CSV_COLUMNS = ["type", "step", "max_steps", "epoch", "progress", "train_loss", "eval_loss", "learning_rate",
               "grad_norm", "tokens_per_sec", "peak_vram_mib", "elapsed_sec", "eta_sec", "val_em", "ts"]
CSV_TYPES = ("train", "eval", "checkpoint")
TYPE_KEYS = {
    "status": ["status", "max_steps", "error_kind", "message", "suggestion"],
    "train": ["max_steps", "epoch", "progress", "train_loss", "learning_rate", "grad_norm", "tokens_per_sec",
              "peak_vram_mib", "elapsed_sec", "eta_sec"],
    "eval": ["max_steps", "epoch", "progress", "eval_loss", "peak_vram_mib", "elapsed_sec"],
    "checkpoint": ["checkpoint", "checkpoint_step", "epoch", "val_em", "val_n"],  # step=기록 시점 global_step(비감소)
}
TB_TAGS = {
    "train": [("train_loss", "train/loss"), ("learning_rate", "train/learning_rate"),
              ("tokens_per_sec", "train/tokens_per_sec"), ("peak_vram_mib", "train/peak_vram_mib")],
    "eval": [("eval_loss", "eval/loss")],
    "checkpoint": [("val_em", "eval/val_em")],
}


def compute_eta(step_durations: Sequence[float], step: int, max_steps: int, window: int = 20) -> float | None:
    if step >= max_steps:
        return 0.0
    if not step_durations:
        return None
    recent = list(step_durations)[-window:]
    return round(sum(recent) / len(recent) * (max_steps - step), 1)


def compute_progress(step: int, max_steps: int) -> float:
    if max_steps <= 0:
        return 0.0
    return round(step / max_steps, 4)


def _fsync(f) -> None:
    f.flush()
    os.fsync(f.fileno())


class MetricsWriter:
    def __init__(self, run_dir: Path, run_id: str, *, tb_writer=None) -> None:
        self.run_dir = Path(run_dir)
        self.run_id = run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = self.run_dir / "metrics.jsonl"
        self.csv_path = self.run_dir / "metrics.csv"
        self._tb = tb_writer
        self._jsonl = open(self.jsonl_path, "a", encoding="utf-8")
        new_csv = not self.csv_path.exists() or self.csv_path.stat().st_size == 0
        self._csv_file = open(self.csv_path, "a", encoding="utf-8", newline="")
        self._csv = csv.writer(self._csv_file)
        if new_csv:
            self._csv.writerow(CSV_COLUMNS)
            _fsync(self._csv_file)

    def write(self, record: dict) -> None:
        kind = record["type"]
        row = {"schema_version": METRICS_SCHEMA_VERSION, "run_id": self.run_id, "type": kind,
               "step": int(record.get("step", 0))}
        for key in TYPE_KEYS.get(kind, []):
            row[key] = record.get(key)
        for key, value in record.items():
            row.setdefault(key, value)
        row["ts"] = utc_now_iso()
        self._jsonl.write(json.dumps(row, ensure_ascii=False) + "\n")
        _fsync(self._jsonl)
        if kind in CSV_TYPES:
            self._csv.writerow(["" if row.get(col) is None else row.get(col) for col in CSV_COLUMNS])
            _fsync(self._csv_file)
        if self._tb is not None:
            for key, tag in TB_TAGS.get(kind, []):
                if row.get(key) is not None:
                    self._tb.add_scalar(tag, row[key], row.get("checkpoint_step") or row["step"])
            self._tb.flush()

    def status(self, status: str, *, step: int, max_steps: int | None, **extra) -> None:
        self.write({"type": "status", "status": status, "step": step, "max_steps": max_steps, **extra})

    def close(self) -> None:
        for f in (self._jsonl, self._csv_file):
            if not f.closed:
                f.close()
        if self._tb is not None:
            self._tb.close()
            self._tb = None


def _default_vram() -> float | None:
    import sys

    torch = sys.modules.get("torch")
    if torch is None or not torch.cuda.is_available():
        return None
    return round(torch.cuda.max_memory_allocated() / 2**20, 1)


def make_metrics_callback(writer: MetricsWriter, *, vram_fn: Callable[[], float | None] | None = None,
                          clock: Callable[[], float] = time.monotonic):
    from transformers import TrainerCallback

    vram = vram_fn or _default_vram

    def peak() -> float | None:
        value = vram()
        return None if value is None else round(value, 1)

    class MetricsCallback(TrainerCallback):
        def __init__(self) -> None:
            self.start = None
            self.last_step_end = None
            self.step_durations: list[float] = []
            self.last_log_time = None
            self.last_tokens = 0

        def on_train_begin(self, args, state, control, **kwargs):
            now = clock()
            self.start = self.last_step_end = self.last_log_time = now
            self.last_tokens = getattr(state, "num_input_tokens_seen", 0) or 0
            writer.status("running", step=state.global_step, max_steps=state.max_steps,
                          error_kind=None, message=None, suggestion=None)

        def on_step_end(self, args, state, control, **kwargs):
            now = clock()
            if self.last_step_end is not None:
                self.step_durations.append(now - self.last_step_end)
            self.last_step_end = now

        def on_log(self, args, state, control, logs=None, **kwargs):
            logs = logs or {}
            now = clock()
            start = self.start if self.start is not None else now
            step, max_steps = state.global_step, state.max_steps
            common = {"step": step, "max_steps": max_steps, "epoch": state.epoch,
                      "progress": compute_progress(step, max_steps), "peak_vram_mib": peak(),
                      "elapsed_sec": round(now - start, 1)}
            if "loss" in logs:
                tokens_per_sec = None
                seen = getattr(state, "num_input_tokens_seen", None)
                if seen:
                    dt = now - (self.last_log_time if self.last_log_time is not None else start)
                    if dt > 0:
                        tokens_per_sec = round((seen - self.last_tokens) / dt, 1)
                    self.last_tokens = seen
                self.last_log_time = now
                writer.write({"type": "train", **common, "train_loss": logs["loss"],
                              "learning_rate": logs.get("learning_rate"), "grad_norm": logs.get("grad_norm"),
                              "tokens_per_sec": tokens_per_sec,
                              "eta_sec": compute_eta(self.step_durations, step, max_steps)})
            if "eval_loss" in logs:
                writer.write({"type": "eval", **common, "eval_loss": logs["eval_loss"]})

    return MetricsCallback()
