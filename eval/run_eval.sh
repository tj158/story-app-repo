#!/usr/bin/env bash
# MOCK-mode load tests at 1, 3 and 6 agent replicas (when INFRA_REPO is set),
# then restore the default of 4. Point at a running gateway with GATEWAY_URL.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BASE="${GATEWAY_URL:-}"
if [[ -z "$BASE" ]]; then
  echo "Set GATEWAY_URL to the gateway base URL, for example http://127.0.0.1:8080" >&2
  exit 1
fi
BASE="${BASE%/}"
OUT="$ROOT/eval/results"
mkdir -p "$OUT"
USERS="${USERS:-6}"
if [[ -x "$ROOT/eval/.venv/bin/python" ]]; then
  PY="$ROOT/eval/.venv/bin/python"
else
  PY="${PYTHON:-python3}"
fi

scale() {
  local n="$1"
  if [[ -n "${INFRA_REPO:-}" && -x "${INFRA_REPO}/scripts/scale-agents.sh" ]]; then
    "${INFRA_REPO}/scripts/scale-agents.sh" "$n"
    sleep 8
  else
    echo "INFRA_REPO is not set; skipping cluster scale to $n (set it to a story-infra-repo checkout to scale)."
  fi
}

for n in 1 3 6; do
  echo "===== load test with $n agent replica(s) ====="
  scale "$n"
  "$PY" "$ROOT/eval/loadtest.py" --base "$BASE" --users "$USERS" --agents "$n" --timeout 120 --out "$OUT/run-${n}.json"
done

scale default
"$PY" "$ROOT/eval/plot_results.py" "$OUT/run-1.json" "$OUT/run-3.json" "$OUT/run-6.json"
echo "Results in $OUT"
