#!/bin/zsh
set -eu
cd "$(dirname "$0")"
export PATH="$PATH:/opt/homebrew/bin:/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS"
if [[ ! -x .venv/bin/python ]]; then
  python3 -m venv .venv
fi
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B test_server.py
.venv/bin/python credentials.py
codex mcp add icici-breeze -- "$PWD/.venv/bin/python" "$PWD/server.py"
