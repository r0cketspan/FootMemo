# 12-training — QLoRA 학습·metrics 기록 (스펙)

- 트랙: G(GPU) · 의존: 02(common·CLI·GPU 락·runmeta), 01(GPU 런타임)
- 관련 ID: FR-15, FR-16, FR-17, NFR-01, NFR-02, NFR-03, NFR-13, NFR-17, D16, D17, A2, A10, U-2
- 브랜치: `task/12-training`
- 생성 파일: `src/footmemo/training/__init__.py`(빈 파일, torch import 금지), `data.py`, `metrics.py`, `train.py`, `configs/training.yaml`, `scripts/run_tensorboard.sh`, `tests/fixtures/tiny_train.jsonl`, `tests/test_training.py`
- 수정 파일: `src/footmemo/cli.py`(`COMMAND_MODULES`에 `"footmemo.training.train"` 추가 — `footmemo --help`가 torch를 import하지 않아야 함)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
Qwen2.5-1.5B-Instruct(Unsloth bnb-4bit)를 Unsloth+TRL+PEFT **4bit QLoRA SFT**로 학습해 `models/memory/<run_id>/adapter`에 저장하고, step별 metrics를 `experiments/<run_id>/metrics.jsonl`·`metrics.csv`·`tb/`에 기록한다(관리자 학습 현황 화면 FR-29가 jsonl을 읽음). 종료 시 학습 시간과 **체크포인트별 val 정확도(정규화 EM)** 를 기록한다. 데이터 트랙 없이 `tests/fixtures/tiny_train.jsonl`로 GPU 런타임(U-2)·peak VRAM(FR-16)을 먼저 실측한다.

## 2. 의존 인터페이스
| ID | 시그니처 | 상태 |
|---|---|---|
| C1 | `footmemo.common.config.load_config("training") -> dict`, `load_yaml(path)` | 확정(02) |
| C2 | `get_paths()` → `.memory_models`(=`models/memory`), `.experiments`, `.splits`, `.configs` | 확정(02) |
| C3 | `io.atomic_write_json(path, obj)`, `io.read_jsonl(path)`(깨진 마지막 줄 무시) | 확정(02) |
| C4 | `seed.set_seed(42)` — **`'torch' in sys.modules`일 때만 torch 시드**(02 3.4) → 12는 `import unsloth`(→torch) **이후에** 호출해야 함 | 확정(02) |
| C5 | `gpu_lock.acquire_gpu_lock("train") -> GpuLock`(`release()`), 실패 `GpuLockError`(`exit_code=3`, 메시지 `GPU 사용 중: {owner} (PID …)`) | 확정(02) |
| C6 | `runmeta.collect_run_meta(*, command, config, config_files, prompt_files, data_files, seed, extra) -> dict`, `write_run_meta(out_dir, meta) -> Path`, `utc_now_iso()`(초 단위 `Z`) | 확정(02) |
| C8 | CLI 모듈 계약 `register(subparsers)` + `run(args) -> int`(모듈 최상위 torch 금지), `COMMAND_MODULES`에 `"footmemo.training.train"` 추가. 02 종료 코드: 0/1/2/3(GPU 사용 중)/4(비용) | 확정(02) |
| 외부 | `unsloth.FastLanguageModel.from_pretrained/get_peft_model`, `unsloth.is_bfloat16_supported`, `trl.SFTTrainer/SFTConfig`, `transformers.TrainerCallback`, `torch.utils.tensorboard.SummaryWriter` — **2026.11.12/1.15.0/5.17.0 정확한 인자명은 미확인(U-2)**: 구현 시 설치본 `inspect.signature`로 확인하고 다르면 이 절을 갱신 | 미확인(U-2) |

## 3. 설정 `configs/training.yaml` (WMP 7장 초기값)
```yaml
model_name: unsloth/Qwen2.5-1.5B-Instruct-unsloth-bnb-4bit
load_in_4bit: true            # NF4
max_seq_len: 1024             # OOM 1단계: 512
lora:
  r: 16                       # OOM 2단계: 8
  alpha: 32                   # r 변경 시 alpha = 2r 유지(r 8 → alpha 16) — 코디네이터 기본값 확정
  dropout: 0.0
  target_modules: [q_proj, k_proj, v_proj, o_proj, gate_proj, up_proj, down_proj]   # Attention + MLP
train:
  per_device_train_batch_size: 1
  gradient_accumulation_steps: 8
  num_train_epochs: 3
  learning_rate: 2.0e-4
  optim: adamw_8bit
  gradient_checkpointing: unsloth
  lr_scheduler_type: linear   # WMP 미지정 → HF 기본값을 명시 기록
  warmup_steps: 0             # WMP 미지정 → HF 기본값
  logging_steps: 5
  eval_steps: 50              # val 있을 때만
  save_strategy: epoch
  seed: 42
  train_on_responses_only: true   # 답변 토큰에만 loss (WMP 미지정 — 코디네이터 기본값 확정, 6절)
val_em:
  max_samples: 200            # 체크포인트별 val EM 계산 표본(앞에서부터, 결정적)
  max_new_tokens: 64
data:
  train_path: data/splits/train.jsonl
  val_path: data/splits/val.jsonl
```
- `bf16`은 설정 키가 아니라 `is_bfloat16_supported()` 결과로 정하고 run_meta에 기록(RTX 4060 sm_89는 지원 예상, 미확인).

