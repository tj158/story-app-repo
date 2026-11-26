#!/usr/bin/env bash
# Delete one agent pod and show that a replacement is scheduled.
set -euo pipefail
NS=storytelling
export KUBECONFIG="${KUBECONFIG:-/workspace/gke-storytelling/.secrets/kubeconfig-connect}"
POD="$(kubectl -n "$NS" get pods -l component=agent -o jsonpath='{.items[0].metadata.name}')"
echo "Deleting agent pod $POD so Kubernetes can replace it."
kubectl -n "$NS" delete pod "$POD" --wait=false
sleep 2
kubectl -n "$NS" get pods -l component=agent -o wide
echo "Waiting for a replacement pod to become Ready..."
kubectl -n "$NS" wait --for=condition=ready pod -l component=agent --timeout=120s
kubectl -n "$NS" get pods -l component=agent -o wide
