# -*- coding: utf-8 -*-
"""`footmemo <subcommand>` argparse 단일 진입점 — 콘솔 스크립트 footmemo 와 python -m 이 쓴다.

원칙: 설정을 로드하지 않는다(--help 가 .env 를 읽지 않게). 정수 exit_code 속성이 있는 예외만
"오류: ..." 한 줄로 바꾸고, 그 외 예외는 트레이스백 그대로 전파한다(숨기지 않음).
각 작업이 COMMAND_MODULES 에 자기 모듈을 한 줄 추가한다. 서브커맨드 모듈은 최상위에서
torch/openai 등 무거운 패키지를 import 하지 않는다(02 spec 3.8).
"""
from __future__ import annotations

import argparse
import importlib
import logging
import sys
from collections.abc import Sequence

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_GPU_BUSY, EXIT_COST_CAP = 0, 1, 2, 3, 4

COMMAND_MODULES: tuple[str, ...] = (
    "footmemo.llm.usage_report",
    "footmemo.training.train",
    "footmemo.ingestion.fetch",
    "footmemo.preprocessing.build",
    "footmemo.wiki.build",
    "footmemo.synthesis.test_set",
)


# ─────────────────────────────────────────────
# 최상위 파서 구성 + 서브커맨드 등록
# - COMMAND_MODULES 순서대로 import 후 register(subparsers) 호출
# - 모듈 import 실패는 숨기지 않고 그대로 예외 (02 spec 6장: footmemo --help 로 회귀 감지)
# ─────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    """최상위 argparse 파서를 만들고 서브커맨드 모듈을 등록한다.

    명령 이름 소유는 각 작업 모듈이 갖고, 여기서는 등록 순서만 정한다.
    """
    parser = argparse.ArgumentParser(prog="footmemo")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], default="INFO")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>", required=True)
    for module_name in COMMAND_MODULES:
        importlib.import_module(module_name).register(subparsers)
    return parser


# ─────────────────────────────────────────────
# CLI 실행 + 예외 → 종료코드 매핑
# - exit_code 정수 속성 예외 → stderr '오류: ...' + 해당 코드 (ConfigError=1, GpuLockError=3, CostCapExceeded=4)
# - KeyboardInterrupt → 130, 그 외 예외는 전파 (트레이스백 유지)
# - bool 은 int 하위형이므로 exit_code 로 인정하지 않음
# ─────────────────────────────────────────────
def main(argv: Sequence[str] | None = None) -> int:
    """인자를 파싱해 서브커맨드를 실행하고 종료코드를 반환한다.

    예상된 운영 오류(설정·GPU 락·비용 캡)는 트레이스백 없이 메시지만 보여 주고,
    예상 못 한 버그는 트레이스백을 남겨야 원인을 추적할 수 있으므로 구분한다.
    """
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        rc = args.func(args)
    except KeyboardInterrupt:
        print("중단됨", file=sys.stderr)
        return 130
    except Exception as exc:
        exit_code = getattr(exc, "exit_code", None)
        if not isinstance(exit_code, int) or isinstance(exit_code, bool):
            raise
        print(f"오류: {exc}", file=sys.stderr)
        return exit_code
    return int(rc or 0)


if __name__ == "__main__":
    sys.exit(main())
