#!/usr/bin/env bash
# Compatibility entry point. Site builds use saved inputs, even if FPL is offline.
set -euo pipefail
exec python3 "$(dirname "$0")/collect.py" "$@"
