#!/usr/bin/env bash
# Apply the application manifests and wait until the gateway has an external IP.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NS=storytelling
export KUBECONFIG="${KUBECONFIG:-/workspace/gke-storytelling/.secrets/kubeconfig-connect}"

kubectl apply -f /workspace/gke-storytelling/k8s/namespace.yaml

# API key is provided at deploy time; it is never written into the repo.
if [[ -n "${GEMINI_API_KEY:-}" ]]; then
  kubectl -n "$NS" create secret generic gemini-api-key \
    --from-literal=GEMINI_API_KEY="$GEMINI_API_KEY" \
    --dry-run=client -o yaml | kubectl apply -f - >/dev/null
fi

kubectl apply -k "$ROOT/k8s"

echo "Waiting for the three etcd members to become ready..."
kubectl -n "$NS" rollout status statefulset/etcd --timeout=180s
kubectl -n "$NS" wait --for=condition=ready pod -l app=etcd --timeout=180s

echo "Waiting for NATS, the orchestrator, the agents and the gateway..."
kubectl -n "$NS" rollout status deployment/nats --timeout=180s
kubectl -n "$NS" rollout status deployment/orchestrator --timeout=180s
kubectl -n "$NS" rollout status deployment/gateway --timeout=180s
for role in plot character dialogue critic; do
  kubectl -n "$NS" rollout status "deployment/${role}-agent" --timeout=180s
done

echo "Waiting for the load balancer IP (this can take a minute or two)..."
for i in $(seq 1 60); do
  IP="$(kubectl -n "$NS" get svc gateway -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null || true)"
  if [[ -n "$IP" ]]; then
    echo "The app is at http://${IP}"
    exit 0
  fi
  sleep 5
done
echo "The load balancer IP is not ready yet. Check with: kubectl -n $NS get svc gateway"
exit 1
