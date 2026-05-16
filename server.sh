#!/usr/bin/env bash
# local_restart_celery.sh — restart Celery locally; start Redis if needed

set -euo pipefail

# -------- EDIT THESE --------
PROJECT_ROOT="/home/aalian/Desktop/introact_backend"     # folder with manage.py
DJANGO_MODULE="introact_backend"                         # your project module (has settings.py)
PY_BIN="$PROJECT_ROOT/venv/bin/python"                   # venv Python
REDIS_URL="${CELERY_BROKER_URL:-redis://127.0.0.1:6379/0}"

# Celery worker knobs
CELERY_QUEUES="celery"               # or "sched,celery" if you route tasks
CELERY_CONCURRENCY="2"
CELERY_MAX_TASKS_PER_CHILD="200"
CELERY_LOGLEVEL="INFO"

# Files
RUN_DIR="$PROJECT_ROOT/run"
LOG_DIR="$PROJECT_ROOT/logs"
PIDFILE="$RUN_DIR/celery.worker.pid"
LOGFILE="$LOG_DIR/celery_worker.log"

# -------- no edits below --------
mkdir -p "$RUN_DIR" "$LOG_DIR"

info() { printf "\033[1;34m[INFO]\033[0m %s\n" "$*"; }
warn() { printf "\033[1;33m[WARN]\033[0m %s\n" "$*"; }
err()  { printf "\033[1;31m[ERR ]\033[0m %s\n" "$*\n" >&2; }

need_bin() { command -v "$1" >/dev/null 2>&1 || { err "missing: $1"; exit 1; }; }

redis_up() {
  command -v redis-cli >/dev/null 2>&1 && redis-cli -u "$REDIS_URL" ping >/dev/null 2>&1
}

start_redis() {
  if redis_up; then
    info "Redis already running ($REDIS_URL)."
    return 0
  fi
  if ! command -v redis-server >/dev/null 2>&1; then
    err "redis-server not found. install Redis or set CELERY_BROKER_URL to your broker."
    exit 1
  fi
  info "Starting Redis locally (daemonize yes)…"
  redis-server --daemonize yes >/dev/null 2>&1 || true
  sleep 1
  if redis_up; then
    info "Redis is up."
  else
    warn "Redis started, but ping to $REDIS_URL failed."
  fi
}

celery_pids() {
  # prefer PIDFILE, fallback to process scan
  if [[ -f "$PIDFILE" ]]; then
    cat "$PIDFILE"
  else
    pgrep -f "celery.*-A $DJANGO_MODULE worker" || true
  fi
}

stop_celery() {
  local pids
  pids=$(celery_pids || true)
  [[ -z "${pids:-}" ]] && { info "No Celery worker to stop."; return 0; }

  for pid in $pids; do
    if kill -0 "$pid" 2>/dev/null; then
      info "Stopping Celery pid=$pid ..."
      kill "$pid" 2>/dev/null || true

      # wait up to 15s for graceful stop
      for i in {1..15}; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 1
      done

      if kill -0 "$pid" 2>/dev/null; then
        warn "Force killing Celery pid=$pid ..."
        kill -9 "$pid" 2>/dev/null || true
      fi
    fi
  done
  rm -f "$PIDFILE"
  info "Celery stopped."
}

start_celery() {
  need_bin "$PY_BIN"
  export DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-$DJANGO_MODULE.settings}"
  export CELERY_BROKER_URL="${CELERY_BROKER_URL:-$REDIS_URL}"
  export CELERY_RESULT_BACKEND="${CELERY_RESULT_BACKEND:-redis://127.0.0.1:6379/1}"
  CELERY_QUEUES="sched,celery"
  info "Starting Celery worker (queues: $CELERY_QUEUES)…"
  cd "$PROJECT_ROOT"
  nohup "$PY_BIN" -m celery -A "$DJANGO_MODULE" worker \
    -l "$CELERY_LOGLEVEL" \
    -Q "$CELERY_QUEUES" \
    --concurrency="$CELERY_CONCURRENCY" \
    --max-tasks-per-child="$CELERY_MAX_TASKS_PER_CHILD" \
    --pidfile "$PIDFILE" \
    >> "$LOGFILE" 2>&1 &

  sleep 1
  local pids
  pids=$(celery_pids || true)
  if [[ -n "${pids:-}" ]]; then
    info "Celery started (pid: $pids). Logs → $LOGFILE"
  else
    err "Celery failed to start. See $LOGFILE"
    exit 1
  fi
}

main() {
  start_redis
  stop_celery
  start_celery
}

main "$@"
