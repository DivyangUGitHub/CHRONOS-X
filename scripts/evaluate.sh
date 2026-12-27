#!/usr/bin/env bash
# Rolling-origin backtest as a durable job on the running API (scripts/start first).
cd "$(dirname "$0")/.." && BIN=.venv/bin/chronos; [ -x "$BIN" ] || BIN=.venv/Scripts/chronos; exec "$BIN" evaluate "$@"
