#!/usr/bin/env bash
# Run Field Compass for verification: its own database, Redis, worker, API and
# web app, with stand-ins for Kobo and the AI, and the website. No Docker, no .env, no real
# account; nothing it does reaches the ports or data of `docker compose up`.
#
#   stack.sh up        Start everything, or bring what is running in line with
#                      the code on disk (dependencies, migrations, API, worker).
#   stack.sh status    What is running, and whether it runs the code on disk.
#   stack.sh logs [api|worker|web|site|mock|redis|postgres] [lines]
#   stack.sh psql ...  psql on its database.
#   stack.sh reset     Stop, delete the database, and `up` again.
#   stack.sh down      Stop everything; the data stays for the next `up`.
#
# VERIFY_SLOT=1 (to 9) runs a second stack beside the first, e.g. main in
# another worktree, to compare before and after.
# VERIFY_AI=off runs it as a server without an AI key.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../../.." && pwd)"
SLOT="${VERIFY_SLOT:-0}"
STATE="${VERIFY_HOME:-/tmp/field-compass-verify}/$SLOT"
LOGS="$STATE/logs"
VENV="$STATE/venv"
PY="$VENV/bin/python"
WEB_PORT=$((3100 + SLOT)) API_PORT=$((8100 + SLOT)) MOCK_PORT=$((8760 + SLOT))
REDIS_PORT=$((6390 + SLOT)) PG_PORT=$((55440 + SLOT)) SITE_PORT=$((3200 + SLOT))
APP="http://localhost:$WEB_PORT" API="http://localhost:$API_PORT" MOCK="http://127.0.0.1:$MOCK_PORT"
SITE="http://localhost:$SITE_PORT"
DB="postgresql://postgres@127.0.0.1:$PG_PORT/field_compass"

say() { echo "verify: $*"; }
die() { echo "verify: $*" >&2; exit 1; }

# --- The environment -----------------------------------------------------------

# The backend reads .env files itself (settings.py), but never over a variable
# that is already set. So every variable they or this shell could supply is
# blanked first: a real Kobo, OpenAI, SMTP or Sentry key must not reach a
# stack that sends made-up data around.
set_environment() {
  local name file
  for file in "$ROOT/.env.example" "$ROOT/.env" "$ROOT/backend/.env"; do
    [ -f "$file" ] || continue
    for name in $(grep -oE '^(# ?)?(export )?[A-Z][A-Z0-9_]+=' "$file" | sed -E 's/^(# ?)?(export )?//; s/=$//' | sort -u); do
      export "$name="
    done
  done
  for name in $("$PY" -c 'import re, sys; print(*{n.upper() for n in re.findall(r"^    ([a-z_]+): ", open(sys.argv[1]).read(), re.M)})' "$ROOT/backend/settings.py"); do
    export "$name="
  done

  # Kept between runs: a new ENCRYPTION_KEY could not read the stored Kobo key.
  if [ ! -f "$STATE/keys" ]; then
    (
      umask 077
      echo "JWT_SECRET_KEY=$("$PY" -c 'import secrets; print(secrets.token_hex(32))')"
      echo "ENCRYPTION_KEY=$("$PY" -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
    ) > "$STATE/keys"
  fi
  set -a
  # shellcheck disable=SC1091
  . "$STATE/keys"
  ENVIRONMENT=development LOG_LEVEL=INFO
  DATABASE_URL="$DB"
  CELERY_BROKER_URL="redis://127.0.0.1:$REDIS_PORT/0"
  CORS_ORIGINS="$APP" APP_URL="$APP" API_URL="$API"
  AUDIT_DIR="$STATE/audits"
  # As in production; development leaves them off, and a new survey stays empty.
  AUTO_UPDATES_ENABLED=true
  KOBO_ALLOW_PRIVATE_SERVERS=true AI_ALLOW_PRIVATE_ENDPOINTS=true
  # As behind production's proxy: seed.py and browser.cjs give each person an address.
  TRUST_PROXY_HEADERS=true
  USAGE_ADMIN_EMAILS=admin@example.org
  # Longer than production's two hours, so a session outlives a long verification.
  JWT_EXPIRE_MINUTES=1440
  VITE_API_URL="$API"
  if [ "${VERIFY_AI:-on}" != off ]; then
    OPENAI_API_KEY=mock-key OPENAI_BASE_URL="$MOCK/v1" OPENAI_MODEL=mock-model
    # The monthly allowance per person would run out after a few verifications.
    AI_ALLOWANCE_RULE_REQUESTS_PER_USER_MONTH=100000 AI_ALLOWANCE_CHECKS_PER_USER_MONTH=100000
    AI_ALLOWANCE_TRANSLATIONS_PER_USER_MONTH=100000 TRANSCRIPTION_ALLOWANCE_MINUTES_PER_USER_MONTH=100000
  fi
  NO_PROXY="localhost,127.0.0.1" no_proxy="localhost,127.0.0.1"
  PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
  set +a
}

