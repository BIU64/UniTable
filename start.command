#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
DATA_DIR="${UNITABLE_DATA_DIR:-$HOME/UniTableData}"
PORT="${UNITABLE_PORT:-8768}"

cd "$SCRIPT_DIR"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[UniTable] python3 not found. Please install Python 3.10 or newer: https://www.python.org/downloads/"
  exit 1
fi

python3 -c 'import sys; assert sys.version_info >= (3, 10)' 2>/dev/null || {
  echo "[UniTable] Python 3.10 or newer is required."
  exit 1
}

echo "[UniTable] Starting workbench at http://127.0.0.1:$PORT"
echo "[UniTable] Data directory: $DATA_DIR"
exec python3 "$SCRIPT_DIR/server.py" --host 127.0.0.1 --port "$PORT" --data-dir "$DATA_DIR" --open "$@"