## 4. 파일별 시그니처

### 4.1 `training/data.py` (torch 없이 import 가능, 토크나이저는 인자로)
```python
class DataFormatError(ValueError): ...
def load_messages_jsonl(path: Path) -> list[list[dict]]
    # 줄마다 {"messages":[...]} 검증: role ∈ {system,user,assistant}, 마지막이 assistant, content 비어있지 않은 str
    # 위반 → DataFormatError(f"{path}:{lineno}: ...") (깨진 줄 무시하지 않음 — 학습 입력은 엄격)
def render_chat(tokenizer, messages: list[dict]) -> str
    # tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=False)
    # system 메시지가 없으면 Qwen 템플릿 기본 system이 삽입됨 → 13 Memory 서버도 **같은 방식(system 없이 user 1개)** 으로 프롬프트를 만들어야 분포 일치(13에 전달할 계약)
def build_dataset(rows: list[list[dict]], tokenizer, max_seq_len: int) -> tuple["datasets.Dataset", DataStats]
    # {"text": render_chat(...)} 데이터셋. 토큰 길이 > max_seq_len 인 행 수를 DataStats.truncated에 기록(행은 유지, 잘림 경고)
@dataclass
class DataStats:
    n_rows: int; truncated: int; max_tokens: int; mean_tokens: float; total_tokens: int
```

### 4.2 `training/metrics.py` (CPU 테스트 대상)
```python
METRICS_SCHEMA_VERSION = 1
CSV_COLUMNS = ["type","step","max_steps","epoch","progress","train_loss","eval_loss","learning_rate",
               "grad_norm","tokens_per_sec","peak_vram_mib","elapsed_sec","eta_sec","val_em","ts"]

def compute_eta(step_durations: Sequence[float], step: int, max_steps: int, window: int = 20) -> float | None
    # 최근 window개 평균 × (max_steps - step). durations 비었거나 step>=max_steps → None / 0.0
def compute_progress(step: int, max_steps: int) -> float    # round(step/max_steps, 4), max_steps<=0 → 0.0

class MetricsWriter:
    def __init__(self, run_dir: Path, run_id: str, *, tb_writer=None, clock=time.time): ...
        # run_dir/metrics.jsonl(append), metrics.csv(없으면 헤더 작성), tb_writer(None이면 TB 생략)
    def write(self, record: dict) -> None
        # record에 schema_version, run_id, ts(02 runmeta.utc_now_iso) 채움 → jsonl 1줄 append + flush + os.fsync
        # type ∈ {train, eval, checkpoint}이면 csv에도 CSV_COLUMNS 순서로 1행(없는 값은 빈칸)
        # tb: train → train/loss, train/learning_rate, train/tokens_per_sec, train/peak_vram_mib (step 축)
        #     eval → eval/loss, checkpoint → eval/val_em
    def status(self, status: str, *, step: int, max_steps: int, **extra) -> None   # type="status"
    def close(self) -> None

class MetricsCallback(transformers.TrainerCallback):   # transformers는 이 클래스 정의 시점에만 import (모듈 상단 X — 함수 내부 팩토리 make_metrics_callback로 생성)
    # on_train_begin: status("running"), 시작 시각 기록
    # on_step_end: step 소요 시간 누적(직전 step_end와의 차)
    # on_log(logs): "loss" 있으면 type=train 레코드, "eval_loss" 있으면 type=eval 레코드
    #   tokens_per_sec = (state.num_input_tokens_seen 증가분)/(경과 시간 증가분); 속성 없거나 0이면 None
    #   peak_vram_mib = vram_fn() (기본 torch.cuda.max_memory_allocated()/2**20, 소수 1자리)
def make_metrics_callback(writer: MetricsWriter, *, vram_fn=None, clock=time.monotonic) -> "TrainerCallback"
```

