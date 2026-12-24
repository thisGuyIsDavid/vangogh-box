#!/usr/bin/env bash
set -euo pipefail

SESSION="vangogh"
REPO_DIR="/home/pi/vangogh-box"
PI_DIR="${REPO_DIR}/pi"
VENV_PY="${REPO_DIR}/venv/bin/python"
ENV_FILE="/etc/vangogh-box/env"
LOG_FILE="/tmp/vangogh-tmux.log"
API_PORT="${VANGOGH_API_PORT:-8787}"

usage() {
  cat <<EOF
Usage: $(basename "$0") [start|restart|attach|stop|status|logs]

  start    Cleanly stop existing instances, start detached root tmux session, attach
  restart  Same as start
  attach   Attach to the running tmux session
  stop     Stop systemd unit, stray app.py processes, and tmux session
  status   Show systemd state, tmux session, and port ${API_PORT} listener
  logs     Tail ${LOG_FILE}
EOF
}

stop_existing() {
  if systemctl is-active --quiet vangogh-box.service 2>/dev/null; then
    echo "Stopping vangogh-box.service..."
    sudo systemctl stop vangogh-box.service
  fi

  if sudo tmux has-session -t "$SESSION" 2>/dev/null; then
    echo "Killing existing tmux session '$SESSION'..."
    sudo tmux kill-session -t "$SESSION"
  fi

  if sudo pgrep -f "${PI_DIR}/app.py" >/dev/null 2>&1; then
    echo "Stopping leftover app.py processes..."
    sudo pkill -f "${PI_DIR}/app.py" || true
    sleep 0.5
  fi

  # Wait briefly for SO_REUSEADDR / port release
  for _ in 1 2 3 4 5 6; do
    if ! sudo ss -tulpn 2>/dev/null | grep -q ":${API_PORT} "; then
      break
    fi
    sleep 0.5
  done
}

start_session() {
  stop_existing

  sudo mkdir -p /etc/vangogh-box
  sudo touch "$LOG_FILE"
  sudo chmod 666 "$LOG_FILE"

  # Build a single quoted command for the root tmux pane so env vars load cleanly.
  local inner_cmd
  inner_cmd=$(cat <<EOF
set -a
[ -f "${ENV_FILE}" ] && . "${ENV_FILE}"
set +a
export PYTHONPATH="${PI_DIR}"
export TERM="xterm-256color"
export VANGOGH_API_HOST="\${VANGOGH_API_HOST:-0.0.0.0}"
export VANGOGH_API_PORT="${API_PORT}"
export VANGOGH_PIXEL_COUNT="\${VANGOGH_PIXEL_COUNT:-8}"
export VANGOGH_PIXEL_PIN="\${VANGOGH_PIXEL_PIN:-18}"
export VANGOGH_HALL_PIN="\${VANGOGH_HALL_PIN:-27}"
cd "${PI_DIR}"
exec "${VENV_PY}" "${PI_DIR}/app.py" 2>&1 | tee -a "${LOG_FILE}"
EOF
)

  sudo tmux new-session -d -s "$SESSION" "bash -lc $(printf '%q' "$inner_cmd")"
  sleep 1

  if ! sudo tmux has-session -t "$SESSION" 2>/dev/null; then
    echo "Session exited immediately. Last log lines:" >&2
    sudo tail -n 40 "$LOG_FILE" >&2 || true
    exit 1
  fi

  sudo tmux attach -t "$SESSION"
}

cmd="${1:-start}"
case "$cmd" in
  start|restart)
    start_session
    ;;
  attach)
    sudo tmux attach -t "$SESSION"
    ;;
  stop)
    stop_existing
    echo "Stopped."
    ;;
  status)
    echo "systemd: $(systemctl is-active vangogh-box.service 2>/dev/null || true)"
    sudo tmux ls 2>&1 || true
    sudo ss -tulpn 2>/dev/null | grep ":${API_PORT} " || echo "Port ${API_PORT}: free"
    ;;
  logs)
    sudo tail -n 80 -f "$LOG_FILE"
    ;;
  *)
    usage
    exit 1
    ;;
esac
