#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PY=".venv/bin/python"
if [[ ! -x "$PY" ]]; then
  PY="python3"
fi

if [[ $# -eq 0 || -z "${1:-}" ]]; then
  exec "$PY" -m motionforge studio --port 8765 --detach
else
  exec "$PY" -m motionforge studio "$1" --port 8765 --detach
fi
