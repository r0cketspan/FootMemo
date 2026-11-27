# 02-common-cli — 테스트 설계

프레임워크: pytest 9.2.0. 전 테스트 결정적, GPU·네트워크·OpenAI 미사용. `tests/conftest.py`의 autouse `isolated_root`가 `FOOTMEMO_ROOT`를 tmp로 바꾸고 관련 env를 제거한다.

## ① 단위테스트

### tests/test_common.py — config
| # | 케이스 | 입력 | 기대 |
|---|---|---|---|
| C1 | 기본값 | `load_settings(environ={}, env_file=None)` | api_host `127.0.0.1`, api_port 8000, memory_port 8001, memory_url `http://127.0.0.1:8001`, web_port 3000, tensorboard_port 6006, app_db_url `sqlite:///<격리루트>/data/app/app.db`, cors_origins `()`, openai_api_key None, memory_adapter_path None, memory_max_new_tokens 128 |
| C2 | .env 로드 | 격리 루트에 `.env` = `FOOTMEMO_API_PORT=9000\nOPENAI_API_KEY=sk-test` ; `load_settings(environ={})` | api_port 9000, openai_api_key `sk-test` |
| C3 | env 우선 | C2 + `environ={"FOOTMEMO_API_PORT":"9100"}` | 9100 |
| C4 | os.environ 비변경 | C2 실행 후 | `"OPENAI_API_KEY" not in os.environ` |
| C5 | 포트 오류 | `{"FOOTMEMO_API_PORT":"abc"}`, `"0"`, `"70000"` | 각각 ConfigError, 메시지에 `FOOTMEMO_API_PORT` |
| C6 | memory_url 정규화 | `{"FOOTMEMO_MEMORY_URL":"http://x:1/"}` | `http://x:1` |
| C7 | memory_url 형식 오류 | `"x:1"` | ConfigError |
| C8 | memory_url 파생 | `{"FOOTMEMO_MEMORY_HOST":"h","FOOTMEMO_MEMORY_PORT":"9"}` | `http://h:9` |
| C9 | CORS 파싱 | `" a , ,b"` | `("a","b")` |
| C10 | 어댑터 상대경로 | `{"MEMORY_ADAPTER_PATH":"models/memory/r1/adapter"}` | `<격리루트>/models/memory/r1/adapter` (Path) |
| C11 | 키 마스킹 | `repr(settings)`·`str(settings)` (키 `sk-secret`) | `sk-secret` 미포함, `***` 포함 |
| C12 | require 키 없음 | key None | ConfigError, 메시지에 `OPENAI_API_KEY` |
| C13 | get_settings 캐시 | 두 번 호출 | 같은 객체(`is`); `cache_clear()` 후 env 변경 반영 |
| C14 | load_yaml 정상 | `a: 1\nb: [x]` | `{"a":1,"b":["x"]}` |
| C15 | load_yaml 오류 | 없는 파일 / `- 1\n- 2` / `a: [` | 각각 ConfigError(경로 포함) |
| C16 | load_config | 격리 루트 `configs/x.yaml` | dict 반환 |
| C17 | load_prompt | `configs/prompts/executive/v1.md` 작성 | 텍스트 일치. 없는 버전 → ConfigError |
| C18 | `python -m` 조회 | subprocess `[sys.executable,"-m","footmemo.common.config","api_port"]`(env에 FOOTMEMO_ROOT=격리루트) | stdout `8000\n`, rc 0 |
| C19 | 비밀 조회 차단 | 같은 방식 `openai_api_key` (env OPENAI_API_KEY=sk-x) | rc 2, stdout·stderr에 `sk-x` 없음 |

### test_common.py — paths
| # | 케이스 | 기대 |
|---|---|---|
| P1 | FOOTMEMO_ROOT 지정 | `get_paths().root == 격리루트`, `gpu_lock == root/"run"/"gpu.lock"`, `canonical_db == root/"data/processed/canonical.sqlite"` |
| P2 | FOOTMEMO_ROOT 미지정(monkeypatch.delenv) | `project_root() == Path(paths.__file__).resolve().parents[3]` 이고 그 아래 `pyproject.toml` 존재 |
| P3 | 디렉터리 미생성 | `get_paths()` 호출만으로 `root/"data"` 생성되지 않음 |

