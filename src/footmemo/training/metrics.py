# -*- coding: utf-8 -*-
"""학습 metrics 기록(JSONL·CSV·TensorBoard) — 학습 CLI(train.py)가 쓰고 관리자 학습 현황(FR-29)이 읽는다(FR-17, NFR-17).

원칙: metrics.jsonl 은 관리자 학습 현황의 계약이다 — 한 줄 = JSON 객체, append 전용, step 비감소,
매 줄 fsync(중단돼도 마지막 줄까지 유효, arch 9장). 모듈 상단에서 torch/transformers 를 import 하지 않는다
(TrainerCallback 은 make_metrics_callback 안에서 지연 import).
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


# ─────────────────────────────────────────────
# 남은 시간 추정
# - 최근 window(20) step 평균 시간 × 남은 step (12 test #8, #9)
# - step ≥ max → 0.0, 기록 없음 → None (12 test #10)
# ─────────────────────────────────────────────
def compute_eta(step_durations: Sequence[float], step: int, max_steps: int, window: int = 20) -> float | None:
    """최근 step 소요 시간으로 남은 초를 추정한다."""
    if step >= max_steps:
        return 0.0
    if not step_durations:
        return None
    recent = list(step_durations)[-window:]
    return round(sum(recent) / len(recent) * (max_steps - step), 1)


# ─────────────────────────────────────────────
# 진행률
# - max_steps ≤ 0 → 0.0 (12 test #11)
# ─────────────────────────────────────────────
def compute_progress(step: int, max_steps: int) -> float:
    """step/max_steps 를 소수 4자리로 반환한다."""
    if max_steps <= 0:
        return 0.0
    return round(step / max_steps, 4)


# ─────────────────────────────────────────────
# 파일 flush + fsync
# ─────────────────────────────────────────────
def _fsync(f) -> None:
    """버퍼를 비우고 디스크에 동기화한다."""
    f.flush()
    os.fsync(f.fileno())


# ─────────────────────────────────────────────
# metrics 기록기
# - jsonl·csv 는 append 모드 — resume 시 이어 쓰기, csv 헤더는 새 파일일 때만
# - tb_writer 는 선택 (테스트는 가짜 주입, 12 test #14)
# ─────────────────────────────────────────────
class MetricsWriter:
    """run 디렉터리에 metrics.jsonl·metrics.csv·TensorBoard 를 함께 기록한다."""
    # ─────────────────────────────────────────────
    # 기록 파일 열기
    # ─────────────────────────────────────────────
    def __init__(self, run_dir: Path, run_id: str, *, tb_writer=None) -> None:
        """run 디렉터리를 만들고 기록 파일을 연다."""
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

    # ─────────────────────────────────────────────
    # 레코드 1건 기록
    # - 공통 키(schema_version, run_id, type, step) + TYPE_KEYS 순서, ts 는 기록 시각 (12 test #12)
    # - csv 는 train/eval/checkpoint 만, TB 는 checkpoint 면 checkpoint_step 기준
    # ─────────────────────────────────────────────
    def write(self, record: dict) -> None:
        """레코드를 jsonl(+csv, TB)에 기록하고 즉시 fsync 한다."""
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

    # ─────────────────────────────────────────────
    # 상태 레코드 기록
    # - running/completed/failed/interrupted (12 test #13)
    # ─────────────────────────────────────────────
    def status(self, status: str, *, step: int, max_steps: int | None, **extra) -> None:
        """type=status 레코드를 기록한다."""
        self.write({"type": "status", "status": status, "step": step, "max_steps": max_steps, **extra})

    # ─────────────────────────────────────────────
    # 기록 파일 닫기
    # - 멱등
    # ─────────────────────────────────────────────
    def close(self) -> None:
        """열린 파일과 TB writer 를 닫는다."""
        for f in (self._jsonl, self._csv_file):
            if not f.closed:
                f.close()
        if self._tb is not None:
            self._tb.close()
            self._tb = None


# ─────────────────────────────────────────────
# 기본 peak VRAM 조회
# - torch 는 로드된 경우에만 사용
# ─────────────────────────────────────────────
def _default_vram() -> float | None:
    """torch CUDA peak 할당량(MiB)을 반환한다. 없으면 None."""
    import sys

    torch = sys.modules.get("torch")
    if torch is None or not torch.cuda.is_available():
        return None
    return round(torch.cuda.max_memory_allocated() / 2**20, 1)


# ─────────────────────────────────────────────
# Trainer 콜백 생성
# - transformers 지연 import — 모듈 import 경량 유지 (12 test #25)
# - vram_fn·clock 주입으로 GPU 없이 테스트 (12 test #16~#19)
# ─────────────────────────────────────────────
def make_metrics_callback(writer: MetricsWriter, *, vram_fn: Callable[[], float | None] | None = None,
                          clock: Callable[[], float] = time.monotonic):
    """MetricsWriter 로 기록하는 TrainerCallback 인스턴스를 만든다."""
    from transformers import TrainerCallback

    vram = vram_fn or _default_vram

    # ─────────────────────────────────────────────
    # peak VRAM 반올림
    # ─────────────────────────────────────────────
    def peak() -> float | None:
        """vram_fn 결과를 소수 1자리로 반환한다."""
        value = vram()
        return None if value is None else round(value, 1)

    # ─────────────────────────────────────────────
    # TrainerCallback 구현
    # - step 시간·토큰 수를 누적해 tokens/sec·ETA 계산
    # ─────────────────────────────────────────────
    class MetricsCallback(TrainerCallback):
        """Trainer 이벤트를 metrics 레코드로 바꾼다."""
        # ─────────────────────────────────────────────
        # 누적 상태 초기화
        # ─────────────────────────────────────────────
        def __init__(self) -> None:
            """시간·토큰 누적 상태를 초기화한다."""
            self.start = None
            self.last_step_end = None
            self.step_durations: list[float] = []
            self.last_log_time = None
            self.last_tokens = 0

        # ─────────────────────────────────────────────
        # 학습 시작
        # - status=running 기록
        # ─────────────────────────────────────────────
        def on_train_begin(self, args, state, control, **kwargs):
            """시작 시각을 잡고 running 상태를 기록한다."""
            now = clock()
            self.start = self.last_step_end = self.last_log_time = now
            self.last_tokens = getattr(state, "num_input_tokens_seen", 0) or 0
            writer.status("running", step=state.global_step, max_steps=state.max_steps,
                          error_kind=None, message=None, suggestion=None)

        # ─────────────────────────────────────────────
        # step 종료
        # - ETA 용 step 소요 시간 누적
        # ─────────────────────────────────────────────
        def on_step_end(self, args, state, control, **kwargs):
            """직전 step 소요 시간을 기록한다."""
            now = clock()
            if self.last_step_end is not None:
                self.step_durations.append(now - self.last_step_end)
            self.last_step_end = now

        # ─────────────────────────────────────────────
        # Trainer 로그 → metrics
        # - loss 있으면 train 레코드, eval_loss 있으면 eval 레코드 (12 test #16, #18)
        # - num_input_tokens_seen 없으면 tokens_per_sec None (12 test #17)
        # ─────────────────────────────────────────────
        def on_log(self, args, state, control, logs=None, **kwargs):
            """Trainer 로그를 train/eval 레코드로 기록한다."""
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
