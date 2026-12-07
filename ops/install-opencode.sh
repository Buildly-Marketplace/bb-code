#!/usr/bin/env bash
set -euo pipefail
# Keep the v1 adapter runtime separate from lildax / globally installed OpenCode.
agent_runtime="${BB_CODE_OPENCODE_PREFIX:-$HOME/.bb-code/opencode}"
npm install --prefix "$agent_runtime" --no-audit --no-fund opencode-ai@1.2.27
"$agent_runtime/node_modules/.bin/opencode" --version
