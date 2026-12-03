#!/usr/bin/env bash
# Run the whole station WITHOUT Docker (Linux dev box).
#   sudo apt install ffmpeg espeak-ng icecast2 liquidsoap gettext-base && pip install -r orchestrator/requirements.txt
#   ./scripts/run_local.sh            # Ctrl-C stops everything; listen at http://localhost:8000/live.mp3
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN="${RUN_DIR:-/tmp/ai-rj-run}"; mkdir -p "$RUN/icecast"
[ "$(id -u)" = 0 ] && chown icecast2:icecast "$RUN/icecast" 2>/dev/null || true

export ICECAST_SOURCE_PASSWORD="${ICECAST_SOURCE_PASSWORD:-hackme}"
export ICECAST_TMPL="$ROOT/icecast/icecast.xml.tmpl" ICECAST_CONF_OUT="$RUN/icecast/icecast.xml" ICECAST_LOGDIR="$RUN/icecast"
export SAFE_DIR="$ROOT/data/safe"
[ "$(id -u)" = 0 ] && export LIQ_ALLOW_ROOT=true      # Liquidsoap refuses to run as root otherwise

PIDS=()
cleanup() { echo; echo "stopping..."; kill "${PIDS[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap cleanup EXIT INT TERM

"$ROOT/icecast/entrypoint.sh" >"$RUN/icecast.log" 2>&1 & PIDS+=($!)
sleep 2
liquidsoap "$ROOT/liquidsoap/station.liq" >"$RUN/liquidsoap.log" 2>&1 & PIDS+=($!)
sleep 4

cd "$ROOT/orchestrator"
export DATA_DIR="$ROOT/data" LS_HOST=127.0.0.1 TARGET_BUFFER_S="${TARGET_BUFFER_S:-120}" MIN_BUFFER_S="${MIN_BUFFER_S:-30}"
export LLM="${LLM:-auto}" TTS="${TTS:-auto}"
echo "stream:  http://localhost:8000/live.mp3    status: $ROOT/data/status.json    logs: $RUN/*.log"
python3 station.py
