#!/usr/bin/env bash
# Seeds SYNTHETIC demo tenants. Refuses to touch non-simulation tenants. Pass --reset to rebuild the demo.
cd "$(dirname "$0")/.." && BIN=.venv/bin/chronos; [ -x "$BIN" ] || BIN=.venv/Scripts/chronos; exec "$BIN" seed "$@"
