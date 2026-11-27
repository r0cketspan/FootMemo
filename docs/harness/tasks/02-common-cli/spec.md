# 02-common-cli — 공통 모듈·CLI 골격·Memory API 계약 (spec)

- 트랙 0 / 의존: 01 / 브랜치: `task/02-common-cli`
- 관련 ID: NFR-02, NFR-03, NFR-09, FR-19, A2, A10, arch 2장 의존 규칙 1~3, P-1(python-dotenv), P-4(argparse)
- **이 문서의 3장 시그니처는 다른 모든 작업이 참조하는 공통 계약이다.** 시그니처·이름·기본값을 바꾸려면 이 spec을 먼저 갱신한다.
- 커밋 규칙(CLAUDE.md §6): 제목 `[Type] : <이모지> <한국어 요약>`(Type ∈ Feat·Fix·Refactor·Chore·Test·Docs), 본문 끝 `Signed-off-by: 최재영 <choi.debugs.y@gmail.com>`, Claude Co-Authored-By 줄 없음.

## 1. 목표
1. 설정(env + `.env` + `configs/*.yaml`), 경로, 원자적 쓰기/JSONL, seed, GPU 락, 실행 메타를 `footmemo.common`에 둔다.
2. Memory API 계약(요청/응답/health 스키마, 경로 상수)을 `footmemo.memory.schemas`에 고정한다(G·W 트랙 공통).
3. `footmemo <subcommand>` argparse 진입점과 서브커맨드 등록 방식을 고정한다.
4. arch 2장 의존 규칙 1~3을 AST 검사 테스트로 강제한다.

## 2. 파일 목록
| 파일 | 비고 |
|---|---|
| `src/footmemo/common/__init__.py` | **추가(목록 외)**: 패키지 초기화, 빈 파일 + docstring. 패키지 인식에 필요 |
| `src/footmemo/common/config.py` | Settings, load_config, load_prompt, `python -m` 값 조회 |
| `src/footmemo/common/paths.py` | ProjectPaths |
| `src/footmemo/common/io.py` | 원자적 쓰기, JSONL, sha256 |
| `src/footmemo/common/seed.py` | set_seed |
| `src/footmemo/common/gpu_lock.py` | flock 배타 락 |
| `src/footmemo/common/runmeta.py` | 실행 메타 |
| `src/footmemo/memory/__init__.py` | docstring만. torch 등 import 금지 |
| `src/footmemo/memory/schemas.py` | Memory API 계약 |
| `src/footmemo/cli.py` | argparse 진입점 |
| `tests/conftest.py` | **추가(목록 외)**: 테스트가 실제 `.env`·실제 `data/`를 절대 건드리지 않게 하는 autouse 격리 fixture |
| `tests/test_common.py`, `tests/test_import_rules.py` | 테스트 |

외부 의존: 표준 라이브러리 + `pyyaml`, `python-dotenv`, `pydantic`(fastapi 의존으로 설치됨, v2 API 사용). torch·transformers·openai·sqlalchemy를 import하지 않는다.

## 3. 공통 인터페이스 (확정)

### 3.1 `footmemo.common.config`
```python
class ConfigError(Exception):
    exit_code = 1                       # cli.main 이 메시지만 출력하고 이 코드로 종료

@dataclass(frozen=True)
class Settings:
    openai_api_key: str | None          # repr/str 에서 '***' 로 마스킹 (None 이면 None)
    api_host: str
    api_port: int
    memory_host: str
    memory_port: int
    memory_url: str                     # 메인 API → Memory 호출 기준 URL (끝 '/' 제거)
    web_port: int
    tensorboard_port: int
    app_db_url: str                     # SQLAlchemy URL
    cors_origins: tuple[str, ...]       # 빈 튜플 = CORS 비활성
    memory_adapter_path: Path | None    # 없으면 베이스 모델만 로드(13)
    memory_max_new_tokens: int          # 13 Memory 생성 상한(OOM 시 축소 — arch 9장)

    def require_openai_api_key(self) -> str: ...   # None/빈 문자열이면 ConfigError("OPENAI_API_KEY 미설정: .env 에 직접 기입하세요")

def load_settings(*, environ: Mapping[str, str] | None = None,
                  env_file: Path | None | Literal["default"] = "default") -> Settings: ...
def get_settings() -> Settings: ...     # functools.lru_cache(maxsize=1) 로 load_settings() 결과 캐시. 테스트는 get_settings.cache_clear()

def load_yaml(path: Path) -> dict: ...  # 파일 없음/파싱 실패/최상위가 mapping 아님 → ConfigError(경로 포함)
def load_config(name: str) -> dict: ... # get_paths().configs / f"{name}.yaml" 를 load_yaml
def load_prompt(kind: str, version: str) -> str: ...  # get_paths().prompts / kind / f"{version}.md" 텍스트(UTF-8). 없으면 ConfigError
```
환경변수 표(키 이름은 01 `.env.example`과 동일):

