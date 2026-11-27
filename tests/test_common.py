# -*- coding: utf-8 -*-
"""02-common-cli 단위테스트: config, paths, io, seed, gpu_lock, runmeta, memory schemas, cli.

원칙: conftest 의 격리 루트만 사용 — 실제 .env·data/·run/ 을 건드리지 않는다(NFR-04).
GPU·네트워크·OpenAI 미사용. 케이스 ID 는 docs/harness/tasks/02-common-cli/test.md 기준.
"""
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


# ─────────────────────────────────────────────
# 현재 인터프리터 서브프로세스 실행
# - timeout 60초, 출력 캡처
# ─────────────────────────────────────────────
def run_py(args, cwd, env=None, **kw):
    """sys.executable 로 인자를 실행하고 CompletedProcess 를 반환한다."""
    return subprocess.run([sys.executable, *args], cwd=cwd, env=env if env is not None else os.environ.copy(),
                          capture_output=True, text=True, timeout=60, **kw)


# ---------------------------------------------------------------- config

# ─────────────────────────────────────────────
# 설정 기본값
# - 02 test.md C1
# ─────────────────────────────────────────────
def test_c1_defaults(isolated_root):
    """env·.env 없이 로드하면 spec 기본값이 된다."""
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


# ─────────────────────────────────────────────
# 격리 루트 .env 작성
# - 실제 .env 가 아닌 tmp 루트에만 기록
# ─────────────────────────────────────────────
@pytest.fixture
def dotenv_file(isolated_root):
    """격리 루트에 API 포트·키가 담긴 .env 를 만든다."""
    (isolated_root / ".env").write_text("FOOTMEMO_API_PORT=9000\nOPENAI_API_KEY=sk-test\n")


# ─────────────────────────────────────────────
# .env 로드
# - 02 test.md C2
# ─────────────────────────────────────────────
def test_c2_dotenv(dotenv_file):
    """.env 값이 Settings 에 반영된다."""
    s = load_settings(environ={})
    assert s.api_port == 9000
    assert s.openai_api_key == "sk-test"


# ─────────────────────────────────────────────
# env 우선
# - 02 test.md C3
# ─────────────────────────────────────────────
def test_c3_env_overrides_dotenv(dotenv_file):
    """같은 키는 환경변수가 .env 보다 우선한다."""
    assert load_settings(environ={"FOOTMEMO_API_PORT": "9100"}).api_port == 9100


# ─────────────────────────────────────────────
# os.environ 비변경
# - 02 test.md C4
# ─────────────────────────────────────────────
def test_c4_os_environ_untouched(dotenv_file):
    """.env 로드가 os.environ 을 바꾸지 않는다."""
    load_settings(environ={})
    load_settings()
    assert "OPENAI_API_KEY" not in os.environ


# ─────────────────────────────────────────────
# 포트 오류
# - 02 test.md C5
# ─────────────────────────────────────────────
@pytest.mark.parametrize("value", ["abc", "0", "70000"])
def test_c5_bad_port(value):
    """정수 아님·범위 밖 포트는 키 이름이 담긴 ConfigError."""
    with pytest.raises(ConfigError, match="FOOTMEMO_API_PORT"):
        load_settings(environ={"FOOTMEMO_API_PORT": value}, env_file=None)


# ─────────────────────────────────────────────
# max_new_tokens 검증
# - 02 test.md C5 변형 (13 요청 필드)
# ─────────────────────────────────────────────
def test_c5b_bad_max_new_tokens():
    """양의 정수가 아닌 FOOTMEMO_MEMORY_MAX_NEW_TOKENS 는 ConfigError."""
    for value in ("0", "x"):
        with pytest.raises(ConfigError, match="FOOTMEMO_MEMORY_MAX_NEW_TOKENS"):
            load_settings(environ={"FOOTMEMO_MEMORY_MAX_NEW_TOKENS": value}, env_file=None)
    s = load_settings(environ={"FOOTMEMO_MEMORY_MAX_NEW_TOKENS": "64"}, env_file=None)
    assert s.memory_max_new_tokens == 64


# ─────────────────────────────────────────────
# memory_url 정규화
# - 02 test.md C6
# ─────────────────────────────────────────────
def test_c6_memory_url_strip():
    """끝 '/' 를 제거한다."""
    assert load_settings(environ={"FOOTMEMO_MEMORY_URL": "http://x:1/"}, env_file=None).memory_url == "http://x:1"


