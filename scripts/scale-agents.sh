#!/usr/bin/env bash
# Scale the four agent Deployments to a total of 1, 3, or 6 replicas.
# Agent HPAs are removed for the 1/3/6 demos (minReplicas cannot be 0 on this
# cluster) and restored with the "default" argument.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NS=storytelling
TOTAL="${1:?usage: scale-agents.sh <1|3|6|default>}"
export KUBECONFIG="${KUBECONFIG:-/workspace/gke-storytelling/.secrets/kubeconfig-connect}"

remove_hpa() {
  kubectl -n "$NS" delete hpa plot-agent character-agent dialogue-agent critic-agent --ignore-not-found
}

case "$TOTAL" in
  1) remove_hpa
     kubectl -n "$NS" scale deployment/plot-agent --replicas=1
     kubectl -n "$NS" scale deployment/character-agent --replicas=0
     kubectl -n "$NS" scale deployment/dialogue-agent --replicas=0
     kubectl -n "$NS" scale deployment/critic-agent --replicas=0
     ;;
  3) remove_hpa
     kubectl -n "$NS" scale deployment/plot-agent --replicas=1
     kubectl -n "$NS" scale deployment/character-agent --replicas=1
     kubectl -n "$NS" scale deployment/dialogue-agent --replicas=1
     kubectl -n "$NS" scale deployment/critic-agent --replicas=0
     ;;
  6) remove_hpa
     kubectl -n "$NS" scale deployment/plot-agent --replicas=2
     kubectl -n "$NS" scale deployment/character-agent --replicas=2
     kubectl -n "$NS" scale deployment/dialogue-agent --replicas=1
     kubectl -n "$NS" scale deployment/critic-agent --replicas=1
     ;;
  default)
     kubectl -n "$NS" scale deployment/plot-agent --replicas=1
     kubectl -n "$NS" scale deployment/character-agent --replicas=1
     kubectl -n "$NS" scale deployment/dialogue-agent --replicas=1
     kubectl -n "$NS" scale deployment/critic-agent --replicas=1
     kubectl apply -f "$ROOT/k8s/60-hpa.yaml"
     ;;
  *) echo "usage: scale-agents.sh <1|3|6|default>"; exit 1 ;;
esac

echo "Waiting for agent pods..."
TARGET="$TOTAL"
[[ "$TOTAL" == "default" ]] && TARGET=4
for i in $(seq 1 60); do
  READY="$(kubectl -n "$NS" get pods -l component=agent --field-selector=status.phase=Running --no-headers 2>/dev/null | wc -l | tr -d ' ')"
  echo "ready agent pods: $READY / $TARGET"
  if [[ "$READY" == "$TARGET" ]]; then
    # Confirm they are actually Ready, not just Running.
    kubectl -n "$NS" get pods -l component=agent -o wide
    exit 0
  fi
  sleep 3
done
echo "Timed out waiting for $TARGET agent pods"
kubectl -n "$NS" get pods -l component=agent -o wide
exit 1
