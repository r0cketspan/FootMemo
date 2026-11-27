"""12-training 테스트. 기본(CPU)은 GPU·네트워크·HF 다운로드 없음. GPU 케이스는 `pytest -m gpu`."""
from __future__ import annotations

import csv
import json
import os
import shutil
import stat
import subprocess
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from footmemo import cli
from footmemo.common.gpu_lock import acquire_gpu_lock
from footmemo.common.io import read_jsonl
from footmemo.common.paths import get_paths
from footmemo.training import train as train_mod
from footmemo.training.data import DataFormatError, build_dataset, load_messages_jsonl
from footmemo.training.metrics import (CSV_COLUMNS, MetricsWriter, compute_eta, compute_progress,
                                       make_metrics_callback)
from footmemo.training.train import (TrainConfig, exact_match, load_train_config, make_run_id,
                                     normalize_answer, oom_suggestion)


@pytest.fixture
def fixture_path(repo_root) -> Path:
    return repo_root / "tests" / "fixtures" / "tiny_train.jsonl"


@pytest.fixture
def configs_copy(repo_root, isolated_root) -> Path:
    dst = isolated_root / "configs"
    shutil.copytree(repo_root / "configs", dst)
    return dst


@pytest.fixture
def cfg(repo_root) -> TrainConfig:
    return load_train_config(repo_root / "configs" / "training.yaml")


class FakeTokenizer:
    def apply_chat_template(self, messages, tokenize=False, add_generation_prompt=False):
        user = next(m["content"] for m in messages if m["role"] == "user")
        assistant = messages[-1]["content"]
        return f"<u>{user}</u><a>{assistant}</a>"

    def encode(self, text, add_special_tokens=False):
        return text.split()

    def __call__(self, text, **kwargs):
        return {"input_ids": self.encode(text)}


# ---------------------------------------------------------------- config / ids

def test_1_load_train_config(cfg):
    assert cfg.lora.r == 16 and cfg.lora.alpha == 32
    assert cfg.train.per_device_train_batch_size == 1 and cfg.train.gradient_accumulation_steps == 8
    assert cfg.max_seq_len == 1024 and cfg.train.num_train_epochs == 3
    assert cfg.train.learning_rate == pytest.approx(2e-4)
    assert cfg.train.optim == "adamw_8bit" and cfg.train.seed == 42
    assert cfg.train.train_on_responses_only is True


def test_1b_load_train_config_default_path(configs_copy):
    assert load_train_config().lora.r == 16


def test_2_from_dict_errors(repo_root):
    import yaml

    raw = yaml.safe_load((repo_root / "configs" / "training.yaml").read_text(encoding="utf-8"))
    with pytest.raises(ValueError):
        TrainConfig.from_dict({**raw, "foo": 1})
    missing = {**raw, "lora": {k: v for k, v in raw["lora"].items() if k != "r"}}
    with pytest.raises(ValueError):
        TrainConfig.from_dict(missing)


def test_3_make_run_id():
    assert make_run_id("smoke", datetime(2026, 11, 28, 15, 30, 0)) == "20261128-153000-smoke"
    with pytest.raises(ValueError):
        make_run_id("Smoke!")


def test_4_oom_suggestion(cfg):
    assert oom_suggestion(cfg) == "max_seq_len 1024→512"
    c512 = replace(cfg, max_seq_len=512)
    assert oom_suggestion(c512) == "lora.r 16→8 (alpha 16)"
    assert oom_suggestion(replace(c512, lora=replace(cfg.lora, r=8, alpha=16))) is None


# ---------------------------------------------------------------- data

def test_5_load_fixture(fixture_path):
    rows = load_messages_jsonl(fixture_path)
    assert 20 <= len(rows) <= 50
    assert all(r[-1]["role"] == "assistant" for r in rows)


@pytest.mark.parametrize("line", [
    json.dumps({"messages": [{"role": "bot", "content": "x"}, {"role": "assistant", "content": "y"}]}),
    json.dumps({"messages": [{"role": "assistant", "content": "y"}, {"role": "user", "content": "x"}]}),
    json.dumps({"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": ""}]}),
    '{"messages": [',
])
def test_6_load_errors(tmp_path, line):
    good = json.dumps({"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]})
    path = tmp_path / "bad.jsonl"
    path.write_text(good + "\n" + line + "\n" + good + "\n", encoding="utf-8")
    with pytest.raises(DataFormatError) as ei:
        load_messages_jsonl(path)
    assert f"{path}:2" in str(ei.value)


def test_7_build_dataset():
    rows = [
        [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}],
        [{"role": "user", "content": "a b c d e"}, {"role": "assistant", "content": "e f g h"}],
        [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}],
    ]
    ds, stats = build_dataset(rows, FakeTokenizer(), max_seq_len=5)
    assert (stats.n_rows, stats.truncated, stats.max_tokens) == (3, 1, 8)
    assert ds.column_names == ["text"]


