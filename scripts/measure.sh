#!/usr/bin/env bash
# Measure the monitor's idle RSS (no client connected) on the synthetic fixtures.
#
# Usage: scripts/measure.sh            (uses /usr/bin/python3 if present, else python3)
#        PYTHON=python3 scripts/measure.sh
#
# Starts agentmon on a fresh fixture folder, waits for it to settle, samples RSS
# five times and prints the median beside the old idle target (12 MB). Then
# times one GET /api/sessions scan of the 300-agent fixture plus 30 extra sessions
# (scripts/scan_rss.py) and prints the RSS after it beside the 25 MB old target. Then
# builds the 300-agent session's graph through GET /api/graph (scripts/graph_rss.py,
# fixture has two ~3 MB journal result lines): first-build peak vs 45 MB, steady
# after five more (incremental) requests vs 25 MB, plus build time. Then floods it with 2000 half-finished connections (scripts/flood_rss.py) and
# prints the peak beside the 25 MB steady old target. Between the graph and the flood
# steps it waits 35 s and checks RSS against the 16 MB "idle after use" old target
# (the kept /api/graph graph is dropped 30 s after the last request).
# Then (WP-04) starts a second, fresh agentmon and runs scripts/stream_rss.py:
# idle RSS before any request, one SSE stream on the 300-agent session for
# STREAM_SECONDS (default 60) while five agent logs grow, steady RSS vs 25 MB and
# average CPU vs 2 %, then RSS 35 s after the stream closed vs the 16 MB
# "idle after use" old target.
# ADR-018: the figures are reported, never enforced. The old targets are printed
# beside them for information, and lines above an old target are listed at the
# end ("above old target", on stdout). Exit 0 unless the measurement itself
# fails (server dies, no figures).
# Always stops the server and deletes the temp folder.
# The printed URL holds the token, so it is never echoed.
set -euo pipefail

BUDGET_KB=$((12 * 1024))
AFTER_USE_KB=$((16 * 1024))
STREAM_SECONDS="${STREAM_SECONDS:-60}"
FLOOD_BUDGET_KB=$((25 * 1024))
GRAPH_PEAK_KB=$((45 * 1024))
FLOOD_CONNECTIONS=2000
SAMPLES=5

if [[ -z "${PYTHON:-}" ]]; then
  if [[ -x /usr/bin/python3 ]]; then PYTHON=/usr/bin/python3; else PYTHON=python3; fi
fi

REPO="$(cd "$(dirname "$0")/.." && pwd)"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/agentmon-measure.XXXXXX")"
PID=""

