
#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# Configuration
# ============================================================

REDIS_HOST="127.0.0.1"
REDIS_PORT=6379

REDIS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

REDIS_CONF="$REDIS_DIR/redis.conf"
REDIS_ACL_FILE="$REDIS_DIR/users.acl"
REDIS_CREDENTIALS="$REDIS_DIR/redis.credentials"

REDIS_DATA_DIR="$REDIS_DIR/data"
REDIS_LOG="$REDIS_DIR/redis-server.log"
REDIS_PID="$REDIS_DIR/redis-server.pid"

REDIS_USER="admin"

# ============================================================
# Helpers
# ============================================================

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

# ============================================================
# Install dependencies
# ============================================================

log "Updating package lists..."

apt-get update

log "Installing Redis Server and CLI..."

apt-get install -y \
    redis-server \
    redis-tools \
    openssl

# ============================================================
# Prepare directories
# ============================================================

log "Preparing Redis directories..."

mkdir -p "$REDIS_DIR"
mkdir -p "$REDIS_DATA_DIR"

chmod 700 "$REDIS_DIR"
chmod 700 "$REDIS_DATA_DIR"

# ============================================================
# Generate credentials
# ============================================================

log "Configuring Redis credentials..."

if [[ ! -f "$REDIS_CREDENTIALS" ]]; then

    REDIS_PASSWORD="$(openssl rand -hex 32)"

    printf 'REDIS_USER=%s\nREDIS_PASSWORD=%s\n' \
        "$REDIS_USER" \
        "$REDIS_PASSWORD" \
        > "$REDIS_CREDENTIALS"

    chmod 600 "$REDIS_CREDENTIALS"

else

    source "$REDIS_CREDENTIALS"

fi

source "$REDIS_CREDENTIALS"

if [[ -z "${REDIS_USER:-}" || -z "${REDIS_PASSWORD:-}" ]]; then
    error "Invalid Redis credentials file."
fi

chmod 600 "$REDIS_CREDENTIALS"

# ============================================================
# Configure Redis ACL
# ============================================================

log "Generating Redis ACL configuration..."

cat > "$REDIS_ACL_FILE" <<EOF
user default off
user $REDIS_USER on >$REDIS_PASSWORD ~* &* +@all
EOF

chmod 600 "$REDIS_ACL_FILE"

# ============================================================
# Configure Redis Server
# ============================================================

log "Configuring Redis Server..."

cat > "$REDIS_CONF" <<EOF
bind $REDIS_HOST
protected-mode yes
port $REDIS_PORT

daemonize yes
supervised no

pidfile $REDIS_PID
logfile $REDIS_LOG

dir $REDIS_DATA_DIR

dbfilename dump.rdb

appendonly yes
appendfilename appendonly.aof
appendfsync everysec

aclfile $REDIS_ACL_FILE

databases 16
EOF

chmod 600 "$REDIS_CONF"

# ============================================================
# Stop existing Redis if necessary
# ============================================================

log "Checking existing Redis process..."

if redis-cli \
    -h "$REDIS_HOST" \
    -p "$REDIS_PORT" \
    --user "$REDIS_USER" \
    --pass "$REDIS_PASSWORD" \
    ping >/dev/null 2>&1; then

    log "Stopping existing Redis to apply configuration..."

    redis-cli \
        -h "$REDIS_HOST" \
        -p "$REDIS_PORT" \
        --user "$REDIS_USER" \
        --pass "$REDIS_PASSWORD" \
        shutdown nosave || true

    sleep 1

elif redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" ping >/dev/null 2>&1; then

    log "Existing Redis instance detected. Stopping it..."

    redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" shutdown nosave || true

    sleep 1

fi

# ============================================================
# Start Redis Server
# ============================================================

log "Starting Redis Server..."

redis-server "$REDIS_CONF"

# ============================================================
# Verify Redis
# ============================================================

log "Verifying Redis connection..."

REDIS_STATUS=""

for i in $(seq 1 30); do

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

# ============================================================
# Installation Summary
# ============================================================

echo
echo "============================================================"
echo "             REDIS INSTALLATION COMPLETED"
echo "============================================================"
echo
echo "Redis Server:"
echo "  Host: $REDIS_HOST"
echo "  Port: $REDIS_PORT"
echo "  Status: $REDIS_STATUS"
echo
echo "Authentication:"
echo "  Username: $REDIS_USER"
echo "  Password: $REDIS_PASSWORD"
echo
echo "Configuration:"
echo "  Redis: $REDIS_CONF"
echo "  ACL: $REDIS_ACL_FILE"
echo "  Credentials: $REDIS_CREDENTIALS"
echo "  Data: $REDIS_DATA_DIR"
echo "  PID: $REDIS_PID"
echo "  Log: $REDIS_LOG"
echo
echo "Versions:"
echo "  $(redis-server --version)"
echo "  $(redis-cli --version)"
echo
echo "Commands:"
echo "  redis-cli --user $REDIS_USER --askpass"
echo "  redis-cli --user $REDIS_USER --pass '<password>' PING"
echo "  redis-cli --user $REDIS_USER --pass '<password>' INFO"
echo
echo "============================================================"