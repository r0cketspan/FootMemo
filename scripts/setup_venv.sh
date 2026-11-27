#!/usr/bin/env bash
# Python 3.12 venv(.venv) 생성/재사용 후 requirements.txt와 footmemo(editable)를 설치한다.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v python3.12 >/dev/null 2>&1; then
  echo "python3.12 없음: spec 2장 apt 명령을 먼저 실행하세요"
  exit 1
fi

if [ ! -d .venv ]; then
  python3.12 -m venv .venv
else
  ver="$(.venv/bin/python --version 2>&1 || true)"
  case "$ver" in
    "Python 3.12."*) echo "기존 .venv 재사용 ($ver)" ;;
    *)
      echo "기존 .venv가 Python 3.12가 아님($ver). 직접 처리 후 다시 실행하세요(삭제하지 않음)."
      exit 1
      ;;
  esac
fi

.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt -e .

echo "다음: .venv/bin/python scripts/check_env.py"
