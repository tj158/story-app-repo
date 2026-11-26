#!/usr/bin/env bash
# Drain one worker node, show pods reschedule, then uncordon.
set -euo pipefail
NS=storytelling
export KUBECONFIG="${KUBECONFIG:-/workspace/gke-storytelling/.secrets/kubeconfig-connect}"
NODE="${1:-$(kubectl get nodes -o jsonpath='{.items[0].metadata.name}')}"
echo "Pod placement before drain of $NODE:"
kubectl -n "$NS" get pods -o wide
echo "Draining $NODE..."
kubectl drain "$NODE" --ignore-daemonsets --delete-emptydir-data --grace-period=30 --timeout=180s || true
echo "Placement after drain:"
kubectl -n "$NS" get pods -o wide
echo "Nodes:"
kubectl get nodes
echo "Uncordoning $NODE..."
kubectl uncordon "$NODE"
echo "Done. etcd should have kept quorum (PDB minAvailable=2)."
