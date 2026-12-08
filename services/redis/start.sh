#!/usr/bin/env bash
set -Eeuo pipefail

REDIS_HOST="127.0.0.1"
REDIS_PORT=6379

REDIS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

REDIS_CONF="$REDIS_DIR/redis.conf"
REDIS_CREDENTIALS="$REDIS_DIR/redis.credentials"
REDIS_DATA_DIR="$REDIS_DIR/data"
REDIS_LOG="$REDIS_DIR/redis-server.log"
REDIS_PID="$REDIS_DIR/redis-server.pid"

log() {
    printf '[REDIS] %s\n' "$1"
}

error() {
    printf '[ERROR] %s\n' "$1" >&2
    exit 1
}

if [[ "$EUID" -ne 0 ]]; then
    error "Please run this script as root."
fi

if ! command -v redis-server >/dev/null 2>&1 || ! command -v redis-cli >/dev/null 2>&1; then
    error "Redis is not installed. Run install.sh first."
fi

if [[ ! -f "$REDIS_CONF" || ! -f "$REDIS_CREDENTIALS" ]]; then
    error "Redis configuration or credentials not found. Run install.sh first."
fi

# shellcheck disable=SC1090
source "$REDIS_CREDENTIALS"

if [[ -z "${REDIS_USER:-}" || -z "${REDIS_PASSWORD:-}" ]]; then
    error "Invalid Redis credentials file."
fi

if redis-cli \
    -h "$REDIS_HOST" \
    -p "$REDIS_PORT" \
    --user "$REDIS_USER" \
    --pass "$REDIS_PASSWORD" \
    --no-auth-warning \
    ping 2>/dev/null | grep -qx "PONG"; then
    log "Redis Server is already running."
    exit 0
fi

mkdir -p "$REDIS_DATA_DIR"
chmod 700 "$REDIS_DATA_DIR"

log "Starting Redis Server..."
redis-server "$REDIS_CONF"

log "Verifying Redis connection..."
REDIS_STATUS=""
for _ in $(seq 1 30); do
    if REDIS_STATUS="$(
        redis-cli \
            -h "$REDIS_HOST" \
            -p "$REDIS_PORT" \
            --user "$REDIS_USER" \
            --pass "$REDIS_PASSWORD" \
            --no-auth-warning \
            ping 2>/dev/null
    )" && [[ "$REDIS_STATUS" == "PONG" ]]; then
        break
    fi
    sleep 1
done

if [[ "$REDIS_STATUS" != "PONG" ]]; then
    tail -n 50 "$REDIS_LOG" 2>/dev/null || true
    error "Redis failed to start or authenticate."
fi

log "Redis Server is running (${REDIS_HOST}:${REDIS_PORT}, PID: $(cat "$REDIS_PID" 2>/dev/null || echo 'unknown'))."
