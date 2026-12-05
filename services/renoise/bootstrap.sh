#!/usr/bin/env bash
set -euo pipefail

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT
git clone --depth 1 https://github.com/conghoa004/renoise.git "$tmp_dir/repo"
cp -a "$tmp_dir/repo/." ./
pip install clearvoice
python3 main.py