| 키 | 필드 | 기본값 | 검증 |
|---|---|---|---|
| `OPENAI_API_KEY` | openai_api_key | None | 빈 문자열 → None |
| `FOOTMEMO_API_HOST` | api_host | `127.0.0.1` | |
| `FOOTMEMO_API_PORT` | api_port | `8000` | 정수 1~65535, 아니면 ConfigError |
| `FOOTMEMO_MEMORY_HOST` | memory_host | `127.0.0.1` | |
| `FOOTMEMO_MEMORY_PORT` | memory_port | `8011` | 포트 검증 |
| `FOOTMEMO_MEMORY_URL` | memory_url | `http://{memory_host}:{memory_port}` | `http://` 또는 `https://` 시작, 끝 `/` 제거 |
| `FOOTMEMO_WEB_PORT` | web_port | `3000` | 포트 검증 |
| `FOOTMEMO_TENSORBOARD_PORT` | tensorboard_port | `6006` | 포트 검증 |
| `FOOTMEMO_APP_DB_URL` | app_db_url | `sqlite:///{get_paths().app_db}` (절대경로) | 비어 있지 않음 |
| `FOOTMEMO_CORS_ORIGINS` | cors_origins | `()` | 쉼표 분리, 공백 제거, 빈 항목 제거 |
| `MEMORY_ADAPTER_PATH` | memory_adapter_path | None | 상대경로면 프로젝트 루트 기준 절대화. 존재 여부는 검사하지 않음(13 책임) |
| `FOOTMEMO_MEMORY_MAX_NEW_TOKENS` | memory_max_new_tokens | `128` | 양의 정수, 아니면 ConfigError (13 요청으로 추가) |

`load_settings` 규칙:
- 값 우선순위: `environ`(기본 `os.environ`) > `.env` 파일 값 > 기본값. **`os.environ`을 변경하지 않는다**(`dotenv.dotenv_values` 사용, `load_dotenv` 금지).
- `env_file="default"` → `get_paths().root / ".env"`; 파일이 없으면 조용히 건너뜀. `env_file=None` → `.env`를 읽지 않음.
- 알 수 없는 키는 무시.

`python -m footmemo.common.config <field>` (셸 기동 스크립트용):
- `<field>` ∈ {`api_host`,`api_port`,`memory_host`,`memory_port`,`memory_url`,`web_port`,`tensorboard_port`,`app_db_url`,`memory_adapter_path`} 이면 값 한 줄 출력(None은 빈 줄), exit 0.
- `openai_api_key` 또는 그 외 → stderr `"조회 불가 필드: <field>"`, exit 2. **비밀값은 절대 출력하지 않는다.**
- 예: `PORT=$(.venv/bin/python -m footmemo.common.config api_port)` (13·15·19 기동 스크립트, 03 백업 스크립트가 사용)

