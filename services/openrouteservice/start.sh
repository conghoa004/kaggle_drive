#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ ! -f "ors-api/target/ors.jar" ]]; then
    echo "Error: ors-api/target/ors.jar not found. Run install.sh first."
    exit 1
fi

if [[ ! -f "ors-config.yml" ]]; then
    echo "Error: ors-config.yml not found. Run install.sh first."
    exit 1
fi

if command -v dpkg >/dev/null 2>&1; then
    JAVA25_HOME="/usr/lib/jvm/temurin-25-jdk-$(dpkg --print-architecture)"
    if [[ -x "${JAVA25_HOME}/bin/java" ]]; then
        export JAVA_HOME="$JAVA25_HOME"
        export PATH="${JAVA_HOME}/bin:${PATH}"
    fi
fi

if [[ -z "${ORS_XMX:-}" ]]; then
    mem_kb="$(awk '/MemTotal/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)"
    mem_gb="$((mem_kb / 1024 / 1024))"
    if (( mem_gb >= 16 )); then
        ORS_XMX="12g"
    elif (( mem_gb >= 8 )); then
        ORS_XMX="$((mem_gb - 2))g"
    else
        ORS_XMX="4g"
    fi
fi

ORS_XMS="${ORS_XMS:-2g}"

echo "Starting OpenRouteService (Xms=${ORS_XMS}, Xmx=${ORS_XMX})..."
echo "Health endpoint: http://127.0.0.1:8082/ors/v2/health"

echo "$$" > "${SCRIPT_DIR}/ors.pid"

exec java \
    "-Xms${ORS_XMS}" \
    "-Xmx${ORS_XMX}" \
    -jar ors-api/target/ors.jar
