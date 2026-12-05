#!/usr/bin/env bash
set -euo pipefail

curl -LsSf https://llama.app/install.sh | sh

export PATH="$HOME/.local/bin:$PATH"

# Install model & eun server
# llama serve -hf lmstudio-community/Qwen3.5-9B-GGUF:Q4_K_M \
#     --host 0.0.0.0 \
#     --port 9931 \
#     -ngl 99 \
#     -c 4096

# llama serve -hf bartowski/Qwen_Qwen3.5-9B-GGUF:Q5_K_M \
#     --host 0.0.0.0 \
#     --port 9931 \
#     -ngl 99 \
#     -c 4096

# llama serve -hf bartowski/Qwen_Qwen3.5-9B-GGUF:Q8_0 \
#     --host 0.0.0.0 \
#     --port 9931 \
#     -ngl 99 \
#     -c 4096

# llama serve -hf ggml-org/Qwen3-14B-GGUF:Q4_K_M \
#     --host 0.0.0.0 \
#     --port 9931 \
#     -ngl 99 \
#     -c 4096

llama serve -hf Qwen/Qwen3-14B-GGUF:Q5_K_M \
    --host 0.0.0.0 \
    --port 9931 \
    -ngl 99 \
    -c 4096

# llama serve -hf Qwen/QwQ-32B-GGUF:Q4_K_M \
#     --host 0.0.0.0 \
#     --port 9931 \
#     -ngl 99 \
#     -c 4096