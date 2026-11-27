# -*- coding: utf-8 -*-
"""난수 시드 고정 — 학습·평가·데이터 생성 CLI 가 실행 초기에 호출한다(NFR-03, seed 42).

원칙: torch 를 새로 import 하지 않는다(arch 2장 규칙 1). 이미 로드된 경우에만 torch 시드를 건다.
numpy 는 설치돼 있으면 사용, 없으면 조용히 건너뛴다.
"""
from __future__ import annotations

import random
import sys

DEFAULT_SEED = 42


# ─────────────────────────────────────────────
# random·numpy·torch 시드 일괄 고정
# - torch 는 sys.modules 에 있을 때만 사용 (메인 API 프로세스 GPU 미사용, 규칙 1)
# - 기본값 DEFAULT_SEED=42 (NFR-03)
# ─────────────────────────────────────────────
def set_seed(seed: int = DEFAULT_SEED) -> None:
    """random·numpy·(로드된 경우) torch 시드를 고정한다.

    torch 를 직접 import 하면 메인 API 등 GPU 금지 프로세스가 torch 를 끌어오게 되므로
    sys.modules 조회로만 접근한다(02 spec 3.4).
    """
    random.seed(seed)
    try:
        import numpy
    except ImportError:
        pass
    else:
        numpy.random.seed(seed)
    torch = sys.modules.get("torch")
    if torch is not None:
        torch.manual_seed(seed)
        torch.cuda.manual_seed_all(seed)