### 3.2 `footmemo.common.paths`
```python
@dataclass(frozen=True)
class ProjectPaths:
    root: Path
    # 아래는 전부 @property (root 기준, 디렉터리 생성하지 않음)
    configs        # root/configs
    prompts        # root/configs/prompts
    data           # root/data
    raw            # root/data/raw
    raw_repo       # root/data/raw/worldcup          (05: Fjelstul 체크아웃)
    source_json    # root/data/raw/SOURCE.json
    processed      # root/data/processed
    canonical_db   # root/data/processed/canonical.sqlite
    entity_names   # root/data/processed/entity_names.json
    documents      # root/data/documents
    reflection_qa  # root/data/reflection_qa
    splits         # root/data/splits
    app_dir        # root/data/app
    app_db         # root/data/app/app.db
    app_backups    # root/data/app/backups
    models         # root/models
    memory_models  # root/models/memory
    experiments    # root/experiments
    reports        # root/reports
    eval_reports   # root/reports/eval
    dataset_stats  # root/reports/dataset_stats.json
    run_dir        # root/run
    gpu_lock       # root/run/gpu.lock

def project_root() -> Path: ...
    # os.environ["FOOTMEMO_ROOT"] 가 있으면 그 경로(resolve), 없으면 Path(__file__).resolve().parents[3]
    # (src/footmemo/common/paths.py → 저장소 루트; editable 설치 전제). .env 로는 설정하지 않음(프로세스 env 전용).
def get_paths() -> ProjectPaths: ... # 캐시하지 않음(테스트가 FOOTMEMO_ROOT 를 바꿀 수 있게)
```

### 3.3 `footmemo.common.io`
```python
class JsonlDecodeError(ValueError):
    path: Path; lineno: int            # 1-based

def atomic_write_bytes(path: Path, data: bytes) -> None: ...
def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None: ...
def atomic_write_json(path: Path, obj: Any, *, indent: int = 2, sort_keys: bool = False) -> None: ...
    # json.dumps(obj, ensure_ascii=False, indent=indent, sort_keys=sort_keys) + "\n"
def atomic_write_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> int: ...   # 기록 행 수 반환
@contextmanager
def atomic_path(path: Path) -> Iterator[Path]: ...
    # 같은 디렉터리의 임시 경로(파일 미생성 상태)를 yield. 블록 정상 종료 시 os.replace(tmp, path),
    # 예외 시 tmp 삭제(존재하면) 후 예외 재발생. 외부 도구(sqlite3 등)가 파일을 직접 만들 때 사용(06).
def append_jsonl(path: Path, rows: Iterable[Mapping[str, Any]]) -> int: ...
def iter_jsonl(path: Path, *, missing_ok: bool = False) -> Iterator[dict]: ...
def read_jsonl(path: Path, *, missing_ok: bool = False) -> list[dict]: ...
def file_sha256(path: Path) -> str: ...  # 1 MiB 청크, 소문자 hex
```
원자적 쓰기 규칙(공통):
1. `path.parent.mkdir(parents=True, exist_ok=True)`.
2. 같은 디렉터리에 `tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp")` 로 생성 → 쓰기 → `flush` → `os.fsync` → close → `os.replace(tmp, path)`.
3. 어느 단계든 예외 시 tmp 삭제 후 재발생. **기존 `path` 내용은 변하지 않는다.** 디렉터리에 `.tmp` 잔여 파일이 남지 않는다.
4. 직렬화(json.dumps, rows 순회) 중 예외도 동일(직렬화는 tmp 쓰기 도중 일어나므로 규칙 3 적용).

`append_jsonl` 규칙:
- 각 행 `json.dumps(row, ensure_ascii=False)` + `"\n"`. 모든 행 쓴 뒤 `flush`+`fsync`. 반환 = 추가 행 수.
- **추가 전 꼬리 복구**: 파일이 비어 있지 않고 마지막 바이트가 `\n`이 아니면 마지막 `\n` 이후 조각을 검사:
  - 조각이 유효한 JSON 객체면 `\n`만 덧붙여 보존.
  - 아니면(중단된 쓰기의 잔해) 그 조각을 truncate하고 `logging.warning("깨진 꼬리 N바이트 제거: <path>")`.
- 단일 작성자 전제(동시 append 잠금 없음).

`iter_jsonl` 규칙:
- 빈 줄(공백만)은 건너뜀.
- 마지막 비어 있지 않은 줄이 JSON 파싱 실패 → 무시 + `logging.warning`. (metrics.jsonl 등 쓰는 중인 파일 대응, arch 3.3)
- 그 외 줄 파싱 실패 → `JsonlDecodeError(path, lineno)`.
- 각 줄은 JSON 객체(dict)여야 하며 아니면 `JsonlDecodeError`.
- 파일 없음: `missing_ok=False` → `FileNotFoundError`, True → 빈 반복.

