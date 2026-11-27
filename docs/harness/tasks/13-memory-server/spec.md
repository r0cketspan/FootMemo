# 13-memory-server — Memory 모델 로드·서버(8011) (스펙)

- 트랙: G · 의존: 12(chat 템플릿 계약·어댑터 형식), 02(Memory API 계약·GPU 락·설정)
- 관련 ID: FR-19, NFR-02, NFR-10, A1, A2, A11
- 브랜치: `task/13-memory-server`
- 생성 파일: `src/footmemo/memory/model.py`, `src/footmemo/memory/server.py`, `scripts/run_memory.sh`, `tests/test_memory_server.py`
- 수정 파일: 없음(`memory/__init__.py`·`schemas.py`는 02 소유, 변경 금지)
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
베이스 Qwen2.5-1.5B-Instruct 4bit에 **선택적으로** LoRA 어댑터(`MEMORY_ADAPTER_PATH`)를 얹어 1회 로드하고, 02의 Memory API 계약으로 `POST /api/v1/memory/query`·`GET /api/v1/memory/health`를 127.0.0.1:8001에서 제공한다. 생성 함수는 평가(21)의 in-process `MemoryClient`가 그대로 재사용한다(A11). 어댑터가 없으면 베이스 Qwen으로 동작(W 트랙 수동 확인·`QWEN_BASE` 평가용).

## 2. 의존 인터페이스
| ID | 시그니처 | 상태 |
|---|---|---|
| C1 | `get_settings()`: `memory_host`(127.0.0.1), `memory_port`(8011), `memory_adapter_path: Path \| None`(env `MEMORY_ADAPTER_PATH`, 상대경로는 루트 기준 절대화, 존재 검사는 13 책임); `load_config("training")["model_name"]` = 베이스 모델 ID(학습과 동일 베이스 보장) | 확정(02) |
| C5 | `acquire_gpu_lock("memory-server") -> GpuLock`(`release()`), 실패 `GpuLockError`(exit_code 3) | 확정(02) |
| C7 | `footmemo.memory.schemas`: `MEMORY_QUERY_PATH`, `MEMORY_HEALTH_PATH`, `MemoryQueryRequest`(extra=forbid, strip 후 1~2000자 검증 내장), `MemoryQueryResponse(answer, model_version)`, `MemoryHealthResponse(status: Literal["ok"], model_version)` | 확정(02) |
| 12 | 학습 프롬프트 = `tokenizer.apply_chat_template([{"role":"user","content":q}], tokenize=False, add_generation_prompt=True)` (system 미지정 → Qwen 기본 system). 어댑터 = `models/memory/<run_id>/adapter/`(PEFT `adapter_config.json`) | 12 spec |
| C1b | `get_settings().memory_max_new_tokens`(env `FOOTMEMO_MEMORY_MAX_NEW_TOKENS`, 기본 128) — 02 spec 3.1에 추가됨 | 확정(02) |

## 3. 파일별 시그니처

### 3.1 `memory/model.py`
```python
class AdapterLoadError(RuntimeError): ...

@dataclass(frozen=True)
class GenerationConfig:
    max_new_tokens: int = 128
    # greedy 고정(do_sample=False, temperature 미사용) — 재현성(NFR-03)

def model_version_for(base_model: str, adapter_path: Path | None) -> str
    # 02 권장 형식: None → base_model(예: "unsloth/Qwen2.5-1.5B-Instruct-unsloth-bnb-4bit"); 아니면 f"{base_model}+{run_id}" (run_id = adapter_path.parent.name)
def validate_adapter_path(adapter_path: Path) -> None
    # 디렉터리 존재 + adapter_config.json 존재 — 아니면 AdapterLoadError (GPU 로드 전 검사)

class MemoryModel:
    def __init__(self, model, tokenizer, model_version: str, gen: GenerationConfig): ...
    @classmethod
    def load(cls, base_model: str, adapter_path: Path | None, gen: GenerationConfig) -> "MemoryModel"
        # validate_adapter_path → Unsloth FastLanguageModel.from_pretrained(base, load_in_4bit=True, max_seq_length=1024)
        # → adapter 있으면 PeftModel.from_pretrained(model, adapter_path) → FastLanguageModel.for_inference(model)
        # torch/unsloth import는 이 메서드 안에서만(모듈 import 시 torch 미로딩)
    def build_prompt(self, question: str) -> str          # 2절 12 계약과 동일
    def generate(self, question: str) -> str
        # torch.inference_mode, greedy, 새 토큰만 decode(skip_special_tokens=True), strip
    def generate_batch(self, questions: list[str]) -> list[str]   # 평가용 순차 루프(배치 패딩 최적화 없음 — 단순성)
    @property
    def version(self) -> str
```

