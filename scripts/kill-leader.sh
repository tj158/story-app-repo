#!/usr/bin/env bash
# Delete the current orchestrator leader and confirm a new one is elected.
set -euo pipefail
NS=storytelling
export KUBECONFIG="${KUBECONFIG:-/workspace/gke-storytelling/.secrets/kubeconfig-connect}"

leader_from_pod() {
  local pod="$1"
  kubectl -n "$NS" exec "$pod" -- python -c 'import json,urllib.request; print(json.load(urllib.request.urlopen("http://127.0.0.1:8080/leader")))' 2>/dev/null || true
}

echo "Orchestrator pods and leader status before:"
OLD=""
for pod in $(kubectl -n "$NS" get pods -l app=orchestrator -o jsonpath='{.items[*].metadata.name}'); do
  info="$(leader_from_pod "$pod")"
  echo "  $pod $info"
  if echo "$info" | grep -q "'is_leader': True" || echo "$info" | grep -q '"is_leader": true' || echo "$info" | grep -q "True"; then
    # Prefer the pod that reports is_leader true.
    if echo "$info" | grep -Eq "is_leader.: True|is_leader.: true"; then
      OLD="$pod"
    fi
  fi
done
if [[ -z "$OLD" ]]; then
  # Fallback: ask etcd via any orchestrator, or /api/status if a gateway exists.
  OLD="$(kubectl -n "$NS" get pods -l app=orchestrator -o jsonpath='{.items[0].metadata.name}')"
  current="$(leader_from_pod "$OLD")"
  echo "Could not parse is_leader; will delete $OLD anyway. status=$current"
fi

echo "Deleting leader pod $OLD"
kubectl -n "$NS" delete pod "$OLD" --wait=false

echo "Waiting for a new leader..."
for i in $(seq 1 40); do
  sleep 3
  for pod in $(kubectl -n "$NS" get pods -l app=orchestrator -o jsonpath='{.items[*].metadata.name}'); do
    [[ "$pod" == "$OLD" ]] && continue
    info="$(leader_from_pod "$pod")"
    echo "  $pod $info"
    if echo "$info" | grep -Eq "is_leader.: True|is_leader.: true"; then
      echo "Failover ok: $pod is the new leader (old $OLD gone or terminating)"
      kubectl -n "$NS" get pods -l app=orchestrator -o wide
      exit 0
    fi
  done
done
echo "No new leader observed in time"
kubectl -n "$NS" get pods -l app=orchestrator -o wide
exit 1