### 3.4 `footmemo.common.seed`
```python
DEFAULT_SEED = 42
def set_seed(seed: int = DEFAULT_SEED) -> None: ...
    # random.seed(seed); numpy 가 import 가능하면 numpy.random.seed(seed);
    # 'torch' in sys.modules 일 때만 torch.manual_seed(seed) + torch.cuda.manual_seed_all(seed).
    # torch 를 새로 import 하지 않는다(메인 API 프로세스 GPU 미사용, 규칙 1).
```

### 3.5 `footmemo.common.gpu_lock`
```python
class GpuLockError(RuntimeError):
    exit_code = 3
    owner: dict | None                   # 락 파일에서 읽은 소유자 정보(읽기 실패 시 None)
    # str(e) == "GPU 사용 중: {owner} (PID {pid}, 시작 {started_at}) — 해당 프로세스를 종료한 뒤 다시 실행하세요"
    # owner 정보를 못 읽으면 "GPU 사용 중: 소유자 정보 없음 (<lock path>)"

class GpuLock:
    path: Path
    owner: str
    def release(self) -> None: ...       # 멱등. flock 해제 + fd close. 락 파일은 삭제하지 않음

def acquire_gpu_lock(owner: str, *, lock_path: Path | None = None) -> GpuLock: ...
@contextmanager
def gpu_lock(owner: str, *, lock_path: Path | None = None) -> Iterator[GpuLock]: ...  # 종료 시 release
```
- `owner`: 호출자 식별 문자열. 고정값: `"memory-server"`(13), `"train"`(12), `"eval"`(21).
- `lock_path` 기본 = `get_paths().gpu_lock`. 부모 디렉터리 생성.
- 획득: `os.open(path, O_RDWR|O_CREAT, 0o644)` (**획득 전 truncate 금지**) → `fcntl.flock(fd, LOCK_EX|LOCK_NB)`.
  - 실패(`BlockingIOError`) → 파일 내용을 JSON으로 읽어 `GpuLockError` 발생, fd close.
  - 성공 → `ftruncate(0)` 후 `{"pid", "owner", "started_at"(UTC ISO8601 'Z'), "cmdline"(sys.argv 공백 결합)}` JSON 기록 + fsync. fd는 `GpuLock`이 보유(프로세스 종료 시 OS가 해제 → stale 락 없음, arch 4장).
- flock은 open file description 단위이므로 같은 프로세스에서 두 번째 `acquire_gpu_lock`도 실패한다(테스트 근거).
- 사용 패턴(12·13·21):
```python
lock = acquire_gpu_lock("train")      # 실패 시 GpuLockError → cli.main 이 메시지 출력 후 exit 3
try: ...
finally: lock.release()
```

### 3.6 `footmemo.common.runmeta`
```python
RUNMETA_PACKAGES = ("torch", "transformers", "trl", "peft", "bitsandbytes", "unsloth", "accelerate",
                    "datasets", "openai", "tiktoken", "fastapi", "sqlalchemy", "alembic", "pandas",
                    "rapidfuzz", "pyyaml", "pydantic", "numpy")

def utc_now_iso() -> str: ...    # "2026-11-28T01:02:03Z" (초 단위, 'Z')
def git_info(root: Path | None = None) -> dict: ...
    # {"commit": <rev-parse HEAD> | None, "dirty": bool | None}. git 없음/저장소 아님 → 둘 다 None. 예외 전파 안 함
def collect_run_meta(*, command: str,
                     config: Mapping[str, Any] | None = None,
                     config_files: Sequence[Path] = (),
                     prompt_files: Sequence[Path] = (),
                     data_files: Sequence[Path] = (),
                     seed: int = DEFAULT_SEED,
                     extra: Mapping[str, Any] | None = None) -> dict: ...
def write_run_meta(out_dir: Path, meta: Mapping[str, Any], filename: str = "run_meta.json") -> Path: ...  # atomic_write_json
```
반환 dict 스키마(키 고정, `schema_version` 1):
```json
{
  "schema_version": 1,
  "command": "build-canonical",
  "created_at": "2026-11-28T01:02:03Z",
  "seed": 42,
  "git": {"commit": "abc…", "dirty": false},
  "python": "3.12.16",
  "platform": "Linux-6.18…-x86_64",
  "packages": {"torch": "2.14.1", "unsloth": null, "...": "..."},
  "config": {"...": "..."},
  "config_files":  [{"path": "configs/qa_generation.yaml", "sha256": "…"}],
  "prompt_files":  [{"path": "configs/prompts/generator/v1.md", "sha256": "…"}],
  "data_files":    [{"path": "data/processed/canonical.sqlite", "sha256": "…"}],
  "extra": {}
}
```
- 패키지 버전은 `importlib.metadata.version` 으로만 조회(**import 하지 않음**), 미설치면 null.
- 파일 경로는 프로젝트 루트 기준 상대경로(루트 밖이면 절대경로). 파일이 없으면 `sha256: null`.
- 비밀값(Settings)은 넣지 않는다. `config`에 `openai_api_key` 류 키가 들어오지 않게 호출자가 YAML 설정만 전달.
- 기록 위치 규약: 산출물 옆. 디렉터리 산출물은 `<dir>/run_meta.json`, 단일 파일 산출물은 `<file>.run_meta.json`(예: `data/splits/test_smoke.jsonl.run_meta.json`). 각 작업 spec이 위치를 명시.

