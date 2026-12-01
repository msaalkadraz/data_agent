#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -x "$SCRIPT_DIR/.venv/bin/data_agent" ]; then
  exec "$SCRIPT_DIR/install_macos.command"
fi
exec "$SCRIPT_DIR/.venv/bin/data_agent" "$@"