# --- Processes -----------------------------------------------------------------

marker() {
  case "$1" in
    mock) echo mock_services.py ;; redis) echo redis-server ;; worker) echo services.job_queue ;;
    api) echo main:app ;; web) echo vite ;; site) echo site.py ;;
  esac
}

# The process's pid, if it is still the one we started (a pid can be reused).
pid_of() {
  local pid
  pid="$(cat "$STATE/$1.pid" 2>/dev/null)" || return 1
  [ -n "$pid" ] || return 1
  case "$(ps -o command= -p "$pid" 2>/dev/null)" in *"$(marker "$1")"*) echo "$pid" ;; *) return 1 ;; esac
}

running() { pid_of "$1" > /dev/null; }

# start NAME DIR COMMAND...: in a session of its own, so it outlives this shell
# and stops with its children.
start() {
  local name="$1" dir="$2"
  shift 2
  (
    cd "$dir"
    exec "$PY" -c 'import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' "$@"
  ) > "$LOGS/$name.log" 2>&1 < /dev/null &
  echo $! > "$STATE/$name.pid"
}

stop() {
  local name="${1:?}" pid
  if pid="$(pid_of "$name")"; then
    kill -TERM -- "-$pid" 2>/dev/null || true
    for _ in $(seq 100); do running "$name" || break; sleep 0.1; done
    kill -KILL -- "-$pid" 2>/dev/null || true
  fi
  rm -f "${STATE:?}/$name.pid"
}

wait_for() { # NAME URL
  for _ in $(seq 120); do
    if curl -fs --noproxy '*' -o /dev/null --max-time 3 "$2"; then return 0; fi
    running "$1" || break
    sleep 0.5
  done
  tail -30 "$LOGS/$1.log" >&2
  die "$1 did not start; the end of $LOGS/$1.log is above"
}

need_port() { # PORT WHAT
  "$PY" -c 'import socket, sys; s = socket.socket(); sys.exit(s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0)' "$1" ||
    die "port $1 ($2) is taken by something else; VERIFY_SLOT=1 uses other ports"
}

# --- Postgres --------------------------------------------------------------------

pg_bin() {
  local dir
  for dir in "$(pg_config --bindir 2>/dev/null || true)" /usr/lib/postgresql/*/bin \
    /opt/homebrew/opt/postgresql*/bin /usr/local/opt/postgresql*/bin; do
    if [ -x "$dir/initdb" ]; then
      echo "$dir"
      return
    fi
  done
  die "PostgreSQL is not installed (no initdb found). Debian, Ubuntu: apt-get install postgresql. macOS: brew install postgresql@16"
}

# Postgres refuses to run as root, which is who a cloud container makes us.
as_pg() { if [ "$(id -u)" = 0 ]; then (cd / && runuser -u postgres -- "$@"); else "$@"; fi; }

pg_running() {
  [ -d "$STATE/pg/data" ] && as_pg "$(pg_bin)/pg_ctl" -D "$STATE/pg/data" status > /dev/null 2>&1
}

start_postgres() {
  if pg_running; then return; fi
  local bin
  bin="$(pg_bin)"
  need_port "$PG_PORT" postgres
  if [ ! -d "$STATE/pg/data" ]; then
    mkdir -p "$STATE/pg"
    if [ "$(id -u)" = 0 ]; then chown postgres "$STATE/pg"; fi
    # UTF8 whatever the machine's locale: a SQL_ASCII database refuses the
    # characters in the suggested checks' names, and saving them fails.
    as_pg "$bin/initdb" -D "$STATE/pg/data" -U postgres --auth=trust --encoding=UTF8 --locale=C > "$LOGS/initdb.log" 2>&1 ||
      { cat "$LOGS/initdb.log" >&2; die "initdb failed"; }
  fi
  as_pg "$bin/pg_ctl" -D "$STATE/pg/data" -w -l "$STATE/pg/postgres.log" \
    -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories= -c fsync=off" start > /dev/null ||
    die "Postgres did not start: see $STATE/pg/postgres.log"
}

