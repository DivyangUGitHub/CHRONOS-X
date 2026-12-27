#!/usr/bin/env bash
# Dumps PostgreSQL, artifacts and audit checkpoints to data/backups. Pass --keep N to prune.
cd "$(dirname "$0")/.." && BIN=.venv/bin/chronos; [ -x "$BIN" ] || BIN=.venv/Scripts/chronos; exec "$BIN" backup "$@"
