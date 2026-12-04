#!/usr/bin/env bash
set -euo pipefail

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
git clone --depth 1 https://github.com/conghoa004/video2x.git "$tmp_dir/repo"
cp -a "$tmp_dir/repo/." ./

VIDEO2X_VERSION="6.2.0"
VIDEO2X_DEB_URL="https://github.com/k4yt3x/video2x/releases/download/${VIDEO2X_VERSION}/video2x-linux-ubuntu2204-amd64.deb"
VIDEO2X_DEB_FILE="/tmp/video2x-linux-ubuntu2204-amd64.deb"

# Set ENABLE_FFMPEG7_PPA=1 to enable the FFmpeg 7 PPA.
ENABLE_FFMPEG7_PPA="${ENABLE_FFMPEG7_PPA:-0}"

log() {
    echo
    echo "[$(date '+%H:%M:%S')] $*"
}

warn() {
    echo "[WARNING] $*" >&2
}

fail() {
    echo "[ERROR] $*" >&2
    exit 1
}

trap 'fail "Installation failed at line $LINENO."' ERR

# Check root privileges.
if [[ "${EUID}" -ne 0 ]]; then
    fail "Please run this script as root."
fi

export DEBIAN_FRONTEND=noninteractive

# --------------------------------------------------
# 1. Install system dependencies
# --------------------------------------------------

log "[1/5] Updating packages and installing dependencies..."

apt-get update -yqq
apt-get install -yqq --no-install-recommends \
    ca-certificates \
    wget \
    curl \
    software-properties-common \
    libvulkan1 \
    libvulkan-dev \
    vulkan-tools \
    ffmpeg \
    mesa-vulkan-drivers

# Optional FFmpeg 7 PPA.
if [[ "${ENABLE_FFMPEG7_PPA}" == "1" ]]; then
    log "Adding FFmpeg 7 PPA..."

    add-apt-repository -y ppa:ubuntuhandbook1/ffmpeg7
    apt-get update -yqq
    apt-get install -yqq --no-install-recommends ffmpeg
fi

# --------------------------------------------------
# 2. Detect and install NVIDIA user-space libraries
# --------------------------------------------------

log "[2/5] Detecting NVIDIA driver..."

DRIVER_VERSION=""

if command -v nvidia-smi >/dev/null 2>&1; then
    DRIVER_VERSION="$(
        nvidia-smi --query-gpu=driver_version \
            --format=csv,noheader 2>/dev/null |
        head -n 1 |
        cut -d '.' -f 1
    )"
fi

if [[ -n "${DRIVER_VERSION}" ]]; then
    log "Detected NVIDIA driver: ${DRIVER_VERSION}"

    NVIDIA_PACKAGE="libnvidia-gl-${DRIVER_VERSION}"

    if apt-cache show "${NVIDIA_PACKAGE}" >/dev/null 2>&1; then
        apt-get install -yqq --no-install-recommends "${NVIDIA_PACKAGE}"
    else
        warn "${NVIDIA_PACKAGE} is unavailable in configured repositories."
        warn "Keeping the existing NVIDIA driver libraries."
    fi
else
    warn "NVIDIA driver was not detected. Skipping NVIDIA package installation."
fi

# --------------------------------------------------
# 3. Download and install Video2X
# --------------------------------------------------

log "[3/5] Installing Video2X ${VIDEO2X_VERSION}..."

wget -q --show-progress \
    -O "${VIDEO2X_DEB_FILE}" \
    "${VIDEO2X_DEB_URL}"

if [[ ! -s "${VIDEO2X_DEB_FILE}" ]]; then
    fail "Video2X package download failed."
fi

if ! apt-get install -y "${VIDEO2X_DEB_FILE}"; then
    warn "APT installation failed. Trying dpkg..."
    dpkg -i "${VIDEO2X_DEB_FILE}" || true
    apt-get install -fyqq
fi

# --------------------------------------------------
# 4. Configure NVIDIA Vulkan ICD
# --------------------------------------------------

log "[4/5] Configuring NVIDIA Vulkan ICD..."

ICD_DIR="/usr/share/vulkan/icd.d"
ICD_FILE="${ICD_DIR}/nvidia_icd.json"

mkdir -p "${ICD_DIR}"

if ! find "${ICD_DIR}" -maxdepth 1 -iname '*nvidia*.json' \
    -print -quit | grep -q .; then

    if ldconfig -p | grep -q 'libGLX_nvidia.so.0'; then
        cat > "${ICD_FILE}" <<'EOF'
{
    "file_format_version": "1.0.0",
    "ICD": {
        "library_path": "libGLX_nvidia.so.0",
        "api_version": "1.3.0"
    }
}
EOF
        log "Created NVIDIA Vulkan ICD configuration."
    else
        warn "NVIDIA Vulkan library was not found. Skipping ICD creation."
    fi
fi

# Copy ICD configuration to the system directory if available.
if [[ -f "${ICD_FILE}" ]]; then
    mkdir -p /etc/vulkan/icd.d
    cp -f "${ICD_FILE}" /etc/vulkan/icd.d/
fi

# Configure environment for this process and its child processes.
if [[ -f "${ICD_FILE}" ]]; then
    export VK_ICD_FILENAMES="${ICD_FILE}"
fi

export __NV_PRIME_RENDER_OFFLOAD=1
export __VK_LAYER_NV_optimus=NVIDIA_only

ldconfig

# --------------------------------------------------
# 5. Verify installation
# --------------------------------------------------

log "[5/5] Verifying installed components..."

echo
echo "========== FFmpeg =========="

ffmpeg -version | head -n 1
ffprobe -version | head -n 1

echo
echo "========== Video2X =========="

if command -v video2x >/dev/null 2>&1; then
    video2x --version
else
    warn "Video2X executable was not found in PATH."

    if dpkg -L video2x 2>/dev/null | grep -E '/bin/video2x$'; then
        warn "Check the executable location and PATH."
    else
        fail "Video2X package installation could not be verified."
    fi
fi

echo
echo "========== Vulkan =========="

if command -v vulkaninfo >/dev/null 2>&1; then
    if ! vulkaninfo --summary 2>/dev/null |
        grep -E 'deviceName|driverName'; then
        warn "Vulkan device information is unavailable."
    fi
else
    warn "vulkaninfo is unavailable."
fi

echo
echo "========================================"
echo "Installation completed."
echo "Video2X version: ${VIDEO2X_VERSION}"
echo "========================================"

python3 run.py