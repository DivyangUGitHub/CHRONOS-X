#!/usr/bin/env bash
# Trains and registers a candidate as a durable job on the running API (scripts/start first).
cd "$(dirname "$0")/.." && BIN=.venv/bin/chronos; [ -x "$BIN" ] || BIN=.venv/Scripts/chronos; exec "$BIN" train "$@"
