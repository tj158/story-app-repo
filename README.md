# Multi-agent storytelling application

Runs on the private GKE cluster provisioned in the parent folder. Four
role-specialised agents (plot, character, dialogue, critic) collaborate
through an elected orchestrator. The story is a versioned log in etcd
(Raft, compare-and-swap). NATS carries proposals, votes and UI events.
Users hit one LoadBalancer URL.

The propose / evaluate / commit loop is our own code. It does not use LangChain, LangGraph, CrewAI, AutoGen, or other agent frameworks.
Story text comes from the free-tier Gemini API via Google AI Studio (`LLM_BACKEND=aistudio`, model `gemini-flash-lite-latest`) when a turn sets `use_llm=true`. The API key is a Kubernetes Secret (`gemini-api-key`), never committed. Vertex AI remains an option (`LLM_BACKEND=vertex`). If the model call fails, agents fall back to mock text and `/api/status` records it.

The individual assignment report must be in your own words. Read
`DESIGN-NOTES.md` as a study aid, then write from memory.
`REQUIREMENTS-CHECKLIST.md` maps each brief requirement to a file and a
demo command.

## Architecture

See `docs/architecture.mmd` and `docs/architecture.png`.

Default shape inside namespace `storytelling`:

- etcd StatefulSet, 3 members, one per node
- NATS, 1 replica
- orchestrator, 2 replicas (leader election on an etcd lease)
- plot / character / dialogue / critic agents, 1 replica each (HPA 1–3)
- gateway, 2 replicas, Service type LoadBalancer (port 80)

## Prerequisites

- The cluster from the parent folder is up, with Connect Gateway kubeconfig.
- `course-work-account` can push to Artifact Registry (already used to
  publish `app:v2`, `etcd:v3.5.21`, `nats:2.11.3-alpine`).
- Images live at `europe-west2-docker.pkg.dev/project-9c70954c-4c32-4214-8ff/storytelling/`.

```bash
export KUBECONFIG=/workspace/gke-storytelling/.secrets/kubeconfig-connect
export GOOGLE_APPLICATION_CREDENTIALS=/workspace/gke-storytelling/.secrets/sa.json
```

If the kubeconfig expired:

```bash
gcloud container fleet memberships get-credentials storytelling \
  --location europe-west2 --project project-9c70954c-4c32-4214-8ff
```

## Build and push (only if you changed the app)

```bash
cd /workspace/gke-storytelling/app
# docker login to Artifact Registry (token never printed)
gcloud auth print-access-token | sudo docker login -u oauth2accesstoken \
  --password-stdin https://europe-west2-docker.pkg.dev
sudo docker build -t europe-west2-docker.pkg.dev/project-9c70954c-4c32-4214-8ff/storytelling/app:v2 .
sudo docker push europe-west2-docker.pkg.dev/project-9c70954c-4c32-4214-8ff/storytelling/app:v2
# After a new tag, roll the workloads:
kubectl -n storytelling rollout restart deploy/gateway deploy/orchestrator \
  deploy/plot-agent deploy/character-agent deploy/dialogue-agent deploy/critic-agent
```

## Deploy

```bash
./scripts/deploy.sh
# prints: Gateway URL: http://x.x.x.x
```

Open the URL for the UI. `/api/status` shows the orchestrator leader, agent
heartbeats, and today’s Vertex call count.

## Generate a story

```bash
# Mock mode (no Vertex spend)
./scripts/demo-story.sh false

# Short real Gemini run (counts against the daily cap of 80)
./scripts/demo-story.sh true
```

In the UI you can also tick **Use Gemini**, set live constraints mid-story,
and open the same story in a second browser to see SSE updates.

## Scale

```bash
./scripts/scale-agents.sh 6      # 2+2+1+1 plot/character/dialogue/critic
./scripts/scale-agents.sh 3
./scripts/scale-agents.sh 1      # single plot agent; other roles off
./scripts/scale-agents.sh default  # 1 each + HPA restored
```

HPA objects live in `k8s/60-hpa.yaml` (CPU 70%, max 3 per role). They are
removed during the 1/3/6 demos because you cannot scale a Deployment to 0
while an HPA minReplicas of 1 is in force.

## Fault-tolerance demos

```bash
./scripts/kill-agent.sh
./scripts/kill-leader.sh
./scripts/drain-node.sh                 # drains the first node, then uncordons
./scripts/drain-node.sh <node-name>
```

## Evaluation

```bash
# MOCK turns only, 6 concurrent users, at 1 then 3 then 6 agent replicas
./eval/run_eval.sh
# CSV + JSON + latency_throughput.png land in eval/results/
```

## Tear down (keeps the cluster)

The LoadBalancer (~$18/month) and three 4Gi disks charge until removed.

```bash
kubectl delete -k /workspace/gke-storytelling/app/k8s
# PVCs may linger if you want a clean slate:
kubectl -n storytelling delete pvc -l app=etcd
```

To stop *all* spend from this project (cluster, NAT, disks, LB), go back to
the parent folder and run `terraform destroy` as documented there.

## Configuration (ConfigMap `storytelling-config`)

| Variable | Default | Meaning |
| --- | --- | --- |
| `VERTEX_LOCATION` | `europe-west2` | London Vertex endpoint |
| `VERTEX_MODEL` | `gemini-3.5-flash` | Only Flash model confirmed in that single region |
| `MAX_OUTPUT_TOKENS` | `256` | Hard cap per Vertex call |
| `LLM_RPM` | `8` | Per-process request spacing |
| `LLM_DAILY_CAP` | `80` | Shared etcd counter; overflow uses mock text |
| `MOCK_LLM` | `false` | If true, never call Vertex even when the UI asks |

A turn calls Vertex only when the request has `use_llm: true` *and*
`MOCK_LLM` is false *and* the daily cap has not been hit.
