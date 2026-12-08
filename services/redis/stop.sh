#!/usr/bin/env bash
set -Eeuo pipefail

REDIS_HOST="127.0.0.1"
REDIS_PORT=6379

REDIS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

REDIS_CREDENTIALS="$REDIS_DIR/redis.credentials"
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

if [[ -f "$REDIS_CREDENTIALS" ]]; then
    # shellcheck disable=SC1090
    source "$REDIS_CREDENTIALS" || true
fi

pid=""
if [[ -f "$REDIS_PID" ]]; then
    pid="$(tr -d '[:space:]' < "$REDIS_PID" 2>/dev/null || true)"
    if [[ ! "$pid" =~ ^[0-9]+$ ]] || ! kill -0 "$pid" 2>/dev/null; then
        pid=""
        rm -f "$REDIS_PID"
    fi
fi

stopped_via_cli=false
if command -v redis-cli >/dev/null 2>&1; then
    if [[ -n "${REDIS_USER:-}" && -n "${REDIS_PASSWORD:-}" ]] && redis-cli \
        -h "$REDIS_HOST" \
        -p "$REDIS_PORT" \
        --user "$REDIS_USER" \
        --pass "$REDIS_PASSWORD" \
        --no-auth-warning \
        ping >/dev/null 2>&1; then
        log "Sending shutdown to Redis Server..."
        redis-cli \
            -h "$REDIS_HOST" \
            -p "$REDIS_PORT" \
            --user "$REDIS_USER" \
            --pass "$REDIS_PASSWORD" \
            --no-auth-warning \
            shutdown >/dev/null 2>&1 || true
        stopped_via_cli=true
    elif redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" ping >/dev/null 2>&1; then
        log "Sending shutdown to unauthenticated Redis instance..."
        redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" shutdown >/dev/null 2>&1 || true
        stopped_via_cli=true
    fi
fi

if [[ -z "$pid" && "$stopped_via_cli" == "false" ]]; then
    log "Redis Server is already stopped."
    exit 0
fi

if [[ -n "$pid" ]]; then
    for _ in {1..10}; do
        if ! kill -0 "$pid" 2>/dev/null; then
            break
        fi
        sleep 1
    done

    if kill -0 "$pid" 2>/dev/null; then
        log "Redis did not exit via shutdown; sending SIGTERM to PID $pid..."
        kill -TERM "$pid" 2>/dev/null || true
        for _ in {1..5}; do
            if ! kill -0 "$pid" 2>/dev/null; then
                break
            fi
            sleep 1
        done
    fi

    if kill -0 "$pid" 2>/dev/null; then
        log "Sending SIGKILL to PID $pid..."
        kill -KILL "$pid" 2>/dev/null || true
    fi
fi

rm -f "$REDIS_PID"
log "Redis Server stopped."