### 3.2 `memory/server.py`
```python
def create_app(*, loader: Callable[[], MemoryModel] | None = None,
               lock: Callable[[], ContextManager] | None = None) -> FastAPI
    # lifespan: (1) GPU 락 획득(실패 → 메시지 로그 후 예외 → uvicorn 기동 실패, 종료 코드 ≠0)
    #           (2) loader() 로 MemoryModel 1회 로드(AdapterLoadError·OOM → 락 release 후 기동 실패)
    #           (3) app.state.model 저장, 종료 시 락 release
    # lock 기본값 = acquire_gpu_lock("memory-server")를 감싼 컨텍스트, loader 기본값 = MemoryModel.load(load_config("training")["model_name"], settings.memory_adapter_path, GenerationConfig(settings.memory_max_new_tokens))
    # 테스트는 가짜 loader·nullcontext lock 주입
def is_cuda_oom(exc: BaseException) -> bool
    # type(exc).__name__ == "OutOfMemoryError" — torch import 없이 판별(테스트에서 가짜 예외 사용)
app = create_app()   # uvicorn footmemo.memory.server:app — 모듈 import 자체는 가볍게(로드는 lifespan에서)

POST /api/v1/memory/query   body MemoryQueryRequest → 200 MemoryQueryResponse
GET  /api/v1/memory/health  → 200 MemoryHealthResponse(status="ok", model_version)
```
엔드포인트 규칙:
- `question` 검증은 02 `MemoryQueryRequest`가 수행(위반 422).
- 생성은 **동기 def 핸들러 + 모듈 수준 `threading.Lock`** 으로 직렬화(단일 GPU 모델 동시 생성 방지).
- `is_cuda_oom(exc)` 참(`torch.OutOfMemoryError`) → `torch.cuda.empty_cache()` 후 **500** `{"detail":"cuda_oom"}` (호출 측 14가 `memory_unavailable`로 변환 — arch 9장). 그 외 예외 → 500 `{"detail":"generation_error"}`.
- 응답 `model_version` = `MemoryModel.version`.
- 인증 없음(127.0.0.1 바인드로 격리, 메인 API만 호출 — arch 7.3). CORS 미설정.

### 3.3 `scripts/run_memory.sh`
```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
HOST="$(.venv/bin/python -m footmemo.common.config memory_host)"
PORT="$(.venv/bin/python -m footmemo.common.config memory_port)"
exec .venv/bin/uvicorn footmemo.memory.server:app --host "$HOST" --port "$PORT" --workers 1
```
- 호스트·포트·`MEMORY_ADAPTER_PATH`는 02 설정(env > `.env` > 기본)으로 결정. 스크립트는 `.env`를 직접 source하지 않음.
- `--workers 1` 고정(모델·락 1개).

## 4. 엣지케이스
- `MEMORY_ADAPTER_PATH` 미설정/빈 문자열 → 베이스 모델, version = 베이스 모델 ID.
- 경로가 있는데 디렉터리 없음·`adapter_config.json` 없음 → **기동 실패**(조용히 베이스로 대체하지 않음 — 잘못된 모델로 서비스하는 것보다 실패가 안전). 메시지에 경로 출력.
- 학습(12)·평가(21)가 락 보유 중 → 기동 즉시 실패, 메시지 `GPU 사용 중: <owner> PID <pid>`.
- 빈 생성(모델이 즉시 EOS) → `answer: ""` 그대로 200(판단은 Executive).
- 요청 동시 2개 → 직렬 처리(두 번째는 대기). 호출 측 timeout이 우선.

## 5. 실패 모드와 복구 (arch 9장)
| 실패 | 감지 | 보이는 동작 | 복구 |
|---|---|---|---|
| 미기동·다운 | 연결 실패 | 메인 API `uncertain(memory_unavailable)` | `scripts/run_memory.sh` |
| 추론 중 OOM | 500 `cuda_oom` | 동일 | `FOOTMEMO_MEMORY_MAX_NEW_TOKENS` 축소 후 서버 재기동 |
| 어댑터 로드 실패 | 기동 시 예외 → 프로세스 종료 | 동일 | `MEMORY_ADAPTER_PATH`를 이전 run 어댑터로 되돌림(이전 run 보존됨) |
| GPU 락 충돌 | flock 실패 | 기동 실패 | 학습/평가 종료 후 재기동 |
서버 재시작은 사용자 실행(CLAUDE.md §5 — 서비스 재시작은 승인 대상).

## 6. 완료 기준 (DoD)
1. `pytest tests/test_memory_server.py` (기본, CPU) 통과 — 02 계약 준수, 어댑터 경로 오류 시 기동 실패.
2. `pytest -m gpu tests/test_memory_server.py` 통과(실제 베이스 Qwen 생성).
3. `scripts/run_memory.sh`(어댑터 없음) 기동 → `curl -s 127.0.0.1:8011/api/v1/memory/health` = `{"status":"ok","model_version":"unsloth/Qwen2.5-1.5B-Instruct-unsloth-bnb-4bit"}`, query curl 응답.
4. 서버 기동 중 `footmemo train ...` 즉시 종료(코드 3).
5. `import footmemo.memory.server`가 torch를 import하지 않음(lifespan 전).
