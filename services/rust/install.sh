#!/usr/bin/env bash
set -euo pipefail

curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable

source "$HOME/.cargo/env"

export PATH="$HOME/.cargo/bin:$PATH"

rustc --version
cargo --version
rustup show