# -*- coding: utf-8 -*-
"""12-training 테스트: 설정·데이터 검증·metrics 기록·콜백·val EM·학습 CLI 실패 경로.

원칙: 기본(CPU)은 GPU·네트워크·HF 다운로드 없음 — GPU 경계 함수(_init_runtime·_load_model 등)를
monkeypatch 해 실패 기록 경로만 검증한다. 실제 학습(G1, G2)은 gpu·network 마커로 수동 실행(`pytest -m gpu`).
케이스 번호는 docs/harness/tasks/12-training/test.md 기준.
"""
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


# ─────────────────────────────────────────────
# 소형 학습 fixture 경로
# ─────────────────────────────────────────────
@pytest.fixture
def fixture_path(repo_root) -> Path:
    """tests/fixtures/tiny_train.jsonl 경로."""
    return repo_root / "tests" / "fixtures" / "tiny_train.jsonl"


# ─────────────────────────────────────────────
# 격리 루트 configs 복사
# ─────────────────────────────────────────────
@pytest.fixture
def configs_copy(repo_root, isolated_root) -> Path:
    """실제 configs 를 격리 루트로 복사한다."""
    dst = isolated_root / "configs"
    shutil.copytree(repo_root / "configs", dst)
    return dst


# ─────────────────────────────────────────────
# 실제 학습 설정
# ─────────────────────────────────────────────
@pytest.fixture
def cfg(repo_root) -> TrainConfig:
    """저장소 configs/training.yaml 로 만든 TrainConfig."""
    return load_train_config(repo_root / "configs" / "training.yaml")


# ─────────────────────────────────────────────
# 가짜 토크나이저
# - 공백 분리 = 토큰 — 길이 계산을 예측 가능하게
# ─────────────────────────────────────────────
class FakeTokenizer:
    """채팅 템플릿·토큰화를 단순 문자열 처리로 흉내 낸다."""
    # ─────────────────────────────────────────────
    # 가짜 채팅 템플릿
    # ─────────────────────────────────────────────
    def apply_chat_template(self, messages, tokenize=False, add_generation_prompt=False):
        """user·assistant 내용을 태그로 감싼다."""
        user = next(m["content"] for m in messages if m["role"] == "user")
        assistant = messages[-1]["content"]
        return f"<u>{user}</u><a>{assistant}</a>"

    # ─────────────────────────────────────────────
    # 가짜 토큰화
    # ─────────────────────────────────────────────
    def encode(self, text, add_special_tokens=False):
        """공백으로 나눈 목록을 토큰으로 반환한다."""
        return text.split()

    # ─────────────────────────────────────────────
    # 가짜 토크나이저 호출
    # ─────────────────────────────────────────────
    def __call__(self, text, **kwargs):
        """input_ids dict 를 반환한다."""
        return {"input_ids": self.encode(text)}


# ---------------------------------------------------------------- config / ids

# ─────────────────────────────────────────────
# 학습 설정 로드
# - 12 test.md #1
# ─────────────────────────────────────────────
def test_1_load_train_config(cfg):
    """실제 training.yaml 값이 WMP 초기값과 같다(FR-15)."""
    assert cfg.lora.r == 16 and cfg.lora.alpha == 32
    assert cfg.train.per_device_train_batch_size == 1 and cfg.train.gradient_accumulation_steps == 8
    assert cfg.max_seq_len == 1024 and cfg.train.num_train_epochs == 3
    assert cfg.train.learning_rate == pytest.approx(2e-4)
    assert cfg.train.optim == "adamw_8bit" and cfg.train.seed == 42
    assert cfg.train.train_on_responses_only is True


# ─────────────────────────────────────────────
# 기본 경로 설정 로드
# - 12 test.md #1 변형
# ─────────────────────────────────────────────
def test_1b_load_train_config_default_path(configs_copy):
    """경로 생략 시 configs/training.yaml 을 읽는다."""
    assert load_train_config().lora.r == 16


# ─────────────────────────────────────────────
# 설정 키 오류
# - 12 test.md #2
# ─────────────────────────────────────────────
def test_2_from_dict_errors(repo_root):
    """모르는 키·누락 키는 ValueError."""
    import yaml

    raw = yaml.safe_load((repo_root / "configs" / "training.yaml").read_text(encoding="utf-8"))
    with pytest.raises(ValueError):
        TrainConfig.from_dict({**raw, "foo": 1})
    missing = {**raw, "lora": {k: v for k, v in raw["lora"].items() if k != "r"}}
    with pytest.raises(ValueError):
        TrainConfig.from_dict(missing)