# ---------------------------------------------------------------- eta / progress

def test_8_eta():
    assert compute_eta([2, 2, 2], 3, 10) == 14.0


def test_9_eta_window():
    assert compute_eta([10.0] * 10 + [1.0] * 20, 30, 40, window=20) == 10.0


def test_10_eta_edges():
    assert compute_eta([], 3, 10) is None
    assert compute_eta([1.0], 10, 10) == 0.0


def test_11_progress():
    assert compute_progress(5, 120) == 0.0417
    assert compute_progress(0, 0) == 0.0


# ---------------------------------------------------------------- MetricsWriter

def test_12_write_format(tmp_path):
    w = MetricsWriter(tmp_path, "rid")
    w.write({"type": "train", "step": 5, "max_steps": 120, "train_loss": 2.4, "learning_rate": 1e-4})
    w.close()
    rows = read_jsonl(tmp_path / "metrics.jsonl")
    assert len(rows) == 1
    r = rows[0]
    assert r["schema_version"] == 1 and r["run_id"] == "rid" and r["type"] == "train" and r["ts"].endswith("Z")
    assert r["tokens_per_sec"] is None  # 없는 값은 null
    with open(tmp_path / "metrics.csv", encoding="utf-8", newline="") as f:
        table = list(csv.reader(f))
    assert table[0] == CSV_COLUMNS
    line = dict(zip(CSV_COLUMNS, table[1]))
    assert line["type"] == "train" and line["step"] == "5" and line["train_loss"] == "2.4"
    assert line["eval_loss"] == "" and line["ts"] == r["ts"]


def test_13_status(tmp_path):
    w = MetricsWriter(tmp_path, "rid")
    w.status("failed", step=3, max_steps=10, error_kind="cuda_oom", message="oom", suggestion="max_seq_len 1024→512")
    w.close()
    r = read_jsonl(tmp_path / "metrics.jsonl")[-1]
    assert r["type"] == "status" and r["status"] == "failed" and r["error_kind"] == "cuda_oom"
    assert r["suggestion"] == "max_seq_len 1024→512"
    assert (tmp_path / "metrics.csv").read_text(encoding="utf-8").strip().splitlines() == [",".join(CSV_COLUMNS)]


class FakeTb:
    def __init__(self):
        self.calls = []

    def add_scalar(self, tag, value, step):
        self.calls.append((tag, value, step))

    def flush(self):
        pass

    def close(self):
        pass


def test_14_tb(tmp_path):
    tb = FakeTb()
    w = MetricsWriter(tmp_path, "rid", tb_writer=tb)
    w.write({"type": "train", "step": 5, "train_loss": 2.0, "learning_rate": 1e-4, "tokens_per_sec": 900.0,
             "peak_vram_mib": 4000.0})
    w.close()
    tags = [c[0] for c in tb.calls]
    for tag in ("train/loss", "train/learning_rate", "train/tokens_per_sec", "train/peak_vram_mib"):
        assert tags.count(tag) == 1
    assert all(c[2] == 5 for c in tb.calls)


def test_15_broken_tail(tmp_path):
    w = MetricsWriter(tmp_path, "rid")
    for step in range(3):
        w.write({"type": "train", "step": step, "train_loss": 1.0})
    w.close()
    with open(tmp_path / "metrics.jsonl", "a", encoding="utf-8") as f:
        f.write('{"type":')
    assert len(read_jsonl(tmp_path / "metrics.jsonl")) == 3


def test_14b_checkpoint_tb_axis(tmp_path):
    tb = FakeTb()
    w = MetricsWriter(tmp_path, "rid", tb_writer=tb)
    w.write({"type": "checkpoint", "step": 20, "checkpoint": "checkpoint-4", "checkpoint_step": 4, "val_em": 0.5})
    w.close()
    assert tb.calls == [("eval/val_em", 0.5, 4)]
    assert read_jsonl(tmp_path / "metrics.jsonl")[0]["step"] == 20