### 3.7 `footmemo.memory.schemas` — Memory API 계약 (FR-19, arch 7.3)
```python
MEMORY_API_PREFIX = "/api/v1/memory"
MEMORY_QUERY_PATH = "/api/v1/memory/query"
MEMORY_HEALTH_PATH = "/api/v1/memory/health"
MAX_QUESTION_CHARS = 2000

class MemoryQueryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str          # 앞뒤 공백 strip 후 1~MAX_QUESTION_CHARS 자. 빈 문자열/공백만 → 검증 오류

class MemoryQueryResponse(BaseModel):
    answer: str            # 빈 문자열 허용(모델 출력 그대로, strip 만)
    model_version: str     # min_length=1

class MemoryHealthResponse(BaseModel):
    status: Literal["ok"]  # 모델 로드 완료 후에만 서버가 요청을 받으므로 응답 시 항상 "ok"
    model_version: str     # min_length=1
```
HTTP 계약(13 서버 구현, 14 `HttpMemoryClient` 소비):

| 경우 | 상태코드 | 본문 |
|---|---|---|
| 정상 | 200 | `MemoryQueryResponse` |
| 요청 스키마 위반 | 422 | FastAPI 기본 |
| 생성 실패(CUDA OOM 포함) | 500 | `{"detail": "<사유>"}` |
| health 정상 | 200 | `MemoryHealthResponse` |

- 클라이언트 규약: 연결 실패·timeout·200 이외 상태·응답 스키마 위반은 모두 `memory_unavailable`로 취급(arch 9장). 재시도 여부는 14가 결정.
- `model_version` 값 형식은 13이 정한다(권장: 어댑터 없음 = 베이스 모델 ID, 어댑터 있음 = `<베이스 모델 ID>+<run_id>`). 소비 측은 불투명 문자열로만 다룬다(`chat_logs.memory_model_version`에 그대로 저장).
- `memory/__init__.py`·`schemas.py`는 torch/transformers를 import하지 않는다(메인 API가 이 계약을 import함 — 규칙 1 전이 검사 대상).

### 3.8 `footmemo.cli` — 서브커맨드 등록 방식 (P-4 argparse)
```python
EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_GPU_BUSY, EXIT_COST_CAP = 0, 1, 2, 3, 4

COMMAND_MODULES: tuple[str, ...] = ()
# 각 작업이 자기 모듈 경로를 한 줄 추가한다(예: "footmemo.ingestion.fetch"). 등록 순서 = 튜플 순서.

def build_parser() -> argparse.ArgumentParser: ...
def main(argv: Sequence[str] | None = None) -> int: ...
```
서브커맨드 모듈 계약(각 작업이 구현):
```python
# 모듈 최상위에서 torch/transformers/unsloth/openai 등 무거운 패키지를 import 하지 않는다.
# 무거운 import 는 run() 안에서 지연 import.
def register(subparsers: "argparse._SubParsersAction") -> None:
    p = subparsers.add_parser("fetch-data", help="…")
    p.add_argument(...)
    p.set_defaults(func=run)

def run(args: argparse.Namespace) -> int: ...     # 종료코드 반환
```
- 중첩 명령(`cost report`, `admin create`, `admin set-password`, `verify --pending`)은 해당 모듈이 `add_parser("cost")` 후 자체 `add_subparsers(dest="cost_command", required=True)`로 구성.
- 명령 이름 소유(중복 금지): `fetch-data`(05) `build-canonical`(06) `build-docs`(07) `define-tests`(08) `gen-qa`(10) `split`(11) `train`(12) `eval`(21) `verify`(16) `admin`(17) `cost`(04). SQL QA(09)는 별도 명령 없이 10 `gen-qa`가 호출하는지 여부는 09·10 spec이 정한다.

