#!/usr/bin/env bash
set -Eeuo pipefail

REDIS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

REDIS_CONF="$REDIS_DIR/redis.conf"
REDIS_ACL_FILE="$REDIS_DIR/users.acl"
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

export DEBIAN_FRONTEND=noninteractive

log "[1/3] Stopping Redis Server..."
if [[ -f "$REDIS_DIR/stop.sh" ]]; then
    bash "$REDIS_DIR/stop.sh" || true
fi

if [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1; then
    systemctl stop redis-server >/dev/null 2>&1 || true
elif command -v service >/dev/null 2>&1; then
    service redis-server stop >/dev/null 2>&1 || true
fi

log "[2/3] Removing Redis packages..."
if command -v apt-get >/dev/null 2>&1; then
    apt-get purge -y redis-server redis-tools || true
    apt-get autoremove -y --purge || true
fi

log "[3/3] Removing local Redis configuration, credentials, logs, and data..."
rm -f "$REDIS_CONF" "$REDIS_ACL_FILE" "$REDIS_CREDENTIALS" "$REDIS_LOG" "$REDIS_PID"
rm -rf "$REDIS_DATA_DIR"

log "Redis uninstallation completed."