# ---------------------------------------------------------------- callback

class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def _state(**kw):
    base = dict(global_step=0, max_steps=120, epoch=0.0, num_input_tokens_seen=0)
    base.update(kw)
    return SimpleNamespace(**base)


def test_16_callback_train(tmp_path):
    clock = Clock()
    w = MetricsWriter(tmp_path, "rid")
    cb = make_metrics_callback(w, vram_fn=lambda: 4123.456, clock=clock)
    state = _state()
    cb.on_train_begin(None, state, None)
    for _ in range(5):
        clock.t += 0.8
        state.global_step += 1
        cb.on_step_end(None, state, None)
    state.epoch, state.num_input_tokens_seen = 0.125, 4000
    cb.on_log(None, state, None, logs={"loss": 2.43, "learning_rate": 1.9e-4, "grad_norm": 1.8})
    w.close()
    r = [x for x in read_jsonl(tmp_path / "metrics.jsonl") if x["type"] == "train"][-1]
    assert r["tokens_per_sec"] == 1000.0 and r["peak_vram_mib"] == 4123.5 and r["progress"] == 0.0417
    assert isinstance(r["eta_sec"], float) and r["step"] == 5 and r["train_loss"] == 2.43


def test_17_callback_no_tokens_attr(tmp_path):
    clock = Clock()
    w = MetricsWriter(tmp_path, "rid")
    cb = make_metrics_callback(w, vram_fn=lambda: None, clock=clock)
    state = SimpleNamespace(global_step=0, max_steps=10, epoch=0.0)
    cb.on_train_begin(None, state, None)
    clock.t += 2
    state.global_step = 1
    cb.on_log(None, state, None, logs={"loss": 1.0})
    w.close()
    r = [x for x in read_jsonl(tmp_path / "metrics.jsonl") if x["type"] == "train"][-1]
    assert r["tokens_per_sec"] is None


def test_18_19_callback_eval_and_monotonic(tmp_path):
    clock = Clock()
    w = MetricsWriter(tmp_path, "rid")
    cb = make_metrics_callback(w, vram_fn=lambda: 1.0, clock=clock)
    state = _state(max_steps=20)
    cb.on_train_begin(None, state, None)
    for step in (5, 10, 10, 15):
        clock.t += 1
        state.global_step = step
        cb.on_log(None, state, None, logs={"loss": 1.0} if step != 10 else {"eval_loss": 1.9})
    w.close()
    rows = read_jsonl(tmp_path / "metrics.jsonl")
    assert any(r["type"] == "eval" and r["eval_loss"] == 1.9 for r in rows)
    steps = [r["step"] for r in rows]
    assert steps == sorted(steps)


# ---------------------------------------------------------------- EM

def test_20_exact_match():
    assert normalize_answer("Argentina입니다.") == normalize_answer(" argentina입니다 ")
    assert exact_match("Argentina입니다.", " argentina입니다 ")
    assert not exact_match("France입니다.", "Argentina입니다.")


# ---------------------------------------------------------------- CLI / run_training

def _run_dirs():
    paths = get_paths()
    return [p for base in (paths.experiments, paths.memory_models) if base.exists() for p in base.iterdir()]


def test_21_gpu_lock_busy(configs_copy, fixture_path, isolated_root):
    lock = acquire_gpu_lock("memory-server")
    try:
        code = ("import sys; from footmemo import cli; "
                f"rc = cli.main(['train', '--train', {str(fixture_path)!r}, '--max-steps', '1']); "
                "print('unsloth' in sys.modules, 'torch' in sys.modules); sys.exit(rc)")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                              env={**os.environ, "FOOTMEMO_ROOT": str(isolated_root)}, timeout=120)
    finally:
        lock.release()
    assert proc.returncode == 3
    assert "GPU 사용 중: memory-server" in proc.stderr
    assert proc.stdout.strip().splitlines()[-1] == "False False"
    assert _run_dirs() == []


def test_22_run_dir_conflict(configs_copy, fixture_path):
    (get_paths().experiments / "dup-run").mkdir(parents=True)
    rc = cli.main(["train", "--train", str(fixture_path), "--no-val", "--run-id", "dup-run", "--max-steps", "1"])
    assert rc == 2


