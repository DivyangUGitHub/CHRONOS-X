#!/usr/bin/env bash
# Restores the newest backup into a disposable database and reproduces a forecast.
cd "$(dirname "$0")/.." && BIN=.venv/bin/chronos; [ -x "$BIN" ] || BIN=.venv/Scripts/chronos; exec "$BIN" restore-test "$@"
