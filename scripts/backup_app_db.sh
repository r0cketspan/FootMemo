#!/usr/bin/env bash
# 앱 DB(SQLite) 마이그레이션 전 백업. 사용법: scripts/backup_app_db.sh (인자 없음)
# 복원(수동): 서비스 중지 → cp data/app/backups/app.<ts>.db data/app/app.db
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python

URL=$("$PY" -m footmemo.common.config app_db_url)
if [[ "$URL" != sqlite:///* ]]; then
  echo "sqlite 전용 백업 스크립트입니다: ${URL%%:*}" >&2
  exit 1
fi

DB_PATH="${URL#sqlite:///}"
if [[ ! -f "$DB_PATH" ]]; then
  echo "백업할 DB 없음: $DB_PATH (최초 마이그레이션)"
  exit 0
fi

TS=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP_DIR="$(dirname "$DB_PATH")/backups"
OUT="$BACKUP_DIR/app.${TS}.db"
mkdir -p "$BACKUP_DIR"
if [[ -e "$OUT" ]]; then
  echo "백업 대상이 이미 존재합니다(덮어쓰기 금지): $OUT" >&2
  exit 1
fi

"$PY" - "$DB_PATH" "$OUT" <<'PYEOF'
import sqlite3
import sys

path, out = sys.argv[1], sys.argv[2]
src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
dst = sqlite3.connect(out)
try:
    src.backup(dst)
    result = dst.execute("PRAGMA integrity_check").fetchone()[0]
finally:
    dst.close()
    src.close()
if result != "ok":
    print(f"백업 무결성 검사 실패: {result}", file=sys.stderr)
    sys.exit(1)
PYEOF

echo "$OUT"