def test_22b_bad_data(configs_copy, tmp_path, capsys):
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"messages": []}\n', encoding="utf-8")
    rc = cli.main(["train", "--train", str(bad), "--no-val", "--run-id", "bad-data"])
    assert rc == 2
    assert f"{bad}:1" in capsys.readouterr().err
    assert _run_dirs() == []


class OutOfMemoryError(RuntimeError):
    pass


class FakeTrainer:
    def __init__(self, exc):
        self.exc = exc
        self.state = SimpleNamespace(global_step=2, max_steps=10, log_history=[])

    def train(self, resume_from_checkpoint=None):
        raise self.exc


def _patch_gpu(monkeypatch, exc):
    monkeypatch.setattr(train_mod, "_init_runtime", lambda: {"bf16": True, "gpu_name": "fake"})
    monkeypatch.setattr(train_mod, "_make_tb_writer", lambda path: None)
    monkeypatch.setattr(train_mod, "_load_model", lambda cfg: (object(), FakeTokenizer()))
    monkeypatch.setattr(train_mod, "make_metrics_callback", lambda writer: None)
    monkeypatch.setattr(train_mod, "_make_trainer", lambda *a, **k: (FakeTrainer(exc), True))


def test_23_oom(monkeypatch, cfg, fixture_path, capsys):
    _patch_gpu(monkeypatch, OutOfMemoryError("CUDA out of memory"))
    monkeypatch.setattr(train_mod, "load_train_config", lambda path=None: cfg)
    rc = cli.main(["train", "--train", str(fixture_path), "--no-val", "--run-id", "oom-run"])
    assert rc == 5
    out, err = capsys.readouterr()
    assert out.strip().splitlines()[-1] == "run_id=oom-run"
    assert "max_seq_len 1024→512" in err
    paths = get_paths()
    last = read_jsonl(paths.experiments / "oom-run" / "metrics.jsonl")[-1]
    assert last["type"] == "status" and last["status"] == "failed" and last["error_kind"] == "cuda_oom"
    assert last["suggestion"] == "max_seq_len 1024→512"
    summary = json.loads((paths.experiments / "oom-run" / "summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "failed" and summary["oom_suggestion"] == "max_seq_len 1024→512"
    assert not (paths.memory_models / "oom-run" / "adapter").exists()


def test_24_interrupt(monkeypatch, cfg, fixture_path):
    _patch_gpu(monkeypatch, KeyboardInterrupt())
    monkeypatch.setattr(train_mod, "load_train_config", lambda path=None: cfg)
    rc = cli.main(["train", "--train", str(fixture_path), "--no-val", "--run-id", "int-run"])
    assert rc == 130
    last = read_jsonl(get_paths().experiments / "int-run" / "metrics.jsonl")[-1]
    assert last["status"] == "interrupted"


def test_25_import_light():
    proc = subprocess.run([sys.executable, "-c",
                           "import footmemo.cli, footmemo.training, footmemo.training.metrics, "
                           "footmemo.training.train, sys; footmemo.cli.build_parser(); "
                           "print('torch' in sys.modules, 'transformers' in sys.modules)"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "False False"


def test_26_tensorboard_script(repo_root):
    path = repo_root / "scripts" / "run_tensorboard.sh"
    text = path.read_text(encoding="utf-8")
    assert "--host 127.0.0.1" in text
    assert "python -m footmemo.common.config tensorboard_port" in text
    assert ".env" not in text
    assert path.stat().st_mode & stat.S_IXUSR


# ---------------------------------------------------------------- GPU (수동: pytest -m gpu)

@pytest.mark.gpu
@pytest.mark.network
def test_g1_g2_train_5_steps(cfg, fixture_path):
    run_id = f"pytest-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    summary = train_mod.run_training(cfg, train_path=fixture_path, val_path=fixture_path, run_id=run_id,
                                     max_steps=5)
    paths = get_paths()
    exp, out = paths.experiments / run_id, paths.memory_models / run_id
    assert summary["status"] == "completed"
    assert (out / "adapter" / "adapter_config.json").is_file()
    assert not (out / "adapter.tmp").exists()
    rows = read_jsonl(exp / "metrics.jsonl")
    assert any(r["type"] == "train" for r in rows)
    steps = [r["step"] for r in rows]
    assert steps == sorted(steps)
    assert rows[-1]["type"] == "status" and rows[-1]["status"] == "completed"
    assert summary["peak_vram_mib"] > 0
    assert list((exp / "tb").glob("events.*"))
