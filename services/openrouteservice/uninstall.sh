#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: Please run this script as root (e.g. sudo bash uninstall.sh)."
    exit 1
fi

echo "[1/3] Stopping OpenRouteService..."
if [[ -f "${SCRIPT_DIR}/stop.sh" ]]; then
    bash "${SCRIPT_DIR}/stop.sh" || true
fi

echo "[2/3] Removing OpenRouteService source, build artifacts, data, and configs..."
find "$SCRIPT_DIR" -mindepth 1 -maxdepth 1 \
    ! -name 'install.sh' \
    ! -name 'start.sh' \
    ! -name 'stop.sh' \
    ! -name 'uninstall.sh' \
    -exec rm -rf -- {} +

echo "[3/3] Removing Temurin Java 25 and Adoptium apt repository..."
if dpkg -s temurin-25-jdk >/dev/null 2>&1; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get purge -y temurin-25-jdk || true
    apt-get autoremove -y --purge || true
fi
rm -f /etc/apt/sources.list.d/adoptium.list /etc/apt/keyrings/adoptium.asc

echo "OpenRouteService uninstallation completed."
