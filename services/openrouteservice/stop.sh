#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="${SCRIPT_DIR}/ors.pid"

collect_pids() {
    local pids=()
    if [[ -f "$PID_FILE" ]]; then
        local pid
        pid="$(tr -d '[:space:]' < "$PID_FILE" 2>/dev/null || true)"
        if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
            if tr '\0' ' ' < "/proc/${pid}/cmdline" 2>/dev/null | grep -q "ors-api/target/ors\.jar"; then
                pids+=("$pid")
            fi
        fi
    fi

    if command -v pgrep >/dev/null 2>&1; then
        while IFS= read -r pid; do
            [[ -z "$pid" ]] && continue
            local seen=false
            for existing in "${pids[@]+"${pids[@]}"}"; do
                if [[ "$existing" == "$pid" ]]; then
                    seen=true
                    break
                fi
            done
            if [[ "$seen" == "false" ]]; then
                pids+=("$pid")
            fi
        done < <(pgrep -f "ors-api/target/ors\.jar" || true)
    fi

    printf '%s\n' "${pids[@]+"${pids[@]}"}"
}

mapfile -t PIDS < <(collect_pids)

if [[ "${#PIDS[@]}" -eq 0 ]]; then
    rm -f "$PID_FILE"
    echo "OpenRouteService is already stopped."
    exit 0
fi

echo "Stopping OpenRouteService (PID(s): ${PIDS[*]})..."
for pid in "${PIDS[@]}"; do
    kill -TERM "$pid" 2>/dev/null || true
done

for _ in {1..10}; do
    alive=false
    for pid in "${PIDS[@]}"; do
        if kill -0 "$pid" 2>/dev/null; then
            alive=true
            break
        fi
    done
    if [[ "$alive" == "false" ]]; then
        break
    fi
    sleep 1
done

for pid in "${PIDS[@]}"; do
    if kill -0 "$pid" 2>/dev/null; then
        echo "Process ${pid} did not stop gracefully. Sending SIGKILL..."
        kill -KILL "$pid" 2>/dev/null || true
    fi
done

rm -f "$PID_FILE"
echo "OpenRouteService stopped."
