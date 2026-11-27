# -*- coding: utf-8 -*-
"""Memory 서버(FR-19, arch 7.3) — `uvicorn footmemo.memory.server:app`(scripts/run_memory.sh, 127.0.0.1:8011 전용).

원칙: import 는 가볍게, GPU 락 획득 → 모델 로드는 lifespan 에서 1회. 락·로드 실패 시 기동 자체가 실패한다
(반쯤 뜬 서버 금지, arch 9장). 생성 실패(CUDA OOM 포함)는 500 + 사유로 응답하고 서버는 계속 동작한다.
단일 GPU 모델이므로 생성은 프로세스 락으로 직렬화. 엔드포인트 함수에는 docstring 을 두지 않는다(OpenAPI 노출).
"""
from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from footmemo.common.config import get_settings, load_config
from footmemo.common.gpu_lock import gpu_lock
from footmemo.memory.model import GenerationConfig, MemoryModel
from footmemo.memory.schemas import (MEMORY_HEALTH_PATH, MEMORY_QUERY_PATH, MemoryHealthResponse,
                                     MemoryQueryRequest, MemoryQueryResponse)

logger = logging.getLogger(__name__)

GPU_LOCK_OWNER = "memory-server"
_generate_lock = threading.Lock()  # 단일 GPU 모델 동시 생성 방지


# ─────────────────────────────────────────────
# CUDA OOM 판별
# - torch 를 import 하지 않고 예외 클래스 이름으로 판별
# ─────────────────────────────────────────────
def is_cuda_oom(exc: BaseException) -> bool:
    """예외가 torch OutOfMemoryError 인지 판별한다."""
    return type(exc).__name__ == "OutOfMemoryError"


# ─────────────────────────────────────────────
# 기본 모델 로더
# - 베이스 모델 ID 는 configs/training.yaml 의 model_name (학습과 동일)
# - 어댑터·max_new_tokens 는 Settings (MEMORY_ADAPTER_PATH, FOOTMEMO_MEMORY_MAX_NEW_TOKENS)
# ─────────────────────────────────────────────
def _default_loader() -> MemoryModel:
    """설정 기준으로 MemoryModel 을 로드한다."""
    settings = get_settings()
    return MemoryModel.load(load_config("training")["model_name"], settings.memory_adapter_path,
                            GenerationConfig(max_new_tokens=settings.memory_max_new_tokens))


# ─────────────────────────────────────────────
# 기본 GPU 락
# - owner='memory-server' (02 spec 3.5)
# ─────────────────────────────────────────────
def _default_lock() -> AbstractContextManager:
    """Memory 서버용 GPU 락 context manager 를 반환한다."""
    return gpu_lock(GPU_LOCK_OWNER)


# ─────────────────────────────────────────────
# Memory FastAPI 앱 생성
# - loader·lock 주입 — 테스트는 GPU 없이 계약 검증 (13 test #1~#13)
# - lifespan 에서 락 → 로드 순서 (13 test #8), 로드는 1회 (13 test #6)
# ─────────────────────────────────────────────
def create_app(*, loader: Callable[[], MemoryModel] | None = None,
               lock: Callable[[], AbstractContextManager] | None = None) -> FastAPI:
    """Memory API 앱을 만든다."""
    loader = loader or _default_loader
    lock = lock or _default_lock

    # ─────────────────────────────────────────────
    # 기동 시 락·로드, 종료 시 해제
    # - 락 실패·로드 실패 → 예외 전파로 기동 실패 (13 test #7, #10)
    # - 모델 로드 전 실패만 오류 로그 — 요청 처리 중 예외와 구분
    # ─────────────────────────────────────────────
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """GPU 락을 잡고 모델을 로드한 뒤 서버 수명 동안 보유한다."""
        try:
            with lock():
                app.state.model = loader()
                yield
        except Exception as exc:
            if not hasattr(app.state, "model"):
                logger.error("Memory 서버 기동 실패: %s", exc)
            raise

    app = FastAPI(title="FootMemo Memory", lifespan=lifespan)

    # ─────────────────────────────────────────────
    # POST 질의 엔드포인트
    # - 생성은 _generate_lock 으로 직렬화 (13 test #13)
    # - CUDA OOM → empty_cache 후 500 cuda_oom, 그 외 → 500 generation_error (13 test #4, #5)
    # - 메인 API 는 500 을 memory_unavailable 로 처리 (arch 9장)
    # ─────────────────────────────────────────────
    @app.post(MEMORY_QUERY_PATH, response_model=MemoryQueryResponse)
    def query(body: MemoryQueryRequest, request: Request):
        model: MemoryModel = request.app.state.model
        try:
            with _generate_lock:
                answer = model.generate(body.question)
        except Exception as exc:
            if is_cuda_oom(exc):
                logger.error("생성 중 CUDA OOM: %s", exc)
                torch = sys.modules.get("torch")  # 실제 OOM 이면 torch 는 이미 로드됨
                if torch is not None:
                    torch.cuda.empty_cache()
                return JSONResponse(status_code=500, content={"detail": "cuda_oom"})
            logger.exception("생성 실패")
            return JSONResponse(status_code=500, content={"detail": "generation_error"})
        return MemoryQueryResponse(answer=answer, model_version=model.version)

    # ─────────────────────────────────────────────
    # GET health 엔드포인트
    # - 모델 로드 완료 후에만 요청을 받으므로 항상 status=ok
    # ─────────────────────────────────────────────
    @app.get(MEMORY_HEALTH_PATH, response_model=MemoryHealthResponse)
    def health(request: Request):
        return MemoryHealthResponse(status="ok", model_version=request.app.state.model.version)

    return app


app = create_app()
