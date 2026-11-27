"""02-common-cli 단위테스트: config, paths, io, seed, gpu_lock, runmeta, memory schemas, cli."""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import types
from pathlib import Path

import pytest
from pydantic import ValidationError

from footmemo import cli
from footmemo.common import paths as paths_mod
from footmemo.common.config import (ConfigError, get_settings, load_config, load_prompt,
                                    load_settings, load_yaml)
from footmemo.common.gpu_lock import GpuLockError, acquire_gpu_lock, gpu_lock
from footmemo.common.io import (JsonlDecodeError, append_jsonl, atomic_path, atomic_write_json,
                                atomic_write_jsonl, atomic_write_text, file_sha256, read_jsonl)
from footmemo.common.paths import get_paths, project_root
from footmemo.common.runmeta import (RUNMETA_PACKAGES, collect_run_meta, git_info,
                                     write_run_meta)
from footmemo.common.seed import set_seed
from footmemo.memory.schemas import (MEMORY_HEALTH_PATH, MEMORY_QUERY_PATH, MemoryHealthResponse,
                                     MemoryQueryRequest, MemoryQueryResponse)


def run_py(args, cwd, env=None, **kw):
    return subprocess.run([sys.executable, *args], cwd=cwd, env=env if env is not None else os.environ.copy(),
                          capture_output=True, text=True, timeout=60, **kw)


# ---------------------------------------------------------------- config

def test_c1_defaults(isolated_root):
    s = load_settings(environ={}, env_file=None)
    assert s.api_host == "127.0.0.1"
    assert s.api_port == 8000
    assert s.memory_port == 8011
    assert s.memory_url == "http://127.0.0.1:8011"
    assert s.web_port == 3000
    assert s.tensorboard_port == 6006
    assert s.app_db_url == f"sqlite:///{isolated_root}/data/app/app.db"
    assert s.cors_origins == ()
    assert s.openai_api_key is None
    assert s.memory_adapter_path is None
    assert s.memory_max_new_tokens == 128


@pytest.fixture
def dotenv_file(isolated_root):
    (isolated_root / ".env").write_text("FOOTMEMO_API_PORT=9000\nOPENAI_API_KEY=sk-test\n")


def test_c2_dotenv(dotenv_file):
    s = load_settings(environ={})
    assert s.api_port == 9000
    assert s.openai_api_key == "sk-test"


def test_c3_env_overrides_dotenv(dotenv_file):
    assert load_settings(environ={"FOOTMEMO_API_PORT": "9100"}).api_port == 9100


def test_c4_os_environ_untouched(dotenv_file):
    load_settings(environ={})
    load_settings()
    assert "OPENAI_API_KEY" not in os.environ


@pytest.mark.parametrize("value", ["abc", "0", "70000"])
def test_c5_bad_port(value):
    with pytest.raises(ConfigError, match="FOOTMEMO_API_PORT"):
        load_settings(environ={"FOOTMEMO_API_PORT": value}, env_file=None)


def test_c5b_bad_max_new_tokens():
    for value in ("0", "x"):
        with pytest.raises(ConfigError, match="FOOTMEMO_MEMORY_MAX_NEW_TOKENS"):
            load_settings(environ={"FOOTMEMO_MEMORY_MAX_NEW_TOKENS": value}, env_file=None)
    s = load_settings(environ={"FOOTMEMO_MEMORY_MAX_NEW_TOKENS": "64"}, env_file=None)
    assert s.memory_max_new_tokens == 64


def test_c6_memory_url_strip():
    assert load_settings(environ={"FOOTMEMO_MEMORY_URL": "http://x:1/"}, env_file=None).memory_url == "http://x:1"


def test_c7_memory_url_invalid():
    with pytest.raises(ConfigError):
        load_settings(environ={"FOOTMEMO_MEMORY_URL": "x:1"}, env_file=None)


def test_c8_memory_url_derived():
    s = load_settings(environ={"FOOTMEMO_MEMORY_HOST": "h", "FOOTMEMO_MEMORY_PORT": "9"}, env_file=None)
    assert s.memory_url == "http://h:9"


def test_c9_cors():
    s = load_settings(environ={"FOOTMEMO_CORS_ORIGINS": " a , ,b"}, env_file=None)
    assert s.cors_origins == ("a", "b")