**`metrics.jsonl` 형식 (관리자 학습 현황 FR-29의 계약 — 18·20이 읽음)**
- 한 줄 = JSON 객체 1개, UTF-8, append 전용. 읽는 쪽은 깨진 마지막 줄 무시(A10).
- 공통 키: `schema_version`(1), `run_id`, `type`, `step`(정수, 0부터), `ts`(UTC ISO8601 `Z`).
- 증분 조회(`metrics?since_step=N`)는 `step > N` 행 반환으로 충분하도록 **step은 비감소**(같은 step에 train·eval 공존 가능).

| type | 추가 키(값이 없으면 `null`) | 쓰는 시점 |
|---|---|---|
| `status` | `status` ∈ `running`·`completed`·`failed`·`interrupted`, `max_steps`, `error_kind`(`cuda_oom`·`exception`·null), `message`, `suggestion`(OOM 시 다음 설정 제안 문자열) | 시작·종료 |
| `train` | `max_steps, epoch, progress, train_loss, learning_rate, grad_norm, tokens_per_sec, peak_vram_mib, elapsed_sec, eta_sec` | `logging_steps`마다 |
| `eval` | `max_steps, epoch, progress, eval_loss, peak_vram_mib, elapsed_sec` | `eval_steps`마다(val 있을 때) |
| `checkpoint` | `checkpoint`(디렉터리명), `epoch`, `val_em`, `val_n` | 학습 종료 후 체크포인트별 val EM 계산 시 |

예:
```jsonl
{"schema_version":1,"run_id":"20261128-153000-smoke","type":"status","step":0,"status":"running","max_steps":120,"error_kind":null,"message":null,"suggestion":null,"ts":"2026-11-28T06:30:00.000Z"}
{"schema_version":1,"run_id":"20261128-153000-smoke","type":"train","step":5,"max_steps":120,"epoch":0.125,"progress":0.0417,"train_loss":2.4312,"learning_rate":0.0001917,"grad_norm":1.83,"tokens_per_sec":905.2,"peak_vram_mib":4123.5,"elapsed_sec":41.2,"eta_sec":946.0,"ts":"2026-11-28T06:30:41.200Z"}
{"schema_version":1,"run_id":"20261128-153000-smoke","type":"checkpoint","step":40,"checkpoint":"checkpoint-40","epoch":1.0,"val_em":0.18,"val_n":50,"ts":"..."}
{"schema_version":1,"run_id":"20261128-153000-smoke","type":"status","step":120,"status":"completed","max_steps":120,"error_kind":null,"message":null,"suggestion":null,"ts":"..."}
```
- 진행 중 판정: 마지막 status가 `running`이면 진행 중. 프로세스가 강제 종료(SIGKILL·WSL 종료)되면 종료 status가 없으므로 **화면은 마지막 `ts` 경과로 "응답 없음" 표시**(18·20 책임 — 전달 사항).

### 4.3 `training/train.py`
```python
@dataclass(frozen=True)
class TrainConfig: ...   # 3장 yaml을 그대로 담는 dataclass, from_dict(d) 정적 메서드(모르는 키 → ValueError, 누락 키 → ValueError)
def load_train_config(path: Path | None = None) -> TrainConfig
def make_run_id(tag: str, now: datetime | None = None) -> str     # "YYYYMMDD-HHMMSS-<tag>", tag는 [a-z0-9-]만(아니면 ValueError)
def oom_suggestion(cfg: TrainConfig) -> str | None
    # max_seq_len > 512 → "max_seq_len {cur}→512"
    # elif lora.r > 8  → "lora.r {cur}→8 (alpha {2*8})"
    # else None (추가 자동 제안 없음 — 사용자 판단)
def normalize_answer(s: str) -> str    # NFKC → casefold → 공백·구두점 제거 (12 내부 val EM 전용; 21 평가 지표와 별개로 'val_em_normalized_exact'로 명시)
def exact_match(pred: str, gold: str) -> bool
def generate_answers(model, tokenizer, questions: list[str], max_new_tokens: int) -> list[str]
    # FastLanguageModel.for_inference(model); greedy(do_sample=False); 프롬프트 = render_chat([user]) + generation prompt
def run_training(cfg: TrainConfig, *, train_path: Path, val_path: Path | None, run_id: str,
                 max_steps: int | None = None, resume: bool = False) -> dict   # summary 반환
def register(subparsers) -> None
def run(args) -> int      # cmd_train
```
`footmemo train [--config configs/training.yaml] [--train PATH] [--val PATH|--no-val] [--tag smoke | --run-id ID] [--max-steps N] [--resume RUN_ID]`
- `--run-id ID`: run_id를 직접 지정(`[a-z0-9-]`만, 22·23이 `train-<id>` 형식으로 사용). 없으면 `make_run_id(tag)`. 이미 존재하면 종료 2.
- 표준출력 마지막 줄은 항상 `run_id=<run_id>`(성공·실패 모두, 디렉터리 생성 후) — 22·23 스크립트가 파싱.

