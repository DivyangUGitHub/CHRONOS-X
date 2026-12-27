# Source me. stop_tree PID: end a process and its children. On Windows the venv launcher starts the
# real interpreter as a child, so killing only the launcher would leave the service running.
stop_tree() {
  if [ -r "/proc/$1/winpid" ]; then taskkill //T //F //PID "$(cat "/proc/$1/winpid")" >/dev/null 2>&1 || true
  else pkill -P "$1" 2>/dev/null || true; kill "$1" 2>/dev/null || true; fi
}