def test_c10_adapter_relative(isolated_root):
    s = load_settings(environ={"MEMORY_ADAPTER_PATH": "models/memory/r1/adapter"}, env_file=None)
    assert s.memory_adapter_path == isolated_root / "models/memory/r1/adapter"
    assert isinstance(s.memory_adapter_path, Path)


def test_c11_key_masked():
    s = load_settings(environ={"OPENAI_API_KEY": "sk-secret"}, env_file=None)
    for text in (repr(s), str(s)):
        assert "sk-secret" not in text
        assert "***" in text


def test_c12_require_key_missing():
    s = load_settings(environ={}, env_file=None)
    with pytest.raises(ConfigError, match="OPENAI_API_KEY"):
        s.require_openai_api_key()
    assert load_settings(environ={"OPENAI_API_KEY": "k"}, env_file=None).require_openai_api_key() == "k"


def test_c13_get_settings_cache(monkeypatch):
    a = get_settings()
    assert get_settings() is a
    monkeypatch.setenv("FOOTMEMO_API_PORT", "8123")
    assert get_settings().api_port == 8000
    get_settings.cache_clear()
    assert get_settings().api_port == 8123


def test_c14_load_yaml(tmp_path):
    p = tmp_path / "a.yaml"
    p.write_text("a: 1\nb: [x]\n")
    assert load_yaml(p) == {"a": 1, "b": ["x"]}


@pytest.mark.parametrize("content", [None, "- 1\n- 2\n", "a: [\n"])
def test_c15_load_yaml_errors(tmp_path, content):
    p = tmp_path / "bad.yaml"
    if content is not None:
        p.write_text(content)
    with pytest.raises(ConfigError, match=str(p)):
        load_yaml(p)


def test_c16_load_config(isolated_root):
    (isolated_root / "configs").mkdir()
    (isolated_root / "configs/x.yaml").write_text("k: v\n")
    assert load_config("x") == {"k": "v"}


def test_c17_load_prompt(isolated_root):
    d = isolated_root / "configs/prompts/executive"
    d.mkdir(parents=True)
    (d / "v1.md").write_text("프롬프트 본문\n", encoding="utf-8")
    assert load_prompt("executive", "v1") == "프롬프트 본문\n"
    with pytest.raises(ConfigError):
        load_prompt("executive", "v9")


def test_c18_module_query(isolated_root):
    r = run_py(["-m", "footmemo.common.config", "api_port"], cwd=isolated_root)
    assert r.returncode == 0, r.stderr
    assert r.stdout == "8000\n"


def test_c19_secret_query_blocked(isolated_root):
    env = {**os.environ, "OPENAI_API_KEY": "sk-x"}
    r = run_py(["-m", "footmemo.common.config", "openai_api_key"], cwd=isolated_root, env=env)
    assert r.returncode == 2
    assert "sk-x" not in r.stdout and "sk-x" not in r.stderr
    assert "조회 불가 필드" in r.stderr


# ---------------------------------------------------------------- paths

def test_p1_root_override(isolated_root):
    p = get_paths()
    assert p.root == isolated_root
    assert p.gpu_lock == isolated_root / "run" / "gpu.lock"
    assert p.canonical_db == isolated_root / "data/processed/canonical.sqlite"


def test_p2_default_root(monkeypatch):
    monkeypatch.delenv("FOOTMEMO_ROOT")
    root = project_root()
    assert root == Path(paths_mod.__file__).resolve().parents[3]
    assert (root / "pyproject.toml").is_file()


def test_p3_no_mkdir(isolated_root):
    p = get_paths()
    _ = (p.data, p.app_db, p.gpu_lock, p.eval_reports)
    assert not (isolated_root / "data").exists()
    assert not (isolated_root / "run").exists()


# ---------------------------------------------------------------- io

def no_tmp(d: Path) -> bool:
    return list(d.glob(".*.tmp")) == []


def test_i1_atomic_text(tmp_path):
    p = tmp_path / "a/b/c.txt"
    atomic_write_text(p, "한글")
    assert p.read_text(encoding="utf-8") == "한글"