`run_training` 순서:
1. `lock = acquire_gpu_lock("train")` (try/finally `release`) — 실패 시 `GpuLockError`를 그대로 올려 cli.main이 메시지 출력 후 종료 코드 **3**(모델·디렉터리 생성 전).
2. 경로: `exp = experiments/<run_id>/`, `out = models/memory/<run_id>/`. 새 run에서 이미 존재 → 종료 코드 2(덮어쓰기 금지, A10). `--resume`은 둘 다 존재해야 함.
2b. (GPU 로드 전) `load_messages_jsonl`로 train/val 형식 검사 — `DataFormatError`면 종료 코드 2.
3. `import unsloth`(transformers/trl보다 **먼저**, torch도 여기서 로드) → `torch.cuda.is_available()` 검사(아니면 6) → `set_seed(42)` → `exp`·`out` 디렉터리 생성, `MetricsWriter` 열고 status `running`.
4. `FastLanguageModel.from_pretrained(model_name, max_seq_length=max_seq_len, load_in_4bit=True, dtype=None)` → `get_peft_model(r, lora_alpha, target_modules, lora_dropout, bias="none", use_gradient_checkpointing="unsloth", random_state=42)`.
5. 데이터셋(4.1). `train_on_responses_only`가 true면 Unsloth의 응답 전용 마스킹 적용(Qwen 마커 `<|im_start|>user\n`/`<|im_start|>assistant\n`; API 존재 미확인 — 없으면 false로 진행하고 run_meta에 기록, 사용자 보고). 이어서 `write_run_meta(exp, collect_run_meta(command="train", config=asdict(cfg), config_files=[configs/training.yaml], data_files=[train, val], extra={"bf16", "gpu_name", "data_stats", "max_steps", "train_on_responses_only_applied"}))`.
6. `SFTTrainer(model, tokenizer/processing_class, train_dataset, eval_dataset, args=SFTConfig(output_dir=out/"checkpoints", per_device_train_batch_size, gradient_accumulation_steps, num_train_epochs, max_steps(옵션 시), learning_rate, optim, lr_scheduler_type, warmup_steps, logging_steps, eval_strategy="steps" if val else "no", eval_steps, save_strategy, seed, bf16, fp16=not bf16, report_to="none", dataset_text_field="text", max_length=max_seq_len, packing=False, include_num_input_tokens_seen=True), callbacks=[metrics_cb])`. TensorBoard는 `report_to`가 아니라 MetricsWriter의 SummaryWriter(`exp/tb`)로만 기록(중복 방지).
7. `trainer.train(resume_from_checkpoint=resume or None)`.
8. 어댑터 저장: `out/adapter.tmp/`에 `model.save_pretrained` + `tokenizer.save_pretrained` → `os.replace` → `out/adapter/` (13이 반쯤 쓴 어댑터를 읽지 않게).
9. 체크포인트별 val EM: `out/checkpoints/checkpoint-*`를 step 순으로, 각 어댑터 가중치를 로드(`model.load_adapter(path, adapter_name=…)`→`set_adapter`)해 val 앞 `max_samples`개 생성 → `checkpoint` 레코드. val 없으면 생략.
10. `summary.json`(원자적, `exp/`): `run_id, status, started_at, ended_at, train_runtime_sec, max_steps, global_step, final_train_loss, peak_vram_mib, peak_vram_reserved_mib, checkpoints:[{checkpoint, step, val_em, val_n}], best_checkpoint, adapter_path, config, data_stats, bf16, oom_suggestion`. 마지막에 `status completed`.

예외 처리(실패해도 기록은 남긴다):
| 예외 | 기록 | 종료 코드 |
|---|---|---|
| `torch.OutOfMemoryError`(=`torch.cuda.OutOfMemoryError`) | status `failed`, `error_kind=cuda_oom`, `suggestion=oom_suggestion(cfg)`, summary.json status failed, 어댑터 미저장 | 5 |
| `KeyboardInterrupt` | status `interrupted`(마지막 체크포인트 경로 message) | 130 |
| 그 외 `Exception` | status `failed`, `error_kind=exception`, message=예외 문자열 | 1 |
| `DataFormatError` | GPU 로드 전 검사 → status 미기록, 메시지만 | 2 |
OOM 시 **자동 재시도·자동 설정 변경 없음**(arch 9장: config 수정 후 새 run). 출력 예: `CUDA OOM. 다음 시도: configs/training.yaml 에서 max_seq_len 1024→512 후 새 run`.

