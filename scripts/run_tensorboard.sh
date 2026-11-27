#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="$(.venv/bin/python -m footmemo.common.config tensorboard_port)"   # 02 설정 조회 진입점(비밀값 미출력)
exec .venv/bin/tensorboard --logdir experiments --host 127.0.0.1 --port "$PORT"
