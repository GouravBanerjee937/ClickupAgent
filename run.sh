#!/bin/bash
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
  ./.venv/bin/pip install -q -r requirements.txt
fi

if [ -z "$CLICKUP_TOKEN" ]; then
  echo "ERROR: export CLICKUP_TOKEN=pk_... first (rotate the leaked one!)"
  exit 1
fi

export CLICKUP_TEAM_ID="${CLICKUP_TEAM_ID:-90161467691}"
./.venv/bin/python app.py
