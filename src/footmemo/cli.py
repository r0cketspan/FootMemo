"""`footmemo <subcommand>` argparse 진입점. 각 작업이 COMMAND_MODULES 에 자기 모듈을 한 줄 추가한다."""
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
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="footmemo")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], default="INFO")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>", required=True)
    for module_name in COMMAND_MODULES:
        importlib.import_module(module_name).register(subparsers)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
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
