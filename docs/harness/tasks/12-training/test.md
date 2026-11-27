# 12-training — 테스트 설계

## ① 단위테스트 (pytest, `tests/test_training.py`)
- 기본 실행(CPU): GPU·네트워크·HF 다운로드 없음. 토크나이저가 필요한 테스트는 **가짜 토크나이저**(`apply_chat_template`가 `"<u>{content}</u><a>{content}</a>"`를 반환, `__call__`/`encode`는 공백 분할 토큰 수)를 쓴다.
- 경로는 02 conftest `isolated_root`가 격리(실제 `models/`·`experiments/`에 쓰지 않음).
- 실제 `configs/`(yaml·프롬프트)가 필요한 테스트는 fixture `configs_copy`: `shutil.copytree(repo_root/"configs", isolated_root/"configs")` 후 사용(02 conftest의 격리 루트에는 configs가 없음, 원본은 읽기만).
- `@pytest.mark.gpu`: 실제 Unsloth 로드 + 5 step 학습(수동 `pytest -m gpu`). HF Hub 최초 다운로드가 필요하므로 `network` 마커도 함께 부여.

### CPU 케이스
| # | 대상 | 입력 | 기대 |
|---|---|---|---|
| 1 | `load_train_config` | 실제 `configs/training.yaml` | r=16, alpha=32, bs=1, ga=8, max_seq_len=1024, epochs=3, lr=2e-4, optim `adamw_8bit`, seed 42 (WMP 7장 값) |
| 2 | `TrainConfig.from_dict` | 모르는 키 `foo` / `lora.r` 누락 | 각 `ValueError` |
| 3 | `make_run_id` | tag `smoke`, now=2026-11-28 15:30:00 | `"20261128-153000-smoke"`; tag `"Smoke!"` → `ValueError` |
| 4 | `oom_suggestion` | (1024,16) / (512,16) / (512,8) | `"max_seq_len 1024→512"` / `"lora.r 16→8 (alpha 16)"` / `None` |
| 5 | `load_messages_jsonl` | `tests/fixtures/tiny_train.jsonl` | 20~50행, 각 마지막 role assistant |
| 6 | `load_messages_jsonl` 오류 | role `bot` / 마지막 user / 빈 content / 깨진 JSON | 각 `DataFormatError`, 메시지에 `파일:줄번호` |
| 7 | `build_dataset` | 가짜 토크나이저, max_seq_len=5, 행 3개 중 1개 길이 8 | `DataStats(n_rows=3, truncated=1, max_tokens=8)`, dataset 열 `text` |
| 8 | `compute_eta` | durations [2,2,2], step 3, max 10 | 14.0 |
| 9 | `compute_eta` window | durations 30개(앞 10개 10초, 뒤 20개 1초), step 30, max 40, window 20 | 10.0 |
| 10 | `compute_eta` 경계 | — | [] → None; step==max → 0.0 |
| 11 | `compute_progress` | (5,120) / (0,0) | 0.0417 / 0.0 |
| 12 | `MetricsWriter.write` **형식** | tmp run_dir, train 레코드 | jsonl 1줄: `schema_version=1`, `run_id`, `type="train"`, `ts`가 `Z`로 끝남; csv 헤더 == `CSV_COLUMNS`, 2행째 값 순서 일치, 없는 키 빈칸 |
| 13 | `MetricsWriter.status` | `"failed"`, error_kind `cuda_oom`, suggestion | jsonl 행 `type=status`, csv에는 기록 안 됨 |
| 14 | `MetricsWriter` tb | 가짜 tb_writer(add_scalar 기록) | train 레코드 → `train/loss`, `train/learning_rate`, `train/tokens_per_sec`, `train/peak_vram_mib` 각 1회, step 축 |
| 15 | append·깨진 줄 | 3줄 쓰고 파일 끝에 `{"type":` 추가 후 02 `read_jsonl` | 3행 반환(관리자 읽기 계약) |
| 16 | `make_metrics_callback` on_log | 가짜 state(global_step=5, max_steps=120, epoch=0.125, num_input_tokens_seen 0→4000), 가짜 clock(경과 4초), vram_fn=lambda: 4123.456, logs={"loss":2.43,"learning_rate":1.9e-4,"grad_norm":1.8} | train 레코드: `tokens_per_sec=1000.0`, `peak_vram_mib=4123.5`, `progress=0.0417`, `eta_sec`는 숫자 |
| 17 | 콜백 `num_input_tokens_seen` 없음 | state에 속성 없음 | `tokens_per_sec is None` |
| 18 | 콜백 eval | logs={"eval_loss":1.9} | `type=eval` 레코드 |
| 19 | 콜백 step 비감소 | on_log 여러 번 | 기록된 step 시퀀스 비감소 |
| 20 | `normalize_answer`/`exact_match` | `"Argentina입니다."` vs `" argentina입니다 "` | True; `"France입니다."` → False |
| 21 | GPU 락 실패 | 02 `acquire_gpu_lock("memory-server")`로 격리 루트의 락을 테스트 프로세스가 먼저 잡은 상태(별도 open file description이므로 두 번째 획득 실패 — 02 3.5)에서 `cli.main(["train", "--train", fixture, "--max-steps", "1"])` | 반환 3, stderr `GPU 사용 중: memory-server`, `experiments/`·`models/`에 run 디렉터리 미생성, `unsloth` 미import |
| 22 | `cmd_train` run 디렉터리 충돌 | 같은 run_id 디렉터리 선생성 | 반환 2 |
| 23 | `run_training` OOM 경로 | 학습 단계 함수를 `OutOfMemoryError` 이름의 가짜 예외를 던지는 가짜로 교체(모델 로드는 가짜 객체 주입 — `run_training`이 `_load_model`, `_make_trainer`를 모듈 함수로 분리해 monkeypatch 가능하게 구현, OOM 판별은 13과 같은 `type(exc).__name__ == "OutOfMemoryError"`) | 반환 5, 마지막 jsonl status `failed`·`error_kind=cuda_oom`·`suggestion="max_seq_len 1024→512"`, summary.json status failed, `adapter/` 없음 |
| 24 | `run_training` KeyboardInterrupt | 위와 같은 방식 | 반환 130, status `interrupted` |
| 25 | import 경량성 | `subprocess.run([sys.executable,"-c","import footmemo.cli, footmemo.training, footmemo.training.metrics, sys; print('torch' in sys.modules)"])` | `False` (metrics 모듈 상단에서 transformers/torch import 금지) |
| 26 | `run_tensorboard.sh` | 파일 내용 | `--host 127.0.0.1`, 포트를 `python -m footmemo.common.config tensorboard_port`로 조회, `.env` 직접 참조 없음, 실행 권한 |