# As a deploy does it: schema.sql builds a new database, and alembic brings any
# database to the newest revision.
migrate() {
  local psql
  psql="$(pg_bin)/psql"
  if ! "$psql" "$DB" -qc 'select 1' > /dev/null 2>&1; then
    "$psql" "${DB%/*}/postgres" -qc 'create database field_compass'
    "$psql" "$DB" -q -v ON_ERROR_STOP=1 -f "$ROOT/backend/database/schema.sql" > "$LOGS/schema.log" 2>&1 ||
      { cat "$LOGS/schema.log" >&2; die "schema.sql failed"; }
  fi
  (cd "$ROOT/backend" && "$VENV/bin/alembic" upgrade head) > "$LOGS/migrate.log" 2>&1 && return
  tail -15 "$LOGS/migrate.log" >&2
  if grep -q "Can't locate revision" "$LOGS/migrate.log"; then
    die "this database has a migration from another branch: run 'stack.sh reset'"
  fi
  die "the migrations failed; the whole log is $LOGS/migrate.log"
}

# --- Commands ----------------------------------------------------------------------

sha() { "$PY" -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())'; }

# What the stand-in for Kobo and the AI has loaded.
mock_code() { cat "$ROOT"/docs/ui-ux-review/fixtures/*.py | sha; }

# What the API and worker have loaded: they don't reload by themselves.
backend_code() {
  (
    cd "$ROOT/backend"
    find . \( -name venv -o -name __pycache__ -o -name tests -o -name '.*_cache' \) -prune -o \
      -type f \( -name '*.py' -o -name '*.md' -o -name '*.json' -o -name '*.sql' -o -name requirements.txt \) -print |
      LC_ALL=C sort | tr '\n' '\0' | xargs -0 cat
    cat "$STATE/ai" "$HERE/stack.sh" # this file sets their environment
  ) | sha
}

install() {
  if [ ! -x "$PY" ] || ! cmp -s "$ROOT/backend/requirements.txt" "$VENV/requirements.txt"; then
    say "installing the backend's packages"
    # Python 3.11, as in production (backend/Dockerfile).
    if command -v uv > /dev/null; then
      [ -x "$PY" ] || uv venv -q -p 3.11 "$VENV"
      VIRTUAL_ENV="$VENV" uv pip install -q -r "$ROOT/backend/requirements.txt"
    else
      [ -x "$PY" ] || "$(command -v python3.11 || echo python3)" -m venv "$VENV"
      "$VENV/bin/pip" install -q -r "$ROOT/backend/requirements.txt"
    fi
    cp "$ROOT/backend/requirements.txt" "$VENV/requirements.txt"
  fi
  local installed="$ROOT/node_modules/.package-lock.json"
  if [ ! -f "$installed" ] || [ "$ROOT/package-lock.json" -nt "$installed" ]; then
    say "installing the web app's packages"
    stop web
    (cd "$ROOT" && npm ci --no-audit --no-fund --loglevel=error)
    touch "$installed"
  fi
}

up() {
  command -v redis-server > /dev/null ||
    die "redis-server is not installed. Debian, Ubuntu: apt-get install redis-server. macOS: brew install redis"
  pg_bin > /dev/null
  mkdir -p "$LOGS"
  # Started from another checkout, it would go on serving that one's code.
  if [ "$(cat "$STATE/checkout" 2>/dev/null)" != "$ROOT" ]; then down; fi
  echo "$ROOT" > "$STATE/checkout"
  install
  echo "${VERIFY_AI:-on}" > "$STATE/ai"
  set_environment
  start_postgres
  if ! running redis; then
    need_port "$REDIS_PORT" redis
    start redis "$STATE" redis-server --port "$REDIS_PORT" --bind 127.0.0.1 --save ''
  fi
  local mock_now
  mock_now="$(mock_code)"
  if ! running mock || [ "$(cat "$STATE/mock-code" 2>/dev/null)" != "$mock_now" ]; then
    stop mock
    need_port "$MOCK_PORT" "the stand-in for Kobo and the AI"
    MOCK_PORT="$MOCK_PORT" start mock "$ROOT" "$PY" docs/ui-ux-review/fixtures/mock_services.py
    echo "$mock_now" > "$STATE/mock-code"
  fi

  if ! running web; then
    need_port "$WEB_PORT" "the web app"
    start web "$ROOT" node node_modules/vite/bin/vite.js --port "$WEB_PORT" --strictPort --host 127.0.0.1
  fi
  if ! running site; then
    need_port "$SITE_PORT" "the website"
    start site "$ROOT" "$PY" "$HERE/site.py" "$ROOT/site" "$SITE_PORT"
  fi

  local code queues
  code="$(backend_code)"
  if ! running api || ! running worker || [ "$(cat "$STATE/backend-code" 2>/dev/null)" != "$code" ]; then
    stop api
    stop worker
    migrate
    need_port "$API_PORT" "the API"
    start api "$ROOT/backend" "$VENV/bin/uvicorn" main:app --host 127.0.0.1 --port "$API_PORT"
    # The queues docker-compose.yml names, so one forgotten there shows here.
    queues="$(sed -n 's/.*celery_app worker.* -Q \([a-z_,]*\).*/\1/p' "$ROOT/docker-compose.yml")"
    [ -n "$queues" ] || die "no worker queues found in docker-compose.yml"
    start worker "$ROOT/backend" "$VENV/bin/celery" -A services.job_queue.celery_app worker \
      --loglevel=INFO -Q "$queues" --concurrency=2 -B -s "$STATE/celerybeat-schedule"
    wait_for api "$API/health"
    for _ in $(seq 60); do
      if grep -q ' ready\.$' "$LOGS/worker.log" || ! running worker; then break; fi
      sleep 0.5
    done
    grep -q ' ready\.$' "$LOGS/worker.log" || { tail -30 "$LOGS/worker.log" >&2; die "the worker did not start"; }
    echo "$code" > "$STATE/backend-code"
  fi
  wait_for mock "$MOCK/api/v2/assets/"
  wait_for site "$SITE/"
  wait_for web "http://127.0.0.1:$WEB_PORT/"

  PYTHONPATH="$ROOT/backend" "$PY" "$HERE/seed.py" "$API" "$APP" "$MOCK" "$SITE" "$STATE/seed.json"
}