# ─────────────────────────────────────────────
# run_id 생성
# - 12 test.md #3
# ─────────────────────────────────────────────
def test_3_make_run_id():
    """시각-tag 형식이고 허용 외 문자는 ValueError."""
    assert make_run_id("smoke", datetime(2026, 11, 28, 15, 30, 0)) == "20261128-153000-smoke"
    with pytest.raises(ValueError):
        make_run_id("Smoke!")


# ─────────────────────────────────────────────
# OOM 제안
# - 12 test.md #4
# ─────────────────────────────────────────────
def test_4_oom_suggestion(cfg):
    """max_seq_len → lora.r 순으로 제안하고 더 없으면 None."""
    assert oom_suggestion(cfg) == "max_seq_len 1024→512"
    c512 = replace(cfg, max_seq_len=512)
    assert oom_suggestion(c512) == "lora.r 16→8 (alpha 16)"
    assert oom_suggestion(replace(c512, lora=replace(cfg.lora, r=8, alpha=16))) is None


# ---------------------------------------------------------------- data

# ─────────────────────────────────────────────
# fixture 로드
# - 12 test.md #5
# ─────────────────────────────────────────────
def test_5_load_fixture(fixture_path):
    """fixture 행 수가 범위 안이고 마지막 role 이 assistant."""
    rows = load_messages_jsonl(fixture_path)
    assert 20 <= len(rows) <= 50
    assert all(r[-1]["role"] == "assistant" for r in rows)


# ─────────────────────────────────────────────
# 학습 입력 오류
# - 12 test.md #6
# ─────────────────────────────────────────────
@pytest.mark.parametrize("line", [
    json.dumps({"messages": [{"role": "bot", "content": "x"}, {"role": "assistant", "content": "y"}]}),
    json.dumps({"messages": [{"role": "assistant", "content": "y"}, {"role": "user", "content": "x"}]}),
    json.dumps({"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": ""}]}),
    '{"messages": [',
])
def test_6_load_errors(tmp_path, line):
    """형식 위반 줄은 경로:줄 번호가 담긴 DataFormatError."""
    good = json.dumps({"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]})
    path = tmp_path / "bad.jsonl"
    path.write_text(good + "\n" + line + "\n" + good + "\n", encoding="utf-8")
    with pytest.raises(DataFormatError) as ei:
        load_messages_jsonl(path)
    assert f"{path}:2" in str(ei.value)


# ─────────────────────────────────────────────
# 데이터셋 구성
# - 12 test.md #7
# ─────────────────────────────────────────────
def test_7_build_dataset():
    """max_seq_len 초과 행 수와 최대 토큰 수를 센다."""
    rows = [
        [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}],
        [{"role": "user", "content": "a b c d e"}, {"role": "assistant", "content": "e f g h"}],
        [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}],
    ]
    ds, stats = build_dataset(rows, FakeTokenizer(), max_seq_len=5)
    assert (stats.n_rows, stats.truncated, stats.max_tokens) == (3, 1, 8)
    assert ds.column_names == ["text"]


# ---------------------------------------------------------------- eta / progress

# ─────────────────────────────────────────────
# ETA 계산
# - 12 test.md #8
# ─────────────────────────────────────────────
def test_8_eta():
    """평균 step 시간 × 남은 step."""
    assert compute_eta([2, 2, 2], 3, 10) == 14.0


# ─────────────────────────────────────────────
# ETA window
# - 12 test.md #9
# ─────────────────────────────────────────────
def test_9_eta_window():
    """최근 window 개 step 만 평균한다."""
    assert compute_eta([10.0] * 10 + [1.0] * 20, 30, 40, window=20) == 10.0


# ─────────────────────────────────────────────
# ETA 경계
# - 12 test.md #10
# ─────────────────────────────────────────────
def test_10_eta_edges():
    """기록 없음은 None, 완료 시 0.0."""
    assert compute_eta([], 3, 10) is None
    assert compute_eta([1.0], 10, 10) == 0.0


# ─────────────────────────────────────────────
# 진행률
# - 12 test.md #11
# ─────────────────────────────────────────────
def test_11_progress():
    """step/max_steps, max_steps 0 이면 0.0."""
    assert compute_progress(5, 120) == 0.0417
    assert compute_progress(0, 0) == 0.0


