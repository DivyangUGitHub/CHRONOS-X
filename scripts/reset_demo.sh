#!/usr/bin/env bash
# Rebuilds the disposable SYNTHETIC demo workspaces. Refuses to run when any real workspace exists.
exec "$(dirname "$0")/seed.sh" --reset "$@"
