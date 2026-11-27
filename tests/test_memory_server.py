# -*- coding: utf-8 -*-
"""13-memory-server 테스트: Memory API 계약·기동 순서·오류 응답·경량 import.

원칙: 기본(CPU)은 가짜 모델·nullcontext 락 — GPU·모델 다운로드 없이 계약만 검증한다.
실제 모델 케이스(G1, G2)는 gpu·network 마커로 수동 실행(`pytest -m gpu`).
케이스 번호는 docs/harness/tasks/13-memory-server/test.md 기준.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from footmemo.common.config import get_settings, load_config
from footmemo.common.gpu_lock import GpuLockError
from footmemo.memory.model import (AdapterLoadError, GenerationConfig, MemoryModel, model_version_for,
                                   validate_adapter_path)
from footmemo.memory.schemas import MEMORY_HEALTH_PATH, MEMORY_QUERY_PATH, MemoryQueryResponse
from footmemo.memory.server import create_app, is_cuda_oom


# ─────────────────────────────────────────────
# 가짜 Memory 모델
# - fn 미지정 시 'echo:<질문>' 반환
# ─────────────────────────────────────────────
class FakeMemoryModel:
    """MemoryModel 대신 쓰는 CPU 전용 가짜 모델."""
    version = "fake-v1"

    # ─────────────────────────────────────────────
    # 생성 함수 주입
    # ─────────────────────────────────────────────
    def __init__(self, fn=None) -> None:
        """생성 동작을 바꿀 함수를 저장한다."""
        self.fn = fn

    # ─────────────────────────────────────────────
    # 가짜 생성
    # ─────────────────────────────────────────────
    def generate(self, question: str) -> str:
        """fn 결과 또는 echo 문자열을 반환한다."""
        if self.fn is not None:
            return self.fn(question)
        return f"echo:{question}"


# ─────────────────────────────────────────────
# CUDA OOM 대역 예외
# - 서버는 클래스 이름으로 OOM 판별
# ─────────────────────────────────────────────
class OutOfMemoryError(RuntimeError):
    """torch.OutOfMemoryError 대역(클래스명 기반 판별)."""


# ─────────────────────────────────────────────
# 가짜 모델 TestClient
# - 락은 nullcontext — 실제 GPU 락 미사용
# ─────────────────────────────────────────────
def make_client(fn=None, **kwargs) -> TestClient:
    """가짜 모델로 Memory 앱 TestClient 를 만든다."""
    return TestClient(create_app(loader=lambda: FakeMemoryModel(fn), lock=nullcontext, **kwargs))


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
# query 계약
# - 13 test.md #1
# ─────────────────────────────────────────────
def test_1_query_contract():
    """POST query 가 200 과 answer·model_version 만 반환한다."""
    with make_client() as client:
        r = client.post(MEMORY_QUERY_PATH, json={"question": "2022년 우승국은?"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"answer", "model_version"}
    MemoryQueryResponse.model_validate(body)
    assert body["answer"] == "echo:2022년 우승국은?"
    assert body["model_version"] == "fake-v1"


# ─────────────────────────────────────────────
# health 계약
# - 13 test.md #2
# ─────────────────────────────────────────────
def test_2_health_contract():
    """GET health 가 status ok 와 model_version 을 반환한다."""
    with make_client() as client:
        r = client.get(MEMORY_HEALTH_PATH)
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "model_version": "fake-v1"}


# ─────────────────────────────────────────────
# 입력 검증
# - 13 test.md #3
# ─────────────────────────────────────────────
@pytest.mark.parametrize("payload", [{}, {"question": ""}, {"question": "   "}, {"question": "가" * 2001},
                                     {"question": "q", "x": 1}])
def test_3_validation(payload):
    """스키마 위반 요청은 422."""
    with make_client() as client:
        assert client.post(MEMORY_QUERY_PATH, json=payload).status_code == 422


# ─────────────────────────────────────────────
# CUDA OOM 응답
# - 13 test.md #4
# ─────────────────────────────────────────────
def test_4_oom():
    """생성 중 OOM 은 500 cuda_oom."""
    # ─────────────────────────────────────────────
    # OOM 발생 대역
    # ─────────────────────────────────────────────
    def boom(_q):
        """OutOfMemoryError 를 던진다."""
        raise OutOfMemoryError("CUDA out of memory")

    assert is_cuda_oom(OutOfMemoryError()) and not is_cuda_oom(RuntimeError())
    with make_client(boom) as client:
        r = client.post(MEMORY_QUERY_PATH, json={"question": "q"})
    assert r.status_code == 500 and r.json() == {"detail": "cuda_oom"}


# ─────────────────────────────────────────────
# 일반 생성 예외
# - 13 test.md #5
# ─────────────────────────────────────────────
def test_5_generic_error():
    """그 외 생성 예외는 500 generation_error."""
    # ─────────────────────────────────────────────
    # 일반 예외 대역
    # ─────────────────────────────────────────────
    def boom(_q):
        """RuntimeError 를 던진다."""
        raise RuntimeError("x")

    with make_client(boom) as client:
        r = client.post(MEMORY_QUERY_PATH, json={"question": "q"})
    assert r.status_code == 500 and r.json() == {"detail": "generation_error"}


# ─────────────────────────────────────────────
# 빈 답변 허용
# - 13 test.md #1 변형 (02 M5 빈 answer 허용)
# ─────────────────────────────────────────────
def test_5b_empty_answer():
    """빈 생성 결과도 200 으로 그대로 반환한다."""
    with make_client(lambda _q: "") as client:
        r = client.post(MEMORY_QUERY_PATH, json={"question": "q"})
    assert r.status_code == 200 and r.json()["answer"] == ""


# ─────────────────────────────────────────────
# 모델 1회 로드
# - 13 test.md #6
# ─────────────────────────────────────────────
def test_6_loaded_once():
    """요청 3회에도 loader 는 1회만 호출된다."""
    calls = []

    # ─────────────────────────────────────────────
    # 호출 횟수 기록 loader
    # ─────────────────────────────────────────────
    def loader():
        """호출을 기록하고 가짜 모델을 반환한다."""
        calls.append(1)
        return FakeMemoryModel()

    with TestClient(create_app(loader=loader, lock=nullcontext)) as client:
        for _ in range(3):
            assert client.post(MEMORY_QUERY_PATH, json={"question": "q"}).status_code == 200
    assert len(calls) == 1


# ─────────────────────────────────────────────
# 락 실패 시 기동 실패
# - 13 test.md #7
# ─────────────────────────────────────────────
def test_7_lock_failure_aborts_startup():
    """GPU 락 실패면 기동이 실패하고 로드하지 않는다."""
    calls = []

    # ─────────────────────────────────────────────
    # 실패하는 락 대역
    # ─────────────────────────────────────────────
    def lock():
        """GpuLockError 를 던진다."""
        raise GpuLockError(Path("/x/gpu.lock"), {"owner": "training", "pid": 123, "started_at": "t"})

    app = create_app(loader=lambda: calls.append(1) or FakeMemoryModel(), lock=lock)
    with pytest.raises(GpuLockError, match="GPU 사용 중: training"):
        with TestClient(app):
            pass
    assert calls == []


# ─────────────────────────────────────────────
# 락 → 로드 → 해제 순서
# - 13 test.md #8
# ─────────────────────────────────────────────
def test_8_lock_then_load_and_release():
    """락을 잡은 뒤 로드하고 종료 시 해제한다."""
    order = []

    # ─────────────────────────────────────────────
    # 순서 기록 락
    # ─────────────────────────────────────────────
    class Lock:
        """진입·해제를 기록하는 context manager."""
        # ─────────────────────────────────────────────
        # 락 진입 기록
        # ─────────────────────────────────────────────
        def __enter__(self):
            """'lock' 을 기록한다."""
            order.append("lock")

        # ─────────────────────────────────────────────
        # 락 해제 기록
        # ─────────────────────────────────────────────
        def __exit__(self, *exc):
            """'release' 를 기록한다."""
            order.append("release")

    # ─────────────────────────────────────────────
    # 순서 기록 loader
    # ─────────────────────────────────────────────
    def loader():
        """'load' 를 기록하고 가짜 모델을 반환한다."""
        order.append("load")
        return FakeMemoryModel()

    with TestClient(create_app(loader=loader, lock=Lock)):
        assert order == ["lock", "load"]
    assert order == ["lock", "load", "release"]


# ─────────────────────────────────────────────
# 로드 실패 시 락 해제
# - 13 test.md #8 변형
# ─────────────────────────────────────────────
def test_8b_load_failure_releases_lock():
    """모델 로드가 실패해도 락은 해제된다."""
    order = []

    # ─────────────────────────────────────────────
    # 순서 기록 락
    # ─────────────────────────────────────────────
    class Lock:
        """진입·해제를 기록하는 context manager."""
        # ─────────────────────────────────────────────
        # 락 진입 기록
        # ─────────────────────────────────────────────
        def __enter__(self):
            """'lock' 을 기록한다."""
            order.append("lock")

        # ─────────────────────────────────────────────
        # 락 해제 기록
        # ─────────────────────────────────────────────
        def __exit__(self, *exc):
            """'release' 를 기록한다."""
            order.append("release")

    # ─────────────────────────────────────────────
    # 실패하는 loader
    # ─────────────────────────────────────────────
    def loader():
        """AdapterLoadError 를 던진다."""
        raise AdapterLoadError("bad")

    with pytest.raises(AdapterLoadError):
        with TestClient(create_app(loader=loader, lock=Lock)):
            pass
    assert order == ["lock", "release"]


# ─────────────────────────────────────────────
# 어댑터 경로 검증
# - 13 test.md #9
# ─────────────────────────────────────────────
def test_9_validate_adapter_path(tmp_path):
    """없는 경로·빈 디렉터리는 AdapterLoadError, 정상은 통과."""
    with pytest.raises(AdapterLoadError, match="nope"):
        validate_adapter_path(tmp_path / "nope")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(AdapterLoadError, match="adapter_config.json"):
        validate_adapter_path(empty)
    ok = tmp_path / "ok"
    ok.mkdir()
    (ok / "adapter_config.json").write_text("{}")
    validate_adapter_path(ok)


# ─────────────────────────────────────────────
# 어댑터 경로 오류 시 기동 실패
# - 13 test.md #10
# ─────────────────────────────────────────────
def test_10_bad_adapter_path_aborts_before_gpu(configs_copy, monkeypatch, tmp_path):
    """GPU 패키지 import 전에 AdapterLoadError 로 기동이 실패한다."""
    missing = tmp_path / "missing-adapter"
    monkeypatch.setenv("MEMORY_ADAPTER_PATH", str(missing))
    get_settings.cache_clear()
    # unsloth/peft import 시도 자체를 실패시킨다 → AdapterLoadError 가 나오면 GPU 경로 진입 전에 막힌 것
    monkeypatch.setitem(sys.modules, "unsloth", None)
    monkeypatch.setitem(sys.modules, "peft", None)
    with pytest.raises(AdapterLoadError, match=str(missing)):
        with TestClient(create_app(lock=nullcontext)):
            pass


# ─────────────────────────────────────────────
# model_version_for
# - 13 test.md #11
# ─────────────────────────────────────────────
def test_11_model_version_for():
    """어댑터 없음은 베이스 ID, 있음은 '<베이스>+<run_id>'."""
    b = "unsloth/Qwen2.5-1.5B-Instruct-unsloth-bnb-4bit"
    assert model_version_for(b, None) == b
    assert model_version_for(b, Path("models/memory/20261128-153000-smoke/adapter")) == f"{b}+20261128-153000-smoke"


# ─────────────────────────────────────────────
# build_prompt
# - 13 test.md #12
# ─────────────────────────────────────────────
def test_12_build_prompt():
    """질문을 user 메시지 하나로 생성 프롬프트 템플릿에 넘긴다."""
    # ─────────────────────────────────────────────
    # 인자 기록 토크나이저
    # ─────────────────────────────────────────────
    class Tok:
        """apply_chat_template 인자를 기록한다."""
        # ─────────────────────────────────────────────
        # 템플릿 인자 기록
        # ─────────────────────────────────────────────
        def apply_chat_template(self, messages, tokenize=True, add_generation_prompt=False):
            """인자를 기록하고 고정 문자열을 반환한다."""
            self.args = (messages, tokenize, add_generation_prompt)
            return "PROMPT"

    tok = Tok()
    m = MemoryModel(None, tok, "v", GenerationConfig())
    assert m.build_prompt("질문") == "PROMPT"
    assert tok.args == ([{"role": "user", "content": "질문"}], False, True)


# ─────────────────────────────────────────────
# 생성 직렬화
# - 13 test.md #13
# ─────────────────────────────────────────────
def test_13_serialized_generation():
    """동시 요청 2개도 생성은 한 번에 하나씩 실행된다."""
    state = {"active": 0, "max": 0}
    guard = threading.Lock()

    # ─────────────────────────────────────────────
    # 동시 실행 수 측정 생성
    # ─────────────────────────────────────────────
    def slow(q):
        """0.2초 동안 동시 실행 수를 기록한다."""
        with guard:
            state["active"] += 1
            state["max"] = max(state["max"], state["active"])
        time.sleep(0.2)
        with guard:
            state["active"] -= 1
        return q

    with make_client(slow) as client:
        results = []
        threads = [threading.Thread(target=lambda i=i: results.append(
            client.post(MEMORY_QUERY_PATH, json={"question": f"q{i}"}).status_code)) for i in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert results == [200, 200]
    assert state["max"] == 1


# ─────────────────────────────────────────────
# 경량 import
# - 13 test.md #14
# ─────────────────────────────────────────────
def test_14_light_import():
    """서버 모듈 import 가 torch·unsloth 를 로드하지 않는다."""
    code = "import sys, footmemo.memory.server; print('torch' in sys.modules, 'unsloth' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False False"


# ─────────────────────────────────────────────
# run 스크립트
# - 13 test.md #15
# ─────────────────────────────────────────────
def test_15_run_script(repo_root):
    """run_memory.sh 가 workers 1·설정 조회·.env 미참조·실행 권한을 갖는다."""
    path = repo_root / "scripts" / "run_memory.sh"
    text = path.read_text()
    assert "--workers 1" in text
    assert "python -m footmemo.common.config memory_host" in text
    assert "python -m footmemo.common.config memory_port" in text
    assert "footmemo.memory.server:app" in text
    assert ".env" not in text
    assert path.stat().st_mode & 0o100


# ─────────────────────────────────────────────
# 기본 loader 설정 전달
# - 13 spec 기본 loader (test.md 외 추가)
# ─────────────────────────────────────────────
def test_16_default_gen_config_from_settings(configs_copy, monkeypatch):
    """기본 loader 가 training.yaml 베이스·설정 max_new_tokens 를 MemoryModel.load 에 넘긴다(GPU 없이)."""
    seen = {}

    # ─────────────────────────────────────────────
    # load 인자 기록 대역
    # ─────────────────────────────────────────────
    def fake_load(base, adapter, gen):
        """인자를 기록하고 가짜 모델을 반환한다."""
        seen.update(base=base, adapter=adapter, gen=gen)
        return FakeMemoryModel()

    monkeypatch.setenv("FOOTMEMO_MEMORY_MAX_NEW_TOKENS", "64")
    get_settings.cache_clear()
    monkeypatch.setattr(MemoryModel, "load", staticmethod(fake_load))
    with TestClient(create_app(lock=nullcontext)):
        pass
    assert seen == {"base": load_config("training")["model_name"], "adapter": None,
                    "gen": GenerationConfig(max_new_tokens=64)}


# ---------------------------------------------------------------- GPU (수동: pytest -m gpu)

BASE = "unsloth/Qwen2.5-1.5B-Instruct-unsloth-bnb-4bit"


# ─────────────────────────────────────────────
# 베이스 모델 실제 생성
# - 13 test.md G1 (gpu·network 마커, 수동)
# ─────────────────────────────────────────────
@pytest.mark.gpu
@pytest.mark.network
def test_g1_base_generate():
    """베이스 모델을 로드해 답변 문자열을 생성한다."""
    m = MemoryModel.load(BASE, None, GenerationConfig(32))
    out = m.generate("2022년 FIFA 남자 월드컵 우승국은?")
    assert isinstance(out, str) and out
    assert m.version == BASE


# ─────────────────────────────────────────────
# 어댑터 실제 생성
# - 13 test.md G2 (gpu·network 마커, 수동)
# ─────────────────────────────────────────────
@pytest.mark.gpu
@pytest.mark.network
def test_g2_adapter_generate(repo_root):
    """12 가 만든 최신 어댑터로 생성하고 version 에 run_id 가 들어간다."""
    adapters = sorted((repo_root / "models" / "memory").glob("*/adapter/adapter_config.json"))
    if not adapters:
        pytest.skip("12 어댑터 없음")
    adapter = adapters[-1].parent
    m = MemoryModel.load(BASE, adapter, GenerationConfig(32))
    assert adapter.parent.name in m.version
    assert isinstance(m.generate("2022년 FIFA 남자 월드컵 우승국은?"), str)