# ---------------------------------------------------------------- MetricsWriter

# ─────────────────────────────────────────────
# metrics 기록 형식
# - 12 test.md #12
# ─────────────────────────────────────────────
def test_12_write_format(tmp_path):
    """jsonl 공통 키·null 값과 csv 열 순서가 계약과 같다."""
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


# ─────────────────────────────────────────────
# status 기록
# - 12 test.md #13
# ─────────────────────────────────────────────
def test_13_status(tmp_path):
    """status 레코드는 jsonl 에만, csv 에는 헤더만."""
    w = MetricsWriter(tmp_path, "rid")
    w.status("failed", step=3, max_steps=10, error_kind="cuda_oom", message="oom", suggestion="max_seq_len 1024→512")
    w.close()
    r = read_jsonl(tmp_path / "metrics.jsonl")[-1]
    assert r["type"] == "status" and r["status"] == "failed" and r["error_kind"] == "cuda_oom"
    assert r["suggestion"] == "max_seq_len 1024→512"
    assert (tmp_path / "metrics.csv").read_text(encoding="utf-8").strip().splitlines() == [",".join(CSV_COLUMNS)]


# ─────────────────────────────────────────────
# 가짜 TensorBoard writer
# ─────────────────────────────────────────────
class FakeTb:
    """add_scalar 호출을 기록한다."""
    # ─────────────────────────────────────────────
    # 기록 초기화
    # ─────────────────────────────────────────────
    def __init__(self):
        """호출 기록 목록을 만든다."""
        self.calls = []

    # ─────────────────────────────────────────────
    # 스칼라 기록
    # ─────────────────────────────────────────────
    def add_scalar(self, tag, value, step):
        """(tag, 값, step) 을 기록한다."""
        self.calls.append((tag, value, step))

    # ─────────────────────────────────────────────
    # flush 대역
    # ─────────────────────────────────────────────
    def flush(self):
        """아무것도 하지 않는다."""
        pass

    # ─────────────────────────────────────────────
    # close 대역
    # ─────────────────────────────────────────────
    def close(self):
        """아무것도 하지 않는다."""
        pass


# ─────────────────────────────────────────────
# TensorBoard 기록
# - 12 test.md #14
# ─────────────────────────────────────────────
def test_14_tb(tmp_path):
    """train 레코드가 태그별 한 번씩 같은 step 으로 기록된다."""
    tb = FakeTb()
    w = MetricsWriter(tmp_path, "rid", tb_writer=tb)
    w.write({"type": "train", "step": 5, "train_loss": 2.0, "learning_rate": 1e-4, "tokens_per_sec": 900.0,
             "peak_vram_mib": 4000.0})
    w.close()
    tags = [c[0] for c in tb.calls]
    for tag in ("train/loss", "train/learning_rate", "train/tokens_per_sec", "train/peak_vram_mib"):
        assert tags.count(tag) == 1
    assert all(c[2] == 5 for c in tb.calls)


# ─────────────────────────────────────────────
# 깨진 꼬리 줄
# - 12 test.md #15
# ─────────────────────────────────────────────
def test_15_broken_tail(tmp_path):
    """쓰다 만 마지막 줄은 읽을 때 무시된다."""
    w = MetricsWriter(tmp_path, "rid")
    for step in range(3):
        w.write({"type": "train", "step": step, "train_loss": 1.0})
    w.close()
    with open(tmp_path / "metrics.jsonl", "a", encoding="utf-8") as f:
        f.write('{"type":')
    assert len(read_jsonl(tmp_path / "metrics.jsonl")) == 3


# ─────────────────────────────────────────────
# 체크포인트 TB x축
# - 12 test.md #14 변형
# ─────────────────────────────────────────────
def test_14b_checkpoint_tb_axis(tmp_path):
    """checkpoint 레코드는 TB 에 checkpoint_step, jsonl 에 global_step 으로 기록된다."""
    tb = FakeTb()
    w = MetricsWriter(tmp_path, "rid", tb_writer=tb)
    w.write({"type": "checkpoint", "step": 20, "checkpoint": "checkpoint-4", "checkpoint_step": 4, "val_em": 0.5})
    w.close()
    assert tb.calls == [("eval/val_em", 0.5, 4)]
    assert read_jsonl(tmp_path / "metrics.jsonl")[0]["step"] == 20