### test_common.py — io
| # | 케이스 | 입력 | 기대 |
|---|---|---|---|
| I1 | 원자적 쓰기 기본 | `atomic_write_text(p,"한글")` (상위 디렉터리 없음) | 디렉터리 생성, 내용 일치 |
| I2 | 중단 시 원본 보존(직렬화 예외) | p에 `"old"` 기록 → `atomic_write_jsonl(p, gen())`, gen이 1행 후 `RuntimeError` | RuntimeError 전파, p 내용 `"old"`, `list(p.parent.glob(".*.tmp"))==[]` |
| I3 | 중단 시 원본 보존(replace 실패) | `monkeypatch.setattr(os,"replace", raise OSError)` 후 `atomic_write_json(p,{...})` | OSError, 원본 불변, tmp 잔여 없음 |
| I4 | json 한글·들여쓰기 | `atomic_write_json(p,{"a":"한"})` | 파일에 `"한"` 그대로(이스케이프 없음), 끝 `\n` |
| I5 | atomic_path 성공 | `with atomic_path(p) as t: t.write_text("x")` | p == "x", t 없음 |
| I6 | atomic_path 실패 | 블록 안에서 t 작성 후 예외 | p 원래 내용(또는 미존재) 유지, t 삭제됨 |
| I7 | append+read | `append_jsonl(p,[{"a":1}])` 두 번 | `read_jsonl(p) == [{"a":1},{"a":1}]`, 반환값 1 |
| I8 | 깨진 마지막 줄 무시 | 파일 `{"a":1}\n{"a":` | `[{"a":1}]`, caplog에 warning |
| I9 | 중간 줄 깨짐 | `{"a":1}\nxx\n{"a":2}\n` | `JsonlDecodeError`, `lineno == 2` |
| I10 | 빈 줄 skip | `{"a":1}\n\n  \n{"a":2}\n` | 2행 |
| I11 | 비객체 줄 | `[1,2]\n{"a":1}\n` | JsonlDecodeError lineno 1 |
| I12 | 꼬리 복구(잔해) | 파일 `{"a":1}\n{"a":` → `append_jsonl(p,[{"b":2}])` | 파일 == `{"a":1}\n{"b":2}\n`, warning |
| I13 | 꼬리 복구(유효) | 파일 `{"a":1}`(개행 없음) → append `{"b":2}` | `[{"a":1},{"b":2}]` |
| I14 | missing_ok | 없는 파일 `read_jsonl(p, missing_ok=True)` | `[]`; 기본값은 FileNotFoundError |
| I15 | sha256 | `b"abc"` 파일 | `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad` |

### test_common.py — seed
| # | 케이스 | 기대 |
|---|---|---|
| D1 | 결정성 | `set_seed(42); a=[random.random() for _ in range(3)]; set_seed(42); b=...` → a == b |
| D2 | torch 미import | `set_seed()` 후 `"torch" not in sys.modules` (테스트 프로세스에 torch가 이미 로드돼 있지 않은 경우에만 assert; 로드돼 있으면 skip) |