status() {
  local name ok=0
  for name in redis mock api worker web site; do
    if running "$name"; then echo "$name: running"; else echo "$name: stopped"; ok=1; fi
  done
  if pg_running; then echo "postgres: running"; else echo "postgres: stopped"; ok=1; fi
  if [ "$(cat "$STATE/checkout" 2>/dev/null)" != "$ROOT" ]; then
    echo "It runs another checkout, $(cat "$STATE/checkout" 2>/dev/null): run 'stack.sh up' to run this one, or set VERIFY_SLOT."
    ok=1
  elif [ "$ok" = 0 ] && { [ "$(cat "$STATE/backend-code" 2>/dev/null)" != "$(backend_code)" ] ||
    [ "$(cat "$STATE/mock-code" 2>/dev/null)" != "$(mock_code)" ]; }; then
    echo "The code changed since the API, the worker or the stand-in for Kobo started: run 'stack.sh up'."
    ok=1
  fi
  return "$ok"
}

down() {
  local name
  for name in site web api worker mock redis; do stop "$name"; done
  if pg_running; then as_pg "$(pg_bin)/pg_ctl" -D "$STATE/pg/data" -m fast stop > /dev/null; fi
}

case "${1:-}" in
  up) up ;;
  status) status ;;
  logs)
    file="$LOGS/${2:-api}.log"
    if [ "${2:-}" = postgres ]; then file="$STATE/pg/postgres.log"; fi
    tail -n "${3:-60}" "$file"
    ;;
  psql) shift && "$(pg_bin)/psql" "$DB" "$@" ;;
  reset)
    down
    rm -rf "${STATE:?}/pg" "${STATE:?}/audits"
    rm -f "${STATE:?}/seed.json" "${STATE:?}/backend-code"
    up
    ;;
  down) down ;;
  *)
    sed -n '2,/^set -euo/p' "$0" | sed -e '$d' -e 's/^# \{0,1\}//'
    exit 2
    ;;
esac
