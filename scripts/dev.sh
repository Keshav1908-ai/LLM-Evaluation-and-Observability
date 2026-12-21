#!/usr/bin/env bash
# Start LLMInsight locally without Docker: FastAPI on :8000 (SQLite, in-process jobs) and Next.js on :3000.
# First run creates backend/.venv, installs dependencies and seeds the synthetic demo workspace.
#   ./scripts/dev.sh            # start both
#   ./scripts/dev.sh --reseed   # rebuild the demo data first
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON:-python3}"
BIN="bin"; [[ "${OS:-}" == "Windows_NT" ]] && BIN="Scripts"

cd "$ROOT/backend"
if [[ ! -d .venv ]]; then
  echo "› creating backend/.venv"
  "$PY" -m venv .venv
  ".venv/$BIN/python" -m pip install -q --upgrade pip
  ".venv/$BIN/python" -m pip install -q -e ".[dev]" -e "../llminsight-sdk[dev]"
  [[ -f .env ]] || cp .env.example .env
  ".venv/$BIN/python" -m app.seed
elif [[ "${1:-}" == "--reseed" ]]; then
  ".venv/$BIN/python" -m app.seed --reset
fi

cd "$ROOT/frontend"
[[ -d node_modules ]] || npm install

cleanup() { kill 0 2>/dev/null || true; }
trap cleanup EXIT INT TERM
(cd "$ROOT/backend" && ".venv/$BIN/python" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app) &
(cd "$ROOT/frontend" && npm run dev) &
echo "› API  http://127.0.0.1:8000/docs"
echo "› Web  http://127.0.0.1:3000   (demo: demo@llminsight.dev / Demo-Password-2026!)"
wait