# ---------------------------------------------------------------- callback

# ─────────────────────────────────────────────
# 수동 시계
# ─────────────────────────────────────────────
class Clock:
    """테스트가 직접 진행시키는 monotonic 시계."""
    # ─────────────────────────────────────────────
    # 시각 초기화
    # ─────────────────────────────────────────────
    def __init__(self):
        """시각을 100.0 으로 둔다."""
        self.t = 100.0

    # ─────────────────────────────────────────────
    # 현재 시각
    # ─────────────────────────────────────────────
    def __call__(self):
        """현재 시각을 반환한다."""
        return self.t


# ─────────────────────────────────────────────
# 가짜 TrainerState
# ─────────────────────────────────────────────
def _state(**kw):
    """기본값을 채운 SimpleNamespace 상태를 만든다."""
    base = dict(global_step=0, max_steps=120, epoch=0.0, num_input_tokens_seen=0)
    base.update(kw)
    return SimpleNamespace(**base)


# ─────────────────────────────────────────────
# 콜백 train 기록
# - 12 test.md #16
# ─────────────────────────────────────────────
def test_16_callback_train(tmp_path):
    """tokens/sec·peak VRAM·진행률·ETA 가 계산된다."""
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


# ─────────────────────────────────────────────
# 토큰 수 속성 없음
# - 12 test.md #17
# ─────────────────────────────────────────────
def test_17_callback_no_tokens_attr(tmp_path):
    """num_input_tokens_seen 이 없으면 tokens_per_sec None."""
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


# ─────────────────────────────────────────────
# 콜백 eval 기록·step 비감소
# - 12 test.md #18, #19
# ─────────────────────────────────────────────
def test_18_19_callback_eval_and_monotonic(tmp_path):
    """eval_loss 가 eval 레코드로 기록되고 step 이 비감소다."""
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

# ─────────────────────────────────────────────
# val EM 정규화
# - 12 test.md #20
# ─────────────────────────────────────────────
def test_20_exact_match():
    """공백·구두점·대소문자 차이는 같은 답으로 본다."""
    assert normalize_answer("Argentina입니다.") == normalize_answer(" argentina입니다 ")
    assert exact_match("Argentina입니다.", " argentina입니다 ")
    assert not exact_match("France입니다.", "Argentina입니다.")


# ---------------------------------------------------------------- CLI / run_training

# ─────────────────────────────────────────────
# 생성된 run 디렉터리 목록
# ─────────────────────────────────────────────
def _run_dirs():
    """experiments·models/memory 아래 디렉터리 목록."""
    paths = get_paths()
    return [p for base in (paths.experiments, paths.memory_models) if base.exists() for p in base.iterdir()]


# ─────────────────────────────────────────────
# GPU 락 사용 중
# - 12 test.md #21
# ─────────────────────────────────────────────
def test_21_gpu_lock_busy(configs_copy, fixture_path, isolated_root):
    """락이 잡혀 있으면 exit 3, torch 미로드, run 디렉터리 없음."""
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


# ─────────────────────────────────────────────
# run 디렉터리 충돌
# - 12 test.md #22
# ─────────────────────────────────────────────
def test_22_run_dir_conflict(configs_copy, fixture_path):
    """같은 run_id 디렉터리가 있으면 덮어쓰지 않고 exit 2."""
    (get_paths().experiments / "dup-run").mkdir(parents=True)
    rc = cli.main(["train", "--train", str(fixture_path), "--no-val", "--run-id", "dup-run", "--max-steps", "1"])
    assert rc == 2


# ─────────────────────────────────────────────
# 잘못된 학습 데이터
# - 12 test.md #22 변형
# ─────────────────────────────────────────────
def test_22b_bad_data(configs_copy, tmp_path, capsys):
    """데이터 오류는 run 디렉터리 생성 전에 exit 2."""
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"messages": []}\n', encoding="utf-8")
    rc = cli.main(["train", "--train", str(bad), "--no-val", "--run-id", "bad-data"])
    assert rc == 2
    assert f"{bad}:1" in capsys.readouterr().err
    assert _run_dirs() == []


# ─────────────────────────────────────────────
# CUDA OOM 대역 예외
# - 학습 코드는 클래스 이름으로 OOM 판별
# ─────────────────────────────────────────────
class OutOfMemoryError(RuntimeError):
    """torch OutOfMemoryError 대역."""
    pass


