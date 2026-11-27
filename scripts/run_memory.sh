#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
HOST="$(.venv/bin/python -m footmemo.common.config memory_host)"
PORT="$(.venv/bin/python -m footmemo.common.config memory_port)"
exec .venv/bin/uvicorn footmemo.memory.server:app --host "$HOST" --port "$PORT" --workers 1