# ─────────────────────────────────────────────
# memory_url 형식 오류
# - 02 test.md C7
# ─────────────────────────────────────────────
def test_c7_memory_url_invalid():
    """http(s):// 로 시작하지 않으면 ConfigError."""
    with pytest.raises(ConfigError):
        load_settings(environ={"FOOTMEMO_MEMORY_URL": "x:1"}, env_file=None)


# ─────────────────────────────────────────────
# memory_url 파생
# - 02 test.md C8
# ─────────────────────────────────────────────
def test_c8_memory_url_derived():
    """미지정 시 host·port 로 만든다."""
    s = load_settings(environ={"FOOTMEMO_MEMORY_HOST": "h", "FOOTMEMO_MEMORY_PORT": "9"}, env_file=None)
    assert s.memory_url == "http://h:9"


# ─────────────────────────────────────────────
# CORS 파싱
# - 02 test.md C9
# ─────────────────────────────────────────────
def test_c9_cors():
    """쉼표 분리 후 공백·빈 항목을 제거한다."""
    s = load_settings(environ={"FOOTMEMO_CORS_ORIGINS": " a , ,b"}, env_file=None)
    assert s.cors_origins == ("a", "b")


# ─────────────────────────────────────────────
# 어댑터 상대경로
# - 02 test.md C10
# ─────────────────────────────────────────────
def test_c10_adapter_relative(isolated_root):
    """상대 어댑터 경로를 루트 기준 절대경로로 바꾼다."""
    s = load_settings(environ={"MEMORY_ADAPTER_PATH": "models/memory/r1/adapter"}, env_file=None)
    assert s.memory_adapter_path == isolated_root / "models/memory/r1/adapter"
    assert isinstance(s.memory_adapter_path, Path)


# ─────────────────────────────────────────────
# 키 마스킹
# - 02 test.md C11
# ─────────────────────────────────────────────
def test_c11_key_masked():
    """repr/str 에 키 원문이 나오지 않는다."""
    s = load_settings(environ={"OPENAI_API_KEY": "sk-secret"}, env_file=None)
    for text in (repr(s), str(s)):
        assert "sk-secret" not in text
        assert "***" in text


# ─────────────────────────────────────────────
# 키 없음 require
# - 02 test.md C12
# ─────────────────────────────────────────────
def test_c12_require_key_missing():
    """키가 없으면 OPENAI_API_KEY 를 언급하는 ConfigError."""
    s = load_settings(environ={}, env_file=None)
    with pytest.raises(ConfigError, match="OPENAI_API_KEY"):
        s.require_openai_api_key()
    assert load_settings(environ={"OPENAI_API_KEY": "k"}, env_file=None).require_openai_api_key() == "k"


# ─────────────────────────────────────────────
# get_settings 캐시
# - 02 test.md C13
# ─────────────────────────────────────────────
def test_c13_get_settings_cache(monkeypatch):
    """같은 객체를 반환하고 cache_clear 후 재로드한다."""
    a = get_settings()
    assert get_settings() is a
    monkeypatch.setenv("FOOTMEMO_API_PORT", "8123")
    assert get_settings().api_port == 8000
    get_settings.cache_clear()
    assert get_settings().api_port == 8123


# ─────────────────────────────────────────────
# load_yaml 정상
# - 02 test.md C14
# ─────────────────────────────────────────────
def test_c14_load_yaml(tmp_path):
    """YAML mapping 을 dict 로 읽는다."""
    p = tmp_path / "a.yaml"
    p.write_text("a: 1\nb: [x]\n")
    assert load_yaml(p) == {"a": 1, "b": ["x"]}


# ─────────────────────────────────────────────
# load_yaml 오류
# - 02 test.md C15
# ─────────────────────────────────────────────
@pytest.mark.parametrize("content", [None, "- 1\n- 2\n", "a: [\n"])
def test_c15_load_yaml_errors(tmp_path, content):
    """파일 없음·비 mapping·파싱 실패는 경로가 담긴 ConfigError."""
    p = tmp_path / "bad.yaml"
    if content is not None:
        p.write_text(content)
    with pytest.raises(ConfigError, match=str(p)):
        load_yaml(p)


# ─────────────────────────────────────────────
# load_config
# - 02 test.md C16
# ─────────────────────────────────────────────
def test_c16_load_config(isolated_root):
    """configs/<name>.yaml 을 dict 로 읽는다."""
    (isolated_root / "configs").mkdir()
    (isolated_root / "configs/x.yaml").write_text("k: v\n")
    assert load_config("x") == {"k": "v"}


