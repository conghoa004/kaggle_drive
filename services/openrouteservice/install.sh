#!/usr/bin/env bash
set -euo pipefail

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
git clone -b v10.1.1 --depth 1 https://github.com/GIScience/openrouteservice.git "$tmp_dir/repo"
cp -a "$tmp_dir/repo/." ./

# Install dependencies
apt-get update

apt-get install -y \
    git \
    curl \
    wget \
    unzip \
    ca-certificates \
    gnupg

# Install Java 25
install -d -m 755 /etc/apt/keyrings

wget -qO /etc/apt/keyrings/adoptium.asc \
    https://packages.adoptium.net/artifactory/api/gpg/key/public

chmod 644 /etc/apt/keyrings/adoptium.asc

echo "deb [signed-by=/etc/apt/keyrings/adoptium.asc] https://packages.adoptium.net/artifactory/deb $(. /etc/os-release && echo "$VERSION_CODENAME") main" \
    > /etc/apt/sources.list.d/adoptium.list

apt-get update
apt-get install -y temurin-25-jdk

# Check
java -version
javac -version

# Grant execution permissions to the Maven Wrapper
chmod +x mvnw

# Build
./mvnw clean package -DskipTests

# Create directories
mkdir -p files graphs logs elevation_cache

# Download OSM data for Vietnam
wget -c \
    https://download.geofabrik.de/asia/vietnam-latest.osm.pbf \
    -O files/vietnam-latest.osm.pbf

# openrouteservice/ors-config.yml
cat > ors-config.yml <<'EOF'
ors:
  engine:
    profile_default:
      build:
        source_file: ./files/vietnam-latest.osm.pbf

    profiles:
      driving-car:
        enabled: true

server:
  port: 8082
  servlet:
    context-path: /ors

logging:
  file:
    name: ./logs/ors.log
EOF

# Run
java \
    -Xms2g \
    -Xmx12g \
    -jar ors-api/target/ors.jar