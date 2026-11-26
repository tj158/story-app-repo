#!/usr/bin/env bash
# MOCK-mode load tests at 1, 3 and 6 agent replicas, then restore the default of 4.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NS=storytelling
export KUBECONFIG="${KUBECONFIG:-/workspace/gke-storytelling/.secrets/kubeconfig-connect}"
IP="$(kubectl -n "$NS" get svc gateway -o jsonpath='{.status.loadBalancer.ingress[0].ip}')"
[[ -n "$IP" ]] || { echo "no gateway IP"; exit 1; }
BASE="http://${IP}"
OUT="$ROOT/eval/results"
mkdir -p "$OUT"
USERS="${USERS:-6}"
PY="$ROOT/eval/.venv/bin/python"

for n in 1 3 6; do
  echo "===== load test with $n agent replica(s) ====="
  "$ROOT/scripts/scale-agents.sh" "$n"
  sleep 8
  "$PY" "$ROOT/eval/loadtest.py" --base "$BASE" --users "$USERS" --agents "$n" --timeout 120 --out "$OUT/run-${n}.json"
done

"$ROOT/scripts/scale-agents.sh" default
"$PY" "$ROOT/eval/plot_results.py" "$OUT/run-1.json" "$OUT/run-3.json" "$OUT/run-6.json"
echo "Results in $OUT"