def test_i2_serialization_error_keeps_original(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text("old")

    def gen():
        yield {"a": 1}
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        atomic_write_jsonl(p, gen())
    assert p.read_text() == "old"
    assert no_tmp(tmp_path)


def test_i3_replace_error_keeps_original(tmp_path, monkeypatch):
    p = tmp_path / "x.json"
    p.write_text("old")

    def fail(*a, **k):
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        atomic_write_json(p, {"a": 1})
    assert p.read_text() == "old"
    assert no_tmp(tmp_path)


def test_i4_json_unicode(tmp_path):
    p = tmp_path / "x.json"
    atomic_write_json(p, {"a": "한"})
    text = p.read_text(encoding="utf-8")
    assert '"한"' in text and text.endswith("\n")
    assert atomic_write_jsonl(tmp_path / "y.jsonl", [{"a": 1}, {"b": 2}]) == 2


def test_i5_atomic_path_ok(tmp_path):
    p = tmp_path / "out.bin"
    with atomic_path(p) as t:
        assert not t.exists()
        t.write_text("x")
    assert p.read_text() == "x"
    assert not t.exists()


def test_i6_atomic_path_fail(tmp_path):
    p = tmp_path / "out.bin"
    p.write_text("orig")
    with pytest.raises(RuntimeError):
        with atomic_path(p) as t:
            t.write_text("new")
            raise RuntimeError
    assert p.read_text() == "orig"
    assert not t.exists()
    assert no_tmp(tmp_path)


def test_i7_append_read(tmp_path):
    p = tmp_path / "a.jsonl"
    assert append_jsonl(p, [{"a": 1}]) == 1
    assert append_jsonl(p, [{"a": 1}]) == 1
    assert read_jsonl(p) == [{"a": 1}, {"a": 1}]


def test_i8_broken_last_line(tmp_path, caplog):
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\n{"a":')
    with caplog.at_level("WARNING"):
        assert read_jsonl(p) == [{"a": 1}]
    assert any(r.levelname == "WARNING" for r in caplog.records)


def test_i9_broken_middle_line(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\nxx\n{"a":2}\n')
    with pytest.raises(JsonlDecodeError) as ei:
        read_jsonl(p)
    assert ei.value.lineno == 2
    assert ei.value.path == p


def test_i10_blank_lines(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\n\n  \n{"a":2}\n')
    assert read_jsonl(p) == [{"a": 1}, {"a": 2}]


def test_i11_non_object(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('[1,2]\n{"a":1}\n')
    with pytest.raises(JsonlDecodeError) as ei:
        read_jsonl(p)
    assert ei.value.lineno == 1


def test_i12_tail_repair_garbage(tmp_path, caplog):
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\n{"a":')
    with caplog.at_level("WARNING"):
        append_jsonl(p, [{"b": 2}])
    assert p.read_text() == '{"a":1}\n{"b": 2}\n'  # json.dumps 기본 구분자(", ", ": ")
    assert read_jsonl(p) == [{"a": 1}, {"b": 2}]
    assert any("깨진 꼬리" in r.getMessage() for r in caplog.records)


def test_i13_tail_repair_valid(tmp_path):
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}')
    append_jsonl(p, [{"b": 2}])
    assert read_jsonl(p) == [{"a": 1}, {"b": 2}]


def test_i14_missing(tmp_path):
    p = tmp_path / "none.jsonl"
    assert read_jsonl(p, missing_ok=True) == []
    with pytest.raises(FileNotFoundError):
        read_jsonl(p)


def test_i15_sha256(tmp_path):
    p = tmp_path / "abc"
    p.write_bytes(b"abc")
    assert file_sha256(p) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


# ---------------------------------------------------------------- seed

def test_d1_seed_deterministic():
    set_seed(42)
    a = [random.random() for _ in range(3)]
    set_seed(42)
    b = [random.random() for _ in range(3)]
    assert a == b


def test_d2_seed_no_torch_import():
    if "torch" in sys.modules:
        pytest.skip("torch 가 이미 로드됨")
    set_seed()
    assert "torch" not in sys.modules


# ---------------------------------------------------------------- gpu_lock

@pytest.fixture
def lock_path(tmp_path):
    return tmp_path / "run/gpu.lock"


def test_l1_acquire_contents(lock_path):
    lock = acquire_gpu_lock("train", lock_path=lock_path)
    try:
        info = json.loads(lock_path.read_text())
        assert info["pid"] == os.getpid()
        assert info["owner"] == "train"
        assert info["started_at"].endswith("Z")
        assert "cmdline" in info
    finally:
        lock.release()


def test_l2_l8_second_acquire_same_process(lock_path):
    lock = acquire_gpu_lock("train", lock_path=lock_path)
    try:
        before = lock_path.read_text()
        with pytest.raises(GpuLockError) as ei:
            acquire_gpu_lock("eval", lock_path=lock_path)
        msg = str(ei.value)
        assert "GPU 사용 중" in msg and "train" in msg and str(os.getpid()) in msg
        assert ei.value.exit_code == 3
        assert ei.value.owner["owner"] == "train"
        assert lock_path.read_text() == before  # L8: 실패한 시도가 truncate 하지 않음
    finally:
        lock.release()


CHILD_TRY = """
import sys
from pathlib import Path
from footmemo.common.gpu_lock import GpuLockError, acquire_gpu_lock
try:
    acquire_gpu_lock("child", lock_path=Path(sys.argv[1]))
except GpuLockError as e:
    print(e)
    sys.exit(e.exit_code)
"""


def test_l3_other_process_fails(lock_path, tmp_path):
    lock = acquire_gpu_lock("train", lock_path=lock_path)
    try:
        r = run_py(["-c", CHILD_TRY, str(lock_path)], cwd=tmp_path)
        assert r.returncode == 3
        assert str(os.getpid()) in r.stdout + r.stderr
    finally:
        lock.release()


def test_l4_l5_release_reacquire(lock_path):
    lock = acquire_gpu_lock("train", lock_path=lock_path)
    lock.release()
    lock.release()
    lock2 = acquire_gpu_lock("eval", lock_path=lock_path)
    try:
        assert json.loads(lock_path.read_text())["owner"] == "eval"
    finally:
        lock2.release()
    assert lock_path.exists()


CHILD_HOLD = """
import sys, time
from pathlib import Path
from footmemo.common.gpu_lock import acquire_gpu_lock
lock = acquire_gpu_lock("holder", lock_path=Path(sys.argv[1]))
print("ready", flush=True)
time.sleep(60)
"""


def test_l6_killed_holder_releases(lock_path, tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", CHILD_HOLD, str(lock_path)], cwd=tmp_path,
                            stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == "ready"
        with pytest.raises(GpuLockError):
            acquire_gpu_lock("train", lock_path=lock_path)
    finally:
        proc.kill()
        proc.wait(timeout=10)
        proc.stdout.close()
    with gpu_lock("train", lock_path=lock_path):
        pass


def test_l7_context_manager(lock_path):
    with gpu_lock("train", lock_path=lock_path) as lock:
        assert lock.owner == "train"
    acquire_gpu_lock("eval", lock_path=lock_path).release()


def test_l9_corrupt_lock_file(lock_path):
    import fcntl
    lock_path.parent.mkdir(parents=True)
    lock_path.write_text("garbage")
    fd = os.open(lock_path, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(GpuLockError, match="소유자 정보 없음") as ei:
            acquire_gpu_lock("train", lock_path=lock_path)
        assert ei.value.owner is None
    finally:
        os.close(fd)


def test_lock_default_path(isolated_root):
    with gpu_lock("train") as lock:
        assert lock.path == isolated_root / "run/gpu.lock"


# ---------------------------------------------------------------- runmeta

RUNMETA_KEYS = {"schema_version", "command", "created_at", "seed", "git", "python", "platform",
                "packages", "config", "config_files", "prompt_files", "data_files", "extra"}


def test_r1_keys():
    meta = collect_run_meta(command="x")
    assert set(meta) == RUNMETA_KEYS
    assert meta["schema_version"] == 1
    assert meta["seed"] == 42
    assert meta["created_at"].endswith("Z")


def test_r2_file_hash(isolated_root):
    f = isolated_root / "configs/a.yaml"
    f.parent.mkdir()
    f.write_text("a: 1\n")
    meta = collect_run_meta(command="x", config_files=[f])
    assert meta["config_files"] == [{"path": "configs/a.yaml", "sha256": file_sha256(f)}]


def test_r3_missing_file(isolated_root):
    meta = collect_run_meta(command="x", data_files=[isolated_root / "data/none.sqlite"])
    assert meta["data_files"][0]["sha256"] is None


def test_r4_no_package_import():
    preloaded = "torch" in sys.modules
    meta = collect_run_meta(command="x")
    if not preloaded:
        assert "torch" not in sys.modules
    assert set(RUNMETA_PACKAGES) <= set(meta["packages"])


def test_r5_git_absent(isolated_root):
    assert git_info(isolated_root) == {"commit": None, "dirty": None}


def test_r6_write(tmp_path):
    meta = collect_run_meta(command="x", extra={"k": "한"})
    path = write_run_meta(tmp_path / "out", meta)
    assert path == tmp_path / "out/run_meta.json"
    assert json.loads(path.read_text(encoding="utf-8")) == meta


# ---------------------------------------------------------------- memory schemas

def test_m1_strip():
    assert MemoryQueryRequest(question="  2022년 우승국은? ").question == "2022년 우승국은?"


@pytest.mark.parametrize("q", ["", "   "])
def test_m2_empty(q):
    with pytest.raises(ValidationError):
        MemoryQueryRequest(question=q)


def test_m3_length():
    MemoryQueryRequest(question="a" * 2000)
    with pytest.raises(ValidationError):
        MemoryQueryRequest(question="a" * 2001)


def test_m4_extra_forbidden():
    with pytest.raises(ValidationError):
        MemoryQueryRequest.model_validate({"question": "q", "x": 1})


def test_m5_response():
    assert MemoryQueryResponse(answer="", model_version="m").answer == ""
    with pytest.raises(ValidationError):
        MemoryQueryResponse(answer="a", model_version="")


def test_m6_health():
    MemoryHealthResponse(status="ok", model_version="m")
    with pytest.raises(ValidationError):
        MemoryHealthResponse(status="loading", model_version="m")


def test_m7_paths():
    assert MEMORY_QUERY_PATH == "/api/v1/memory/query"
    assert MEMORY_HEALTH_PATH == "/api/v1/memory/health"


def test_m8_json_roundtrip():
    r = MemoryQueryResponse.model_validate_json('{"answer":"Argentina","model_version":"v"}')
    assert (r.answer, r.model_version) == ("Argentina", "v")


# ---------------------------------------------------------------- cli

def test_x1_help(capsys):
    with pytest.raises(SystemExit) as ei:
        cli.main(["--help"])
    assert ei.value.code == 0
    assert "footmemo" in capsys.readouterr().out


def test_x2_no_command():
    with pytest.raises(SystemExit) as ei:
        cli.main([])
    assert ei.value.code == 2


@pytest.fixture
def fake_cmd(monkeypatch):
    """가짜 서브커맨드 'hello'. behavior['run'] 을 바꿔 동작을 지정한다."""
    behavior = {"run": lambda args: 7}
    module = types.ModuleType("tests_fake_cmd")

    def register(subparsers):
        p = subparsers.add_parser("hello")
        p.set_defaults(func=lambda args: behavior["run"](args))

    module.register = register
    monkeypatch.setitem(sys.modules, "tests_fake_cmd", module)
    monkeypatch.setattr(cli, "COMMAND_MODULES", ("tests_fake_cmd",))
    return behavior


def test_x3_registration(fake_cmd):
    assert cli.main(["hello"]) == 7


def raiser(exc):
    def run(args):
        raise exc
    return run


def test_x4_config_error(fake_cmd, capsys):
    fake_cmd["run"] = raiser(ConfigError("bad"))
    assert cli.main(["hello"]) == 1
    err = capsys.readouterr().err
    assert "오류: bad" in err
    assert "Traceback" not in err


def test_x5_gpu_lock_error(fake_cmd):
    fake_cmd["run"] = raiser(GpuLockError(Path("/x"), None))
    assert cli.main(["hello"]) == 3


def test_x6_other_exception_propagates(fake_cmd):
    fake_cmd["run"] = raiser(ValueError("v"))
    with pytest.raises(ValueError):
        cli.main(["hello"])


def test_x7_keyboard_interrupt(fake_cmd, capsys):
    fake_cmd["run"] = raiser(KeyboardInterrupt())
    assert cli.main(["hello"]) == 130
    assert "중단됨" in capsys.readouterr().err


def test_x8_log_level(fake_cmd):
    assert cli.main(["--log-level", "DEBUG", "hello"]) == 7


def test_x9_console_script(tmp_path):
    exe = Path(sys.executable).parent / "footmemo"
    r = subprocess.run([str(exe), "--help"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([str(exe)], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2


def test_x10_no_heavy_imports(tmp_path):
    code = ("import footmemo.cli, footmemo.memory.schemas, footmemo.common.config, footmemo.common.runmeta, "
            "footmemo.common.gpu_lock, sys; "
            "print(sorted({'torch','transformers','openai','sqlalchemy'} & set(sys.modules)))")
    r = run_py(["-c", code], cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"
