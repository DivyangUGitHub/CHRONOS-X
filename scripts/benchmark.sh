#!/usr/bin/env bash
# Locked-protocol benchmark and drift replay. smoke takes a few minutes, local takes hours on a CPU.
set -euo pipefail
cd "$(dirname "$0")/.."
BIN=.venv/bin/chronos; [ -x "$BIN" ] || BIN=.venv/Scripts/chronos
PROFILE=smoke; [ "${1:-}" = --profile ] && PROFILE="$2"
[ "$PROFILE" = smoke ] && PROFILE=benchmark-smoke
"$BIN" benchmark --profile "$PROFILE"
"$BIN" drift-replay --profile "$PROFILE"
