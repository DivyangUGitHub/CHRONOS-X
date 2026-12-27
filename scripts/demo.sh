#!/usr/bin/env bash
# Headless §2 workflow against the running API (scripts/start first).
cd "$(dirname "$0")/.." && BIN=.venv/bin/chronos; [ -x "$BIN" ] || BIN=.venv/Scripts/chronos; exec "$BIN" demo "$@"
