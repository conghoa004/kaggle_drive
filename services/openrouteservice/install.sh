#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [[ "${EUID}" -ne 0 ]]; then
    echo "Error: Please run this script as root (e.g. sudo bash install.sh)."
    exit 1
fi

ARCH="$(dpkg --print-architecture)"
JAVA25_HOME="/usr/lib/jvm/temurin-25-jdk-${ARCH}"

echo "[1/5] Installing base dependencies..."
apt-get update
apt-get install -y \
    git \
    curl \
    wget \
    unzip \
    ca-certificates \
    gnupg

echo "[2/5] Ensuring Temurin Java 25..."
if [[ ! -x "${JAVA25_HOME}/bin/java" ]]; then
    install -d -m 755 /etc/apt/keyrings
    wget -qO /etc/apt/keyrings/adoptium.asc \
        https://packages.adoptium.net/artifactory/api/gpg/key/public
    chmod 644 /etc/apt/keyrings/adoptium.asc

    VERSION_CODENAME="$(. /etc/os-release && echo "$VERSION_CODENAME")"
    echo "deb [signed-by=/etc/apt/keyrings/adoptium.asc] https://packages.adoptium.net/artifactory/deb ${VERSION_CODENAME} main" \
        > /etc/apt/sources.list.d/adoptium.list

    apt-get update
    apt-get install -y temurin-25-jdk
fi

export JAVA_HOME="$JAVA25_HOME"
export PATH="${JAVA_HOME}/bin:${PATH}"

java -version
javac -version

echo "[3/5] Preparing OpenRouteService v10.1.1 source & JAR..."
HAD_ORS_CONFIG=false
if [[ -f "ors-config.yml" ]]; then
    HAD_ORS_CONFIG=true
fi

if [[ ! -f "pom.xml" || ! -d "ors-api" ]]; then
    tmp_dir="$(mktemp -d)"
    trap 'rm -rf "$tmp_dir"' EXIT
    git clone -b v10.1.1 --depth 1 https://github.com/GIScience/openrouteservice.git "$tmp_dir/repo"
    if [[ "$HAD_ORS_CONFIG" == "true" ]]; then
        rm -f "$tmp_dir/repo/ors-config.yml"
    fi
    cp -a "$tmp_dir/repo/." ./
fi

if [[ ! -f "ors-api/target/ors.jar" ]]; then
    chmod +x mvnw
    ./mvnw clean package -DskipTests
fi

echo "[4/5] Preparing data directories, OSM PBF, and ors-config.yml..."
mkdir -p files graphs logs elevation_cache

wget -c \
    https://download.geofabrik.de/asia/vietnam-latest.osm.pbf \
    -O files/vietnam-latest.osm.pbf

if [[ "$HAD_ORS_CONFIG" == "false" ]]; then
    cat > ors-config.yml <<'EOF'
ors:
  engine:
    profile_default:
      build:
        source_file: ./files/vietnam-latest.osm.pbf

      service:
        maximum_snapping_radius: 2000

    profiles:
      driving-car:
        enabled: true

  endpoints:
    routing:
      enabled: true

    matrix:
      enabled: true
      maximum_search_radius: 2000

    isochrones:
      enabled: true
      maximum_locations: 10
      maximum_intervals: 3

server:
  port: 8082
  servlet:
    context-path: /ors

logging:
  file:
    name: ./logs/ors.log
EOF
fi

echo "[5/5] Starting OpenRouteService..."
exec bash "${SCRIPT_DIR}/start.sh"