# ─────────────────────────────────────────────
# load_prompt
# - 02 test.md C17
# ─────────────────────────────────────────────
def test_c17_load_prompt(isolated_root):
    """프롬프트 텍스트를 읽고, 없는 버전은 ConfigError."""
    d = isolated_root / "configs/prompts/executive"
    d.mkdir(parents=True)
    (d / "v1.md").write_text("프롬프트 본문\n", encoding="utf-8")
    assert load_prompt("executive", "v1") == "프롬프트 본문\n"
    with pytest.raises(ConfigError):
        load_prompt("executive", "v9")


# ─────────────────────────────────────────────
# python -m 설정 조회
# - 02 test.md C18
# ─────────────────────────────────────────────
def test_c18_module_query(isolated_root):
    """허용 필드 값을 한 줄 출력하고 rc 0."""
    r = run_py(["-m", "footmemo.common.config", "api_port"], cwd=isolated_root)
    assert r.returncode == 0, r.stderr
    assert r.stdout == "8000\n"


# ─────────────────────────────────────────────
# 비밀 조회 차단
# - 02 test.md C19
# ─────────────────────────────────────────────
def test_c19_secret_query_blocked(isolated_root):
    """openai_api_key 조회는 rc 2 이고 값이 출력되지 않는다."""
    env = {**os.environ, "OPENAI_API_KEY": "sk-x"}
    r = run_py(["-m", "footmemo.common.config", "openai_api_key"], cwd=isolated_root, env=env)
    assert r.returncode == 2
    assert "sk-x" not in r.stdout and "sk-x" not in r.stderr
    assert "조회 불가 필드" in r.stderr


# ---------------------------------------------------------------- paths

# ─────────────────────────────────────────────
# FOOTMEMO_ROOT 지정
# - 02 test.md P1
# ─────────────────────────────────────────────
def test_p1_root_override(isolated_root):
    """지정 루트 기준으로 경로가 계산된다."""
    p = get_paths()
    assert p.root == isolated_root
    assert p.gpu_lock == isolated_root / "run" / "gpu.lock"
    assert p.canonical_db == isolated_root / "data/processed/canonical.sqlite"


# ─────────────────────────────────────────────
# FOOTMEMO_ROOT 미지정
# - 02 test.md P2
# ─────────────────────────────────────────────
def test_p2_default_root(monkeypatch):
    """미지정 시 저장소 루트(pyproject.toml 위치)를 쓴다."""
    monkeypatch.delenv("FOOTMEMO_ROOT")
    root = project_root()
    assert root == Path(paths_mod.__file__).resolve().parents[3]
    assert (root / "pyproject.toml").is_file()


# ─────────────────────────────────────────────
# 디렉터리 미생성
# - 02 test.md P3
# ─────────────────────────────────────────────
def test_p3_no_mkdir(isolated_root):
    """get_paths() 호출만으로 디렉터리가 생기지 않는다."""
    p = get_paths()
    _ = (p.data, p.app_db, p.gpu_lock, p.eval_reports)
    assert not (isolated_root / "data").exists()
    assert not (isolated_root / "run").exists()


# ---------------------------------------------------------------- io

# ─────────────────────────────────────────────
# tmp 잔여 확인
# - 원자적 쓰기 실패 후 .tmp 가 남지 않았는지
# ─────────────────────────────────────────────
def no_tmp(d: Path) -> bool:
    """디렉터리에 '.*.tmp' 파일이 없으면 True."""
    return list(d.glob(".*.tmp")) == []


# ─────────────────────────────────────────────
# 원자적 쓰기 기본
# - 02 test.md I1
# ─────────────────────────────────────────────
def test_i1_atomic_text(tmp_path):
    """상위 디렉터리를 만들고 내용을 기록한다."""
    p = tmp_path / "a/b/c.txt"
    atomic_write_text(p, "한글")
    assert p.read_text(encoding="utf-8") == "한글"