`build_parser()`:
- `prog="footmemo"`, 전역 옵션 `--log-level {DEBUG,INFO,WARNING,ERROR}`(기본 INFO).
- `subparsers = parser.add_subparsers(dest="command", metavar="<command>", required=True)`.
- `COMMAND_MODULES` 순서대로 `importlib.import_module(m).register(subparsers)`. 모듈 import 실패는 그대로 예외(숨기지 않음).

`main(argv)`:
1. `args = build_parser().parse_args(argv)` (인자 오류·명령 누락 → argparse가 exit 2. `--help` → exit 0).
2. `logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")`.
3. `rc = args.func(args)`; `int(rc or 0)` 반환.
4. 예외 처리: 예외 객체에 정수 `exit_code` 속성이 있으면 stderr에 `오류: {exc}` 한 줄 출력 후 그 코드 반환(ConfigError=1, GpuLockError=3, CostCapExceeded=4(04) 등). `KeyboardInterrupt` → stderr `중단됨`, 130. 그 외 예외는 그대로 전파(트레이스백 유지).
- `main`은 설정을 로드하지 않는다. 각 명령의 `run()`이 필요할 때 `get_settings()`/`load_config()` 호출(`--help`가 `.env`를 읽지 않게).
- `if __name__ == "__main__": sys.exit(main())`.

### 3.9 `tests/conftest.py`
```python
@pytest.fixture(autouse=True)
def isolated_root(tmp_path, monkeypatch) -> Path:
    # FOOTMEMO_ROOT=tmp_path/"root" (디렉터리 생성), FOOTMEMO_* 및 OPENAI_API_KEY, MEMORY_ADAPTER_PATH 를 monkeypatch.delenv,
    # get_settings.cache_clear() 를 전·후 호출. 반환값 = 격리 루트.
@pytest.fixture
def repo_root() -> Path:  # 실제 저장소 루트(Path(__file__).parents[1]) — configs/·src/ 읽기 전용 참조용
```
- 목적: 에이전트가 pytest를 실행해도 실제 `.env`를 로드하지 않고, 실제 `data/`·`run/`에 쓰지 않는다(NFR-04, CLAUDE.md §5).
- 실제 `configs/*.yaml`을 읽어야 하는 테스트는 `repo_root`로 경로를 만들어 `load_yaml`을 직접 호출하거나, 격리 루트에 복사한다.

## 4. 의존 규칙 검사 (`tests/test_import_rules.py`)
테스트 파일 안에 아래 헬퍼를 둔다(제품 코드 아님).
```python
GPU_STACK = {"torch", "transformers", "peft", "trl", "unsloth", "unsloth_zoo", "bitsandbytes",
             "accelerate", "xformers", "triton", "torchao"}
RULES = [
  # (규칙명, 검사 대상 패키지 접두사, 금지 대상, 전이 여부)
  ("R1-no-gpu",       ("footmemo.api", "footmemo.executive", "footmemo.verification", "footmemo.retrieval"), GPU_STACK, True),
  ("R2-no-canonical", ("footmemo.executive", "footmemo.memory", "footmemo.entities"), {"footmemo.canonical"}, True),
  ("R3-openai-only-llm", ("footmemo",), {"openai"}, False),   # 단 footmemo.llm.* 은 예외
]
def module_imports(py_file: Path, module_name: str, is_package: bool) -> set[str]: ...
def build_graph(src_root: Path) -> dict[str, set[str]]: ...
def find_violations(src_root: Path) -> list[str]: ...   # "R1-no-gpu: footmemo.api.main -> footmemo.memory.model -> torch"
```
- `module_imports`: `ast.walk` 전체(함수 내부 지연 import 포함). `import a.b` → `a.b`; `from a.b import c` → `a.b`와 `a.b.c`(서브모듈일 수 있음). 상대 import(level>0)는 모듈 위치 기준으로 절대화. **`if TYPE_CHECKING:` 블록 안 import는 제외**.
- 외부 금지 판정은 최상위 이름(`name.split(".")[0]`) 기준.
- 전이(True): 대상 모듈에서 footmemo 내부 import를 따라가며 닿는 모든 모듈(+ 각 모듈의 상위 패키지 `__init__`)을 수집해 금지 대상 import 여부 검사. 경로 문자열을 위반 메시지에 포함.
- R2 대상에 `footmemo.entities` 포함 근거: arch 2장 규칙 2 본문 "entities는 Canonical이 아니라 … 이름 목록 파일만 읽는다".
- R1에 transformers 외 GPU 스택 포함 근거: 모두 torch를 전이 import하므로 규칙 1 의도(메인 API가 GPU를 잡지 않음)와 동일.