### test_common.py — gpu_lock
| # | 케이스 | 입력 | 기대 |
|---|---|---|---|
| L1 | 획득·내용 | `acquire_gpu_lock("train", lock_path=tmp/"run/gpu.lock")` | 파일 JSON `pid == os.getpid()`, `owner == "train"`, `started_at` 끝 `Z` |
| L2 | 두 번째 획득 실패(같은 프로세스) | L1 보유 중 `acquire_gpu_lock("eval", lock_path=같은)` | `GpuLockError`, `str(e)`에 `GPU 사용 중`·`train`·현재 PID, `e.exit_code == 3` |
| L3 | 다른 프로세스 실패 | L1 보유 중 subprocess로 `acquire_gpu_lock` 시도하는 스니펫 실행(실패 시 exit 3 하도록) | rc 3, stderr/stdout에 부모 PID |
| L4 | release 후 재획득 | `lock.release(); acquire_gpu_lock("eval")` | 성공, 내용 owner `eval` |
| L5 | release 멱등 | release 두 번 | 예외 없음 |
| L6 | 프로세스 사망 시 해제 | subprocess가 락 획득 후 `time.sleep(60)` → 부모가 kill → wait → 부모 획득 | 성공(stale 없음) |
| L7 | context manager | `with gpu_lock("train", lock_path=p): ...` 후 다시 획득 | 성공 |
| L8 | 획득 전 truncate 안 함 | 보유 중 실패한 시도 후 | 락 파일 내용이 여전히 첫 소유자 JSON |
| L9 | 손상된 락 파일 | 내용 `garbage` 상태에서 다른 fd로 flock 보유 → 획득 시도 | GpuLockError 메시지 `소유자 정보 없음` |

### test_common.py — runmeta
| # | 케이스 | 기대 |
|---|---|---|
| R1 | 필수 키 | `collect_run_meta(command="x")` 키 집합 == spec 3.6 스키마 키 집합, `schema_version == 1`, `seed == 42` |
| R2 | 파일 해시 | config_files=[격리루트/configs/a.yaml(내용 "a: 1\n")] | `path == "configs/a.yaml"`, sha256 == `file_sha256` 결과 |
| R3 | 없는 파일 | data_files=[없는 경로] | `sha256 is None` |
| R4 | 패키지 버전 import 안 함 | 호출 후 `"torch" not in sys.modules`(사전 미로드 시) | 참, `packages`에 RUNMETA_PACKAGES 전 키 존재 |
| R5 | git 없음 | 격리 루트(저장소 아님) 기준 `git_info(격리루트)` | `{"commit": None, "dirty": None}` |
| R6 | 기록 | `write_run_meta(dir, meta)` | `dir/"run_meta.json"` 존재, JSON 로드 == meta |

### test_common.py — memory schemas
| # | 케이스 | 입력 | 기대 |
|---|---|---|---|
| M1 | 정상 | `MemoryQueryRequest(question="  2022년 우승국은? ")` | `.question == "2022년 우승국은?"` |
| M2 | 빈 질문 | `""`, `"   "` | ValidationError |
| M3 | 길이 상한 | 2000자 OK, 2001자 | 2001자 ValidationError |
| M4 | 추가 필드 | `{"question":"q","x":1}` | ValidationError |
| M5 | 응답 | `MemoryQueryResponse(answer="", model_version="m")` | 성공; `model_version=""` → ValidationError |
| M6 | health | `MemoryHealthResponse(status="ok", model_version="m")` 성공, `status="loading"` 실패 |
| M7 | 경로 상수 | `MEMORY_QUERY_PATH == "/api/v1/memory/query"`, `MEMORY_HEALTH_PATH == "/api/v1/memory/health"` |
| M8 | JSON 왕복 | `MemoryQueryResponse.model_validate_json('{"answer":"Argentina","model_version":"v"}')` | 필드 일치 |

### test_common.py — cli
| # | 케이스 | 입력 | 기대 |
|---|---|---|---|
| X1 | help | `main(["--help"])` | `SystemExit` code 0, stdout에 `footmemo` |
| X2 | 명령 누락 | `main([])` | SystemExit code 2 |
| X3 | 등록 방식 | monkeypatch `cli.COMMAND_MODULES = ("tests_fake_cmd",)` + `sys.modules`에 가짜 모듈(register가 `hello` 등록, run이 7 반환) | `main(["hello"]) == 7` |
| X4 | exit_code 예외 | 가짜 run이 `ConfigError("bad")` | 반환 1, stderr `오류: bad`, 트레이스백 없음 |
| X5 | GpuLockError 매핑 | 가짜 run이 GpuLockError 발생 | 반환 3 |
| X6 | 일반 예외 전파 | 가짜 run이 `ValueError` | `pytest.raises(ValueError)` |
| X7 | KeyboardInterrupt | 가짜 run이 KeyboardInterrupt | 130 |
| X8 | --log-level | `main(["--log-level","DEBUG","hello"])` | 정상 실행 |
| X9 | 콘솔 스크립트 | subprocess `footmemo --help`(venv bin) | rc 0 |
| X10 | 무거운 import 없음 | subprocess `python -c "import footmemo.cli, sys; print(sorted({'torch','transformers','openai','sqlalchemy'} & set(sys.modules)))"` | `[]` |