# ─────────────────────────────────────────────
# 가짜 Trainer
# ─────────────────────────────────────────────
class FakeTrainer:
    """train() 에서 지정 예외를 던지는 Trainer."""
    # ─────────────────────────────────────────────
    # 예외·상태 설정
    # ─────────────────────────────────────────────
    def __init__(self, exc):
        """던질 예외와 가짜 state 를 저장한다."""
        self.exc = exc
        self.state = SimpleNamespace(global_step=2, max_steps=10, log_history=[])

    # ─────────────────────────────────────────────
    # 학습 대역
    # ─────────────────────────────────────────────
    def train(self, resume_from_checkpoint=None):
        """지정 예외를 던진다."""
        raise self.exc


# ─────────────────────────────────────────────
# GPU 경계 함수 교체
# - 런타임·모델·Trainer 를 가짜로 바꿔 실패 경로만 실행
# ─────────────────────────────────────────────
def _patch_gpu(monkeypatch, exc):
    """GPU 가 필요한 함수들을 monkeypatch 한다."""
    monkeypatch.setattr(train_mod, "_init_runtime", lambda: {"bf16": True, "gpu_name": "fake"})
    monkeypatch.setattr(train_mod, "_make_tb_writer", lambda path: None)
    monkeypatch.setattr(train_mod, "_load_model", lambda cfg: (object(), FakeTokenizer()))
    monkeypatch.setattr(train_mod, "make_metrics_callback", lambda writer: None)
    monkeypatch.setattr(train_mod, "_make_trainer", lambda *a, **k: (FakeTrainer(exc), True))


# ─────────────────────────────────────────────
# 학습 OOM 경로
# - 12 test.md #23
# ─────────────────────────────────────────────
def test_23_oom(monkeypatch, cfg, fixture_path, capsys):
    """exit 5, 제안·실패 상태가 metrics·summary 에 기록되고 어댑터 없음."""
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


# ─────────────────────────────────────────────
# 학습 중단 경로
# - 12 test.md #24
# ─────────────────────────────────────────────
def test_24_interrupt(monkeypatch, cfg, fixture_path):
    """Ctrl+C 는 exit 130, status interrupted."""
    _patch_gpu(monkeypatch, KeyboardInterrupt())
    monkeypatch.setattr(train_mod, "load_train_config", lambda path=None: cfg)
    rc = cli.main(["train", "--train", str(fixture_path), "--no-val", "--run-id", "int-run"])
    assert rc == 130
    last = read_jsonl(get_paths().experiments / "int-run" / "metrics.jsonl")[-1]
    assert last["status"] == "interrupted"


# ─────────────────────────────────────────────
# 학습 모듈 경량 import
# - 12 test.md #25
# ─────────────────────────────────────────────
def test_25_import_light():
    """CLI·학습 모듈 import 가 torch·transformers 를 로드하지 않는다."""
    proc = subprocess.run([sys.executable, "-c",
                           "import footmemo.cli, footmemo.training, footmemo.training.metrics, "
                           "footmemo.training.train, sys; footmemo.cli.build_parser(); "
                           "print('torch' in sys.modules, 'transformers' in sys.modules)"],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "False False"


# ─────────────────────────────────────────────
# TensorBoard 스크립트
# - 12 test.md #26
# ─────────────────────────────────────────────
def test_26_tensorboard_script(repo_root):
    """127.0.0.1 바인드·설정 조회·.env 미참조·실행 권한."""
    path = repo_root / "scripts" / "run_tensorboard.sh"
    text = path.read_text(encoding="utf-8")
    assert "--host 127.0.0.1" in text
    assert "python -m footmemo.common.config tensorboard_port" in text
    assert ".env" not in text
    assert path.stat().st_mode & stat.S_IXUSR


# ---------------------------------------------------------------- GPU (수동: pytest -m gpu)

# ─────────────────────────────────────────────
# 실제 5 step 학습
# - 12 test.md G1, G2 (gpu·network 마커, 수동)
# ─────────────────────────────────────────────
@pytest.mark.gpu
@pytest.mark.network
def test_g1_g2_train_5_steps(cfg, fixture_path):
    """5 step 학습 후 어댑터 원자적 저장·metrics·TB 기록을 확인한다."""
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