## 5. 엣지케이스
| 상황 | 기대 동작 |
|---|---|
| `.env` 없음 | 기본값으로 로드, 오류 없음 |
| env와 `.env`에 같은 키 | env 우선 |
| `FOOTMEMO_API_PORT=abc` / `0` / `70000` | ConfigError(키 이름 포함) |
| `FOOTMEMO_MEMORY_URL=http://x:1/` | `http://x:1` |
| `FOOTMEMO_CORS_ORIGINS=" a , ,b"` | `("a","b")` |
| YAML 최상위가 list | ConfigError |
| `atomic_write_*` 도중 예외 | 원본 불변, tmp 잔여 없음 |
| JSONL 마지막 줄 깨짐 | 무시+경고. 중간 줄 깨짐 → JsonlDecodeError(lineno) |
| JSONL 꼬리 깨진 파일에 append | 깨진 조각 제거 후 정상 append |
| GPU 락 보유 중 두 번째 획득(같은/다른 프로세스) | GpuLockError, 메시지에 소유 PID |
| 락 보유 프로세스 kill -9 | 다음 획득 성공 |
| `footmemo` 인자 없음 | usage 출력, exit 2 |
| 서브커맨드가 `exit_code` 속성 예외 발생 | 트레이스백 없이 `오류: …`, 해당 코드 |

## 6. 실패 모드와 복구 (CLAUDE.md §5)
- 공통 모듈은 신규 파일이며 기존 동작을 바꾸지 않는다. kill-switch 없음(arch 9장 원칙).
- 원자적 쓰기 실패 → 이전 산출물 그대로(복구 불필요). JSONL 꼬리 truncate는 "유효 JSON이 아닌 조각"에만 적용되므로 유효 레코드를 잃지 않는다.
- 락 파일 손상(내용이 JSON 아님) → 획득 성공 시 덮어씀, 실패 시 "소유자 정보 없음" 메시지. 수동 복구 불필요(flock은 파일 내용과 무관).
- 서브커맨드 모듈 import 오류 → `footmemo` 전체가 실패하므로 각 작업 DoD에 `footmemo --help` 포함(회귀 감지). 롤백 = 해당 작업 브랜치의 `COMMAND_MODULES` 한 줄 되돌림.

## 7. 완료 기준 (DoD)
- [ ] `.venv/bin/pytest` 통과(기본 마커, GPU·네트워크 미사용).
- [ ] `footmemo --help` 종료코드 0, `footmemo` 단독 실행 종료코드 2.
- [ ] `FOOTMEMO_ROOT=$(mktemp -d) .venv/bin/python -m footmemo.common.config api_port` → `8000`, 같은 방식으로 `openai_api_key` → exit 2·값 미출력. (에이전트는 `FOOTMEMO_ROOT`를 임시 디렉터리로 지정해 실제 `.env`를 로드하지 않는다.)
- [ ] `python -c "import footmemo.memory.schemas, footmemo.common.config, footmemo.cli, sys; assert not {'torch','transformers','openai','sqlalchemy'} & set(sys.modules)"` 성공.
- [ ] `find_violations(src)` == [] (현재 소스 기준).