# ─────────────────────────────────────────────
# 직렬화 예외 시 원본 보존
# - 02 test.md I2
# ─────────────────────────────────────────────
def test_i2_serialization_error_keeps_original(tmp_path):
    """행 순회 중 예외가 나도 원본 불변·tmp 없음."""
    p = tmp_path / "x.jsonl"
    p.write_text("old")

    # ─────────────────────────────────────────────
    # 1행 후 예외 생성기
    # ─────────────────────────────────────────────
    def gen():
        """한 행을 내고 RuntimeError 를 던진다."""
        yield {"a": 1}
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        atomic_write_jsonl(p, gen())
    assert p.read_text() == "old"
    assert no_tmp(tmp_path)


# ─────────────────────────────────────────────
# replace 실패 시 원본 보존
# - 02 test.md I3
# ─────────────────────────────────────────────
def test_i3_replace_error_keeps_original(tmp_path, monkeypatch):
    """os.replace 실패에도 원본 불변·tmp 없음."""
    p = tmp_path / "x.json"
    p.write_text("old")

    # ─────────────────────────────────────────────
    # 실패하는 os.replace 대역
    # ─────────────────────────────────────────────
    def fail(*a, **k):
        """항상 OSError 를 던진다."""
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        atomic_write_json(p, {"a": 1})
    assert p.read_text() == "old"
    assert no_tmp(tmp_path)


# ─────────────────────────────────────────────
# JSON 한글·끝 개행
# - 02 test.md I4
# ─────────────────────────────────────────────
def test_i4_json_unicode(tmp_path):
    """한글을 이스케이프하지 않고 끝에 개행을 둔다."""
    p = tmp_path / "x.json"
    atomic_write_json(p, {"a": "한"})
    text = p.read_text(encoding="utf-8")
    assert '"한"' in text and text.endswith("\n")
    assert atomic_write_jsonl(tmp_path / "y.jsonl", [{"a": 1}, {"b": 2}]) == 2


# ─────────────────────────────────────────────
# atomic_path 성공
# - 02 test.md I5
# ─────────────────────────────────────────────
def test_i5_atomic_path_ok(tmp_path):
    """블록 정상 종료 시 대상 파일로 교체된다."""
    p = tmp_path / "out.bin"
    with atomic_path(p) as t:
        assert not t.exists()
        t.write_text("x")
    assert p.read_text() == "x"
    assert not t.exists()


# ─────────────────────────────────────────────
# atomic_path 실패
# - 02 test.md I6
# ─────────────────────────────────────────────
def test_i6_atomic_path_fail(tmp_path):
    """블록 예외 시 원본 유지·임시 파일 삭제."""
    p = tmp_path / "out.bin"
    p.write_text("orig")
    with pytest.raises(RuntimeError):
        with atomic_path(p) as t:
            t.write_text("new")
            raise RuntimeError
    assert p.read_text() == "orig"
    assert not t.exists()
    assert no_tmp(tmp_path)


# ─────────────────────────────────────────────
# append + read
# - 02 test.md I7
# ─────────────────────────────────────────────
def test_i7_append_read(tmp_path):
    """두 번 추가한 행을 그대로 읽는다."""
    p = tmp_path / "a.jsonl"
    assert append_jsonl(p, [{"a": 1}]) == 1
    assert append_jsonl(p, [{"a": 1}]) == 1
    assert read_jsonl(p) == [{"a": 1}, {"a": 1}]