## 5. RTX 4060 8GB OOM 대응 절차 (FR-16)
1. 1차 smoke(fixture, `--max-steps 20`)에서 peak VRAM 실측 → summary·metrics에 기록. 실측 전에는 "충분하다" 판단 금지(NFR-13).
2. OOM 발생 → 출력된 `suggestion`대로 `configs/training.yaml`의 `max_seq_len: 512`로 **사용자 승인 후** 수정 → 새 run_id로 재실행(이전 run 디렉터리 보존).
3. 그래도 OOM → `lora.r: 8`, `lora.alpha: 16` → 새 run.
4. 그래도 OOM → 자동 제안 없음. 다른 GPU 사용 프로세스(nvidia-smi, Windows 쪽 포함) 확인 후 사용자에게 보고.
- 512 적용 전, 실제 데이터 토큰 길이 분포(`DataStats.max_tokens`)가 512 이하인지 run_meta로 확인 → 이하이면 512로 줄여도 잘림 없음(QA는 짧을 것으로 예상, 미실측).
- 학습 중 Memory 서버가 GPU를 잡고 있으면 락이 먼저 실패하므로 OOM과 구분됨.

## 6. 기본값(코디네이터 확정 — WMP 미지정 항목)
- `train_on_responses_only: true` — WMP는 미지정. 질문 토큰까지 loss에 넣으면 질문 문장 암기에 용량을 쓰므로 응답 전용 마스킹을 기본으로 둠. 사용자 이의 시 false.
- r 축소 시 alpha=2r 유지.
- `logging_steps: 5`, `eval_steps: 50`, `val_em.max_samples: 200` — 비용(시간)과 화면 갱신 사이 초기값.

## 7. `scripts/run_tensorboard.sh`
```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="$(.venv/bin/python -m footmemo.common.config tensorboard_port)"   # 02 3.1: env > .env > 기본 6006
exec .venv/bin/tensorboard --logdir experiments --host 127.0.0.1 --port "$PORT"
```
(스크립트는 `.env`를 직접 source하지 않음 — 02의 설정 조회 진입점이 비밀값 없이 포트만 출력)

## 8. `tests/fixtures/tiny_train.jsonl`
- 손으로 쓴 30줄, `messages` 형식(user 한국어 질문 + 영문 고유명사, assistant 한 문장). 예: `2022년 FIFA 남자 월드컵 우승국은?` → `Argentina입니다.` 공개적으로 널리 알려진 사실만 사용(2018·2022 우승/준우승/개최국, 골든볼 등). 런타임·VRAM 검증용이며 학습 품질 평가용 아님.

## 9. 엣지케이스
- `--max-steps`가 1 epoch보다 짧으면 `save_strategy=epoch` 체크포인트가 없음 → 종료 시 최종 어댑터만, `checkpoints: []`.
- val 행 < `max_samples` → 전부 사용.
- `num_input_tokens_seen` 미지원 → `tokens_per_sec: null`(실측 안 된 값은 쓰지 않음, NFR-13).
- CUDA 없음 → `torch.cuda.is_available()` False면 GPU 로드 전 종료 코드 6, 메시지 "GPU 없음". (종료 코드 5·6은 이 명령 전용 — 02 공통 0~4와 겹치지 않게)
- 같은 초에 두 번 실행 → run_id 충돌 → 종료 코드 2(덮어쓰기 금지).

## 10. 완료 기준 (DoD)
1. `pytest tests/test_training.py` (기본, CPU) 통과.
2. `pytest -m gpu tests/test_training.py` 통과(GPU 5 step, 수동 실행).
3. `footmemo train --train tests/fixtures/tiny_train.jsonl --val tests/fixtures/tiny_train.jsonl --tag fixture --max-steps 20` → `models/memory/<run_id>/adapter/` + `experiments/<run_id>/{metrics.jsonl,metrics.csv,tb/,run_meta.json,summary.json}` 생성, summary에 **실측 peak VRAM** 기록, 마지막 status `completed`.
4. 락 보유 중 두 번째 `footmemo train`이 즉시 종료 코드 3.
5. `footmemo --help` 실행 시 `torch` 미import(`python -X importtime` 또는 `sys.modules` 검사).