### GPU 케이스 (`@pytest.mark.gpu @pytest.mark.network`)
| # | 대상 | 절차 | 기대 |
|---|---|---|---|
| G1 | 5 step 학습 | `run_training(cfg, train_path=fixture, val_path=fixture, run_id="pytest-<ts>", max_steps=5)` (02 conftest 격리 루트 — `get_paths().memory_models`·`.experiments`가 tmp 아래) | 반환 summary status `completed`, `adapter/adapter_config.json` 존재, metrics.jsonl에 train 레코드 ≥1, `peak_vram_mib` > 0, `tb/`에 events 파일 |
| G2 | 어댑터 원자적 저장 | G1 결과 | `adapter.tmp` 없음 |

## ② HITL (GPU — 사용자 실행)
전제: 01 `check_env.py` PASS, Memory 서버 미기동(`nvidia-smi`에 python 프로세스 없음).

| 단계 | 명령/행동 | 확인 포인트 | 기대 결과 |
|---|---|---|---|
| 1 | `footmemo train --train tests/fixtures/tiny_train.jsonl --val tests/fixtures/tiny_train.jsonl --tag fixture --max-steps 20` | 콘솔 진행, 종료 코드 | 0, 마지막 줄 `adapter: models/memory/<run_id>/adapter` |
| 2 | 학습 중 다른 터미널 `watch -n1 nvidia-smi` | 사용 VRAM | 8188 MiB 미만에서 유지(실측값 메모) |
| 3 | 학습 중 다른 터미널 `footmemo train --tag dup --max-steps 1 --train tests/fixtures/tiny_train.jsonl` | GPU 락 | 즉시 종료 코드 3, `GPU 사용 중: train (PID …` |
| 4 | `tail -n 3 experiments/<run_id>/metrics.jsonl` | 형식 | 4.2 표의 키, 마지막 `type=status, status=completed` |
| 5 | `python -m json.tool experiments/<run_id>/summary.json` | 실측 기록 | `peak_vram_mib`, `train_runtime_sec`, `checkpoints[].val_em`(fixture라 값 의미는 없음) 존재 |
| 6 | `scripts/run_tensorboard.sh` → 브라우저 `http://127.0.0.1:6006` | TB 그래프 | `train/loss` 곡선, `train/peak_vram_mib` |
| 7 | 학습 중 Ctrl+C (새 run) | 중단 기록 | 종료 코드 130, status `interrupted`, 이전 줄들 유효 |
| 8 | **OOM 대응 리허설**(선택): `configs/training.yaml` 사본에서 `max_seq_len: 4096`, `per_device_train_batch_size: 16`으로 `--config 사본` 실행 | OOM 처리 | OOM이 나면 종료 코드 5, 출력 `max_seq_len 4096→512` 제안, `adapter/` 없음. (OOM이 안 나면 결과 그대로 기록 — 억지로 만들지 않음) |
| 9 | 결과 보고 | U-2·FR-16 | peak VRAM·tokens/sec·step 시간을 **실측값으로** 기록해 사용자에게 보고(22 smoke 보고에 재사용) |
