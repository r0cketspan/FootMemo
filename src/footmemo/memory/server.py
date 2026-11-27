"""Memory 서버(FR-19). `uvicorn footmemo.memory.server:app` — import 는 가볍게, 모델 로드는 lifespan 에서."""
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


def is_cuda_oom(exc: BaseException) -> bool:
    return type(exc).__name__ == "OutOfMemoryError"


def _default_loader() -> MemoryModel:
    settings = get_settings()
    return MemoryModel.load(load_config("training")["model_name"], settings.memory_adapter_path,
                            GenerationConfig(max_new_tokens=settings.memory_max_new_tokens))


def _default_lock() -> AbstractContextManager:
    return gpu_lock(GPU_LOCK_OWNER)


def create_app(*, loader: Callable[[], MemoryModel] | None = None,
               lock: Callable[[], AbstractContextManager] | None = None) -> FastAPI:
    loader = loader or _default_loader
    lock = lock or _default_lock

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            with lock():
                app.state.model = loader()
                yield
        except Exception as exc:
            if not hasattr(app.state, "model"):
                logger.error("Memory 서버 기동 실패: %s", exc)
            raise

    app = FastAPI(title="FootMemo Memory", lifespan=lifespan)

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

    @app.get(MEMORY_HEALTH_PATH, response_model=MemoryHealthResponse)
    def health(request: Request):
        return MemoryHealthResponse(status="ok", model_version=request.app.state.model.version)

    return app


app = create_app()