cleanup() {
  if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true
    wait "$PID" 2>/dev/null || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT INT TERM

cd "$REPO"
# Recent mtimes so every fixture session is listed (ended within 24 h); 3 + 30 sessions.
"$PYTHON" tests/fixtures/make_fixtures.py "$TMP/claude" --now "$(date +%s)" --sessions 30 >/dev/null

"$PYTHON" -m ai_agent_monitoring --port 0 --claude-dir "$TMP/claude" >"$TMP/out" 2>"$TMP/err" &
PID=$!

for _ in $(seq 1 100); do
  [[ -s "$TMP/out" ]] && break
  kill -0 "$PID" 2>/dev/null || { echo "agentmon exited early:" >&2; cat "$TMP/err" >&2; exit 2; }
  sleep 0.1
done
if [[ ! -s "$TMP/out" ]]; then
  echo "agentmon did not start within 10 s" >&2
  exit 2
fi

sleep 2  # settle: idle, no client connected

values=()
for _ in $(seq 1 "$SAMPLES"); do
  values+=("$(ps -o rss= -p "$PID" | tr -d ' ')")
  sleep 0.5
done
sorted="$(printf '%s\n' "${values[@]}" | sort -n)"
min_kb="$(printf '%s\n' "$sorted" | head -1)"
max_kb="$(printf '%s\n' "$sorted" | tail -1)"
median_kb="$(printf '%s\n' "$sorted" | sed -n "$(( (SAMPLES + 1) / 2 ))p")"

footprint_text=""
if command -v footprint >/dev/null 2>&1; then
  fp="$(footprint "$PID" 2>/dev/null | awk '/phys_footprint:/ {print $2" "$3; exit}')" || fp=""
  [[ -n "$fp" ]] && footprint_text=", phys_footprint $fp"
fi

version="$("$PYTHON" -c 'import sys; print(sys.version.split()[0])')"
mb() { awk -v k="$1" 'BEGIN { printf "%.1f", k / 1024 }'; }

read -r scan_ms scan_kb scan_count < <("$PYTHON" scripts/scan_rss.py "$TMP/out" "$PID")

read -r graph_ms graph_peak_kb graph_steady_kb graph_agents graph2_ms < <("$PYTHON" scripts/graph_rss.py "$TMP/out" "$PID")
# The kept /api/graph graph is dropped 30 s after the last request (WP-04, AUD-04).
sleep 35
graph_after_kb="$(ps -o rss= -p "$PID" | tr -d ' ')"

port="$(sed -n 's#.*http://127\.0\.0\.1:\([0-9]*\)/.*#\1#p' "$TMP/out")"
flood_kb="$("$PYTHON" scripts/flood_rss.py "$port" "$PID" "$FLOOD_CONNECTIONS")"
sleep 1
kill -0 "$PID" 2>/dev/null || { echo "agentmon died during the flood" >&2; exit 2; }
kill "$PID" 2>/dev/null || true
wait "$PID" 2>/dev/null || true

# Fresh server for the stream figures (the one above keeps the /api/graph graph).
"$PYTHON" -m ai_agent_monitoring --port 0 --claude-dir "$TMP/claude" >"$TMP/out2" 2>"$TMP/err2" &
PID=$!
for _ in $(seq 1 100); do
  [[ -s "$TMP/out2" ]] && break
  kill -0 "$PID" 2>/dev/null || { echo "agentmon exited early:" >&2; cat "$TMP/err2" >&2; exit 2; }
  sleep 0.1
done
sleep 2
read -r s_idle s_peak s_avg s_max s_cpu s_after s_events < <("$PYTHON" scripts/stream_rss.py "$TMP/out2" "$PID" "$TMP/claude" "$STREAM_SECONDS")

echo "Python $version ($PYTHON) - idle RSS median $(mb "$median_kb") MB (min $(mb "$min_kb"), max $(mb "$max_kb"), $SAMPLES samples)$footprint_text; old target 12 MB"
echo "Python $version - one /api/sessions scan ($scan_count sessions, 300-agent fixture + 30): ${scan_ms} ms, RSS after $(mb "$scan_kb") MB; old target 25 MB"
echo "Python $version - first /api/graph build ($graph_agents agents incl. main): ${graph_ms} ms, peak RSS $(mb "$graph_peak_kb") MB (old target 45); steady $(mb "$graph_steady_kb") MB (old target 25); next refresh ${graph2_ms} ms"
echo "Python $version - 35 s after the last /api/graph request: RSS $(mb "$graph_after_kb") MB; old target 16 MB"
echo "Python $version - flood of $FLOOD_CONNECTIONS connections: peak RSS $(mb "$flood_kb") MB; old target 25 MB"
echo "Python $version - stream on the 300-agent session for ${STREAM_SECONDS} s (fresh server, idle $(mb "$s_idle") MB): peak $(mb "$s_peak") MB (old target 45), steady avg $(mb "$s_avg") MB max $(mb "$s_max") MB (old target 25), CPU ${s_cpu} % (old target 2), $s_events events; 35 s after close $(mb "$s_after") MB (old target 16)"

# ADR-018: information only - never changes the exit code.
above() { echo "above old target (information only, ADR-018): $1"; }
if (( median_kb > BUDGET_KB )); then above "idle"; fi
if (( scan_kb > FLOOD_BUDGET_KB )); then above "scan"; fi
if (( graph_peak_kb > GRAPH_PEAK_KB )); then above "graph peak"; fi
if (( graph_steady_kb > FLOOD_BUDGET_KB )); then above "graph steady"; fi
if (( graph_after_kb > AFTER_USE_KB )); then above "idle after /api/graph"; fi
if (( flood_kb > FLOOD_BUDGET_KB )); then above "flood"; fi
if (( s_peak > GRAPH_PEAK_KB )); then above "stream peak"; fi
if (( s_max > FLOOD_BUDGET_KB )); then above "stream steady"; fi
if (( s_after > AFTER_USE_KB )); then above "idle after use"; fi
if awk -v c="$s_cpu" 'BEGIN { exit !(c >= 2) }'; then above "stream CPU"; fi
exit 0