### tests/test_import_rules.py
| # | 케이스 | 입력 | 기대 |
|---|---|---|---|
| A1 | 실제 소스 무위반 | `find_violations(<repo>/src)` | `[]` |
| A2 | R1 직접 위반 | tmp에 `footmemo/api/x.py`: `import torch` | 위반 1건 `R1-no-gpu` |
| A3 | R1 전이 위반 | `footmemo/api/x.py`: `from footmemo.memory import model`, `footmemo/memory/model.py`: `import transformers` | 위반, 메시지에 `footmemo.memory.model` 경로 |
| A4 | R1 패키지 __init__ 전이 | `footmemo/api/x.py`: `from footmemo.memory.schemas import X`, `footmemo/memory/__init__.py`: `import torch` | 위반 |
| A5 | 지연 import도 탐지 | `footmemo/executive/y.py`: `def f(): import torch` | 위반 |
| A6 | TYPE_CHECKING 제외 | `if TYPE_CHECKING: import torch` | 위반 없음 |
| A7 | R2 위반 | `footmemo/executive/z.py`: `from ..canonical import queries` (상대 import) | `R2-no-canonical` |
| A8 | R2 entities | `footmemo/entities/snap.py`: `import footmemo.canonical.db` | 위반 |
| A9 | R3 위반 | `footmemo/synthesis/g.py`: `from openai import OpenAI` | `R3-openai-only-llm` |
| A10 | R3 예외 | `footmemo/llm/client.py`: `import openai` | 위반 없음 |
| A11 | 허용 경로 | `footmemo/api/x.py`: `import fastapi, sqlalchemy` | 위반 없음 |

## ② HITL (사용자 직접 실행)

### H1. 테스트
```bash
cd ~/workspaces/FootMemo && .venv/bin/pytest -q
```
- 기대: 전부 pass, `deselected`에 gpu/network 표시(해당 테스트가 있을 경우). 실패 0.

### H2. CLI 골격
```bash
.venv/bin/footmemo --help ; echo "rc=$?"
.venv/bin/footmemo ; echo "rc=$?"
```
- 기대: 첫 번째 usage + `rc=0`, 두 번째 오류 메시지 + `rc=2`.

### H3. 설정 조회(실제 `.env` 사용 — 사용자 본인 셸)
```bash
.venv/bin/python -m footmemo.common.config api_port
.venv/bin/python -m footmemo.common.config memory_url
.venv/bin/python -m footmemo.common.config openai_api_key ; echo "rc=$?"
```
- 기대: `8000`(또는 `.env`에 지정한 값), `http://127.0.0.1:8001`, 마지막은 키 값 없이 `조회 불가 필드` + `rc=2`.

### H4. GPU 락 체감 확인(두 터미널)
- 터미널 1: `.venv/bin/python -c "from footmemo.common.gpu_lock import acquire_gpu_lock as a; l=a('manual-test'); input('보유 중, Enter로 해제')"`
- 터미널 2: `.venv/bin/python -c "from footmemo.common.gpu_lock import acquire_gpu_lock as a; a('second')"`
- 기대: 터미널 2에서 `GPU 사용 중: manual-test (PID <터미널1 PID>, …)` 예외. 터미널 1 Enter 후 터미널 2 재실행 시 성공. `run/gpu.lock`은 Git에 표시되지 않음(`git status`).