# ─────────────────────────────────────────────
# 깨진 마지막 줄 무시
# - 02 test.md I8
# ─────────────────────────────────────────────
def test_i8_broken_last_line(tmp_path, caplog):
    """마지막 줄 파싱 실패는 경고 후 무시한다."""
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\n{"a":')
    with caplog.at_level("WARNING"):
        assert read_jsonl(p) == [{"a": 1}]
    assert any(r.levelname == "WARNING" for r in caplog.records)


# ─────────────────────────────────────────────
# 중간 줄 깨짐
# - 02 test.md I9
# ─────────────────────────────────────────────
def test_i9_broken_middle_line(tmp_path):
    """중간 줄 파싱 실패는 lineno 가 담긴 JsonlDecodeError."""
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\nxx\n{"a":2}\n')
    with pytest.raises(JsonlDecodeError) as ei:
        read_jsonl(p)
    assert ei.value.lineno == 2
    assert ei.value.path == p


# ─────────────────────────────────────────────
# 빈 줄 skip
# - 02 test.md I10
# ─────────────────────────────────────────────
def test_i10_blank_lines(tmp_path):
    """공백뿐인 줄은 건너뛴다."""
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\n\n  \n{"a":2}\n')
    assert read_jsonl(p) == [{"a": 1}, {"a": 2}]


# ─────────────────────────────────────────────
# 비객체 줄
# - 02 test.md I11
# ─────────────────────────────────────────────
def test_i11_non_object(tmp_path):
    """JSON 객체가 아닌 줄은 JsonlDecodeError."""
    p = tmp_path / "a.jsonl"
    p.write_text('[1,2]\n{"a":1}\n')
    with pytest.raises(JsonlDecodeError) as ei:
        read_jsonl(p)
    assert ei.value.lineno == 1


# ─────────────────────────────────────────────
# 꼬리 복구(잔해)
# - 02 test.md I12
# ─────────────────────────────────────────────
def test_i12_tail_repair_garbage(tmp_path, caplog):
    """깨진 꼬리를 잘라 내고 정상 추가한다."""
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}\n{"a":')
    with caplog.at_level("WARNING"):
        append_jsonl(p, [{"b": 2}])
    assert p.read_text() == '{"a":1}\n{"b": 2}\n'  # json.dumps 기본 구분자(", ", ": ")
    assert read_jsonl(p) == [{"a": 1}, {"b": 2}]
    assert any("깨진 꼬리" in r.getMessage() for r in caplog.records)


# ─────────────────────────────────────────────
# 꼬리 복구(유효)
# - 02 test.md I13
# ─────────────────────────────────────────────
def test_i13_tail_repair_valid(tmp_path):
    """개행 없는 유효 꼬리는 보존한다."""
    p = tmp_path / "a.jsonl"
    p.write_text('{"a":1}')
    append_jsonl(p, [{"b": 2}])
    assert read_jsonl(p) == [{"a": 1}, {"b": 2}]


# ─────────────────────────────────────────────
# missing_ok
# - 02 test.md I14
# ─────────────────────────────────────────────
def test_i14_missing(tmp_path):
    """없는 파일은 missing_ok 면 빈 목록, 기본은 FileNotFoundError."""
    p = tmp_path / "none.jsonl"
    assert read_jsonl(p, missing_ok=True) == []
    with pytest.raises(FileNotFoundError):
        read_jsonl(p)


# ─────────────────────────────────────────────
# sha256
# - 02 test.md I15
# ─────────────────────────────────────────────
def test_i15_sha256(tmp_path):
    """알려진 입력의 해시가 일치한다."""
    p = tmp_path / "abc"
    p.write_bytes(b"abc")
    assert file_sha256(p) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


# ---------------------------------------------------------------- seed

# ─────────────────────────────────────────────
# seed 결정성
# - 02 test.md D1
# ─────────────────────────────────────────────
def test_d1_seed_deterministic():
    """같은 seed 면 같은 난수열."""
    set_seed(42)
    a = [random.random() for _ in range(3)]
    set_seed(42)
    b = [random.random() for _ in range(3)]
    assert a == b


# ─────────────────────────────────────────────
# seed 가 torch 미import
# - 02 test.md D2
# ─────────────────────────────────────────────
def test_d2_seed_no_torch_import():
    """set_seed 가 torch 를 새로 import 하지 않는다."""
    if "torch" in sys.modules:
        pytest.skip("torch 가 이미 로드됨")
    set_seed()
    assert "torch" not in sys.modules


# ---------------------------------------------------------------- gpu_lock

# ─────────────────────────────────────────────
# tmp 락 경로
# ─────────────────────────────────────────────
@pytest.fixture
def lock_path(tmp_path):
    """테스트용 GPU 락 파일 경로."""
    return tmp_path / "run/gpu.lock"


# ─────────────────────────────────────────────
# 락 획득·내용
# - 02 test.md L1
# ─────────────────────────────────────────────
def test_l1_acquire_contents(lock_path):
    """락 파일에 pid·owner·started_at 이 기록된다."""
    lock = acquire_gpu_lock("train", lock_path=lock_path)
    try:
        info = json.loads(lock_path.read_text())
        assert info["pid"] == os.getpid()
        assert info["owner"] == "train"
        assert info["started_at"].endswith("Z")
        assert "cmdline" in info
    finally:
        lock.release()


# ─────────────────────────────────────────────
# 같은 프로세스 두 번째 획득 실패
# - 02 test.md L2, L8
# ─────────────────────────────────────────────
def test_l2_l8_second_acquire_same_process(lock_path):
    """두 번째 획득은 GpuLockError 이고 락 파일 내용이 그대로다."""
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


# ─────────────────────────────────────────────
# 다른 프로세스 획득 실패
# - 02 test.md L3
# ─────────────────────────────────────────────
def test_l3_other_process_fails(lock_path, tmp_path):
    """다른 프로세스는 exit 3 과 소유 PID 를 본다."""
    lock = acquire_gpu_lock("train", lock_path=lock_path)
    try:
        r = run_py(["-c", CHILD_TRY, str(lock_path)], cwd=tmp_path)
        assert r.returncode == 3
        assert str(os.getpid()) in r.stdout + r.stderr
    finally:
        lock.release()


# ─────────────────────────────────────────────
# release 후 재획득·멱등
# - 02 test.md L4, L5
# ─────────────────────────────────────────────
def test_l4_l5_release_reacquire(lock_path):
    """해제 후 재획득되고 release 는 여러 번 호출해도 된다."""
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


# ─────────────────────────────────────────────
# 보유 프로세스 사망 시 해제
# - 02 test.md L6
# ─────────────────────────────────────────────
def test_l6_killed_holder_releases(lock_path, tmp_path):
    """kill 된 보유자의 락은 바로 다시 잡힌다."""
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


# ─────────────────────────────────────────────
# context manager
# - 02 test.md L7
# ─────────────────────────────────────────────
def test_l7_context_manager(lock_path):
    """with 블록 종료 후 다시 획득할 수 있다."""
    with gpu_lock("train", lock_path=lock_path) as lock:
        assert lock.owner == "train"
    acquire_gpu_lock("eval", lock_path=lock_path).release()


# ─────────────────────────────────────────────
# 손상된 락 파일
# - 02 test.md L9
# ─────────────────────────────────────────────
def test_l9_corrupt_lock_file(lock_path):
    """소유자 정보를 못 읽으면 '소유자 정보 없음'."""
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


# ─────────────────────────────────────────────
# 기본 락 경로
# - 02 spec 3.5 lock_path 기본값 (test.md 외 추가)
# ─────────────────────────────────────────────
def test_lock_default_path(isolated_root):
    """lock_path 미지정 시 run/gpu.lock 을 쓴다."""
    with gpu_lock("train") as lock:
        assert lock.path == isolated_root / "run/gpu.lock"


# ---------------------------------------------------------------- runmeta

RUNMETA_KEYS = {"schema_version", "command", "created_at", "seed", "git", "python", "platform",
                "packages", "config", "config_files", "prompt_files", "data_files", "extra"}


# ─────────────────────────────────────────────
# run_meta 필수 키
# - 02 test.md R1
# ─────────────────────────────────────────────
def test_r1_keys():
    """키 집합·schema_version·seed 가 spec 과 같다."""
    meta = collect_run_meta(command="x")
    assert set(meta) == RUNMETA_KEYS
    assert meta["schema_version"] == 1
    assert meta["seed"] == 42
    assert meta["created_at"].endswith("Z")


# ─────────────────────────────────────────────
# 파일 해시
# - 02 test.md R2
# ─────────────────────────────────────────────
def test_r2_file_hash(isolated_root):
    """루트 기준 상대경로와 sha256 을 기록한다."""
    f = isolated_root / "configs/a.yaml"
    f.parent.mkdir()
    f.write_text("a: 1\n")
    meta = collect_run_meta(command="x", config_files=[f])
    assert meta["config_files"] == [{"path": "configs/a.yaml", "sha256": file_sha256(f)}]


# ─────────────────────────────────────────────
# 없는 파일
# - 02 test.md R3
# ─────────────────────────────────────────────
def test_r3_missing_file(isolated_root):
    """없는 파일은 sha256 None."""
    meta = collect_run_meta(command="x", data_files=[isolated_root / "data/none.sqlite"])
    assert meta["data_files"][0]["sha256"] is None


# ─────────────────────────────────────────────
# 패키지 import 안 함
# - 02 test.md R4
# ─────────────────────────────────────────────
def test_r4_no_package_import():
    """버전 조회가 torch 를 import 하지 않는다."""
    preloaded = "torch" in sys.modules
    meta = collect_run_meta(command="x")
    if not preloaded:
        assert "torch" not in sys.modules
    assert set(RUNMETA_PACKAGES) <= set(meta["packages"])


# ─────────────────────────────────────────────
# git 저장소 아님
# - 02 test.md R5
# ─────────────────────────────────────────────
def test_r5_git_absent(isolated_root):
    """commit·dirty 모두 None."""
    assert git_info(isolated_root) == {"commit": None, "dirty": None}


# ─────────────────────────────────────────────
# run_meta 기록
# - 02 test.md R6
# ─────────────────────────────────────────────
def test_r6_write(tmp_path):
    """run_meta.json 을 쓰고 다시 읽으면 같다."""
    meta = collect_run_meta(command="x", extra={"k": "한"})
    path = write_run_meta(tmp_path / "out", meta)
    assert path == tmp_path / "out/run_meta.json"
    assert json.loads(path.read_text(encoding="utf-8")) == meta


# ---------------------------------------------------------------- memory schemas

# ─────────────────────────────────────────────
# 질문 strip
# - 02 test.md M1
# ─────────────────────────────────────────────
def test_m1_strip():
    """질문 앞뒤 공백을 제거한다."""
    assert MemoryQueryRequest(question="  2022년 우승국은? ").question == "2022년 우승국은?"


# ─────────────────────────────────────────────
# 빈 질문
# - 02 test.md M2
# ─────────────────────────────────────────────
@pytest.mark.parametrize("q", ["", "   "])
def test_m2_empty(q):
    """빈 문자열·공백만은 ValidationError."""
    with pytest.raises(ValidationError):
        MemoryQueryRequest(question=q)


# ─────────────────────────────────────────────
# 질문 길이 상한
# - 02 test.md M3
# ─────────────────────────────────────────────
def test_m3_length():
    """2000자는 허용, 2001자는 ValidationError."""
    MemoryQueryRequest(question="a" * 2000)
    with pytest.raises(ValidationError):
        MemoryQueryRequest(question="a" * 2001)


# ─────────────────────────────────────────────
# 추가 필드 금지
# - 02 test.md M4
# ─────────────────────────────────────────────
def test_m4_extra_forbidden():
    """알 수 없는 필드는 ValidationError."""
    with pytest.raises(ValidationError):
        MemoryQueryRequest.model_validate({"question": "q", "x": 1})


# ─────────────────────────────────────────────
# 응답 스키마
# - 02 test.md M5
# ─────────────────────────────────────────────
def test_m5_response():
    """빈 answer 는 허용, 빈 model_version 은 거부."""
    assert MemoryQueryResponse(answer="", model_version="m").answer == ""
    with pytest.raises(ValidationError):
        MemoryQueryResponse(answer="a", model_version="")


# ─────────────────────────────────────────────
# health 스키마
# - 02 test.md M6
# ─────────────────────────────────────────────
def test_m6_health():
    """status 는 'ok' 만 허용한다."""
    MemoryHealthResponse(status="ok", model_version="m")
    with pytest.raises(ValidationError):
        MemoryHealthResponse(status="loading", model_version="m")


# ─────────────────────────────────────────────
# 경로 상수
# - 02 test.md M7
# ─────────────────────────────────────────────
def test_m7_paths():
    """query·health 경로 상수가 계약과 같다."""
    assert MEMORY_QUERY_PATH == "/api/v1/memory/query"
    assert MEMORY_HEALTH_PATH == "/api/v1/memory/health"


# ─────────────────────────────────────────────
# JSON 왕복
# - 02 test.md M8
# ─────────────────────────────────────────────
def test_m8_json_roundtrip():
    """JSON 으로부터 응답 모델을 검증·복원한다."""
    r = MemoryQueryResponse.model_validate_json('{"answer":"Argentina","model_version":"v"}')
    assert (r.answer, r.model_version) == ("Argentina", "v")


# ---------------------------------------------------------------- cli

# ─────────────────────────────────────────────
# --help
# - 02 test.md X1
# ─────────────────────────────────────────────
def test_x1_help(capsys):
    """--help 는 exit 0 으로 usage 를 출력한다."""
    with pytest.raises(SystemExit) as ei:
        cli.main(["--help"])
    assert ei.value.code == 0
    assert "footmemo" in capsys.readouterr().out


# ─────────────────────────────────────────────
# 명령 누락
# - 02 test.md X2
# ─────────────────────────────────────────────
def test_x2_no_command():
    """서브커맨드 없이 실행하면 exit 2."""
    with pytest.raises(SystemExit) as ei:
        cli.main([])
    assert ei.value.code == 2


# ─────────────────────────────────────────────
# 가짜 서브커맨드 등록
# - COMMAND_MODULES 를 가짜 모듈 하나로 교체
# ─────────────────────────────────────────────
@pytest.fixture
def fake_cmd(monkeypatch):
    """가짜 서브커맨드 'hello'. behavior['run'] 을 바꿔 동작을 지정한다."""
    behavior = {"run": lambda args: 7}
    module = types.ModuleType("tests_fake_cmd")

    # ─────────────────────────────────────────────
    # 가짜 register
    # ─────────────────────────────────────────────
    def register(subparsers):
        """hello 서브커맨드를 등록한다."""
        p = subparsers.add_parser("hello")
        p.set_defaults(func=lambda args: behavior["run"](args))

    module.register = register
    monkeypatch.setitem(sys.modules, "tests_fake_cmd", module)
    monkeypatch.setattr(cli, "COMMAND_MODULES", ("tests_fake_cmd",))
    return behavior


# ─────────────────────────────────────────────
# 서브커맨드 등록 방식
# - 02 test.md X3
# ─────────────────────────────────────────────
def test_x3_registration(fake_cmd):
    """등록된 명령의 반환값이 종료코드가 된다."""
    assert cli.main(["hello"]) == 7


# ─────────────────────────────────────────────
# 예외를 던지는 run 생성
# ─────────────────────────────────────────────
def raiser(exc):
    """호출되면 exc 를 던지는 run 함수를 만든다."""
    # ─────────────────────────────────────────────
    # 예외 run
    # ─────────────────────────────────────────────
    def run(args):
        """주어진 예외를 던진다."""
        raise exc
    return run


# ─────────────────────────────────────────────
# exit_code 예외
# - 02 test.md X4
# ─────────────────────────────────────────────
def test_x4_config_error(fake_cmd, capsys):
    """ConfigError 는 '오류: ...' 출력 후 1, 트레이스백 없음."""
    fake_cmd["run"] = raiser(ConfigError("bad"))
    assert cli.main(["hello"]) == 1
    err = capsys.readouterr().err
    assert "오류: bad" in err
    assert "Traceback" not in err


# ─────────────────────────────────────────────
# GpuLockError 매핑
# - 02 test.md X5
# ─────────────────────────────────────────────
def test_x5_gpu_lock_error(fake_cmd):
    """GpuLockError 는 종료코드 3."""
    fake_cmd["run"] = raiser(GpuLockError(Path("/x"), None))
    assert cli.main(["hello"]) == 3


# ─────────────────────────────────────────────
# 일반 예외 전파
# - 02 test.md X6
# ─────────────────────────────────────────────
def test_x6_other_exception_propagates(fake_cmd):
    """exit_code 없는 예외는 그대로 전파된다."""
    fake_cmd["run"] = raiser(ValueError("v"))
    with pytest.raises(ValueError):
        cli.main(["hello"])


# ─────────────────────────────────────────────
# KeyboardInterrupt
# - 02 test.md X7
# ─────────────────────────────────────────────
def test_x7_keyboard_interrupt(fake_cmd, capsys):
    """Ctrl+C 는 종료코드 130."""
    fake_cmd["run"] = raiser(KeyboardInterrupt())
    assert cli.main(["hello"]) == 130
    assert "중단됨" in capsys.readouterr().err


# ─────────────────────────────────────────────
# --log-level
# - 02 test.md X8
# ─────────────────────────────────────────────
def test_x8_log_level(fake_cmd):
    """전역 --log-level 과 함께 정상 실행된다."""
    assert cli.main(["--log-level", "DEBUG", "hello"]) == 7


# ─────────────────────────────────────────────
# 콘솔 스크립트
# - 02 test.md X9
# ─────────────────────────────────────────────
def test_x9_console_script(tmp_path):
    """venv 의 footmemo --help 가 rc 0."""
    exe = Path(sys.executable).parent / "footmemo"
    r = subprocess.run([str(exe), "--help"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([str(exe)], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2


# ─────────────────────────────────────────────
# 무거운 import 없음
# - 02 test.md X10
# ─────────────────────────────────────────────
def test_x10_no_heavy_imports(tmp_path):
    """footmemo.cli import 가 torch·openai 등을 끌어오지 않는다."""
    code = ("import footmemo.cli, footmemo.memory.schemas, footmemo.common.config, footmemo.common.runmeta, "
            "footmemo.common.gpu_lock, sys; "
            "print(sorted({'torch','transformers','openai','sqlalchemy'} & set(sys.modules)))")
    r = run_py(["-c", code], cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"
