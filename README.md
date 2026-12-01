# Distributed Storytelling Application (Group 720)

This is the app that runs on the private GKE cluster in the parent folder.

Plot, character and dialogue agents suggest the next passage of a shared
story. The critic scores those ideas but does not write story turns. An
elected orchestrator picks a winner and writes it into etcd. NATS carries
the messages between them. People use a single web page in front of two
gateway replicas.

We wrote the propose / evaluate / commit loop ourselves. There is no
LangChain, LangGraph, CrewAI, AutoGen or other agent framework. FastAPI,
etcd, NATS and Google's Gemini client are just the platform pieces.

When you tick "Write with Gemini" on a turn, the agents call the free-tier
Gemini API through Google AI Studio (`LLM_BACKEND=aistudio`, model
`gemini-flash-lite-latest`). The API key lives in a Kubernetes Secret called
`gemini-api-key` and is not in this repository. You can switch back to Vertex
AI with `LLM_BACKEND=vertex`. If a model call fails, the agents use stand-in
text and `/api/status` records it.

Please write the individual report in your own words. `DESIGN-NOTES.md` is
our working notes, not something to paste in. `REQUIREMENTS-CHECKLIST.md`
points at the files and commands that match each part of the brief.

## What runs in the `storytelling` namespace

- etcd: 3 members, one on each node
- NATS: 1 replica
- orchestrator: 2 replicas, with leader election on an etcd lease
- plot, character, dialogue and critic agents: 1 replica each, HPA 1-3
- gateway: 2 replicas, behind a GKE Ingress with HTTPS (Cloud Endpoints DNS + a Google-managed certificate)

There is a diagram in `docs/architecture.mmd` and `docs/architecture.png`.

## Prerequisites

The cluster should already be up, and `kubectl` should be using the Connect
Gateway kubeconfig. The service account `course-work-account` needs to be
able to push to Artifact Registry. Images are in
`europe-west2-docker.pkg.dev/project-9c70954c-4c32-4214-8ff/storytelling/`.
The current app image tag is `app:v16`.

```bash
export KUBECONFIG=/workspace/gke-storytelling/.secrets/kubeconfig-connect
export GOOGLE_APPLICATION_CREDENTIALS=/workspace/gke-storytelling/.secrets/sa.json
```

If the kubeconfig has expired:

```bash
gcloud container fleet memberships get-credentials storytelling \
  --location europe-west2 --project project-9c70954c-4c32-4214-8ff
```

## Build and push (only if you changed the app)

```bash
cd /workspace/gke-storytelling/app
gcloud auth print-access-token | sudo docker login -u oauth2accesstoken \
  --password-stdin https://europe-west2-docker.pkg.dev
sudo docker build -t europe-west2-docker.pkg.dev/project-9c70954c-4c32-4214-8ff/storytelling/app:v16 .
sudo docker push europe-west2-docker.pkg.dev/project-9c70954c-4c32-4214-8ff/storytelling/app:v16
kubectl -n storytelling rollout restart deploy/gateway deploy/orchestrator \
  deploy/plot-agent deploy/character-agent deploy/dialogue-agent deploy/critic-agent
```

## Deploy

```bash
./scripts/deploy.sh
# It prints the gateway URL when the load balancer has an IP.
```

If `GEMINI_API_KEY` is set in your environment, the script creates or updates
the Secret without printing the key.

The public URL is:

https://story.endpoints.project-9c70954c-4c32-4214-8ff.cloud.goog

HTTP on that hostname redirects to HTTPS. The name is a free Cloud Endpoints
DNS record pointing at the reserved global IP `story-gateway-ip`
(currently 136.82.115.104). A Google-managed certificate is attached to the
GKE Ingress (external Application Load Balancer). `/api/status` shows who is
leading, which agents are online, and how many Gemini calls are left today.
The same details appear in a Developer details panel if you add `?debug=1`
to the URL.

### Using your own domain later

1. Create a public A record for your name, for example `story.example.ac.uk`,
   pointing at `136.82.115.104` (or whatever `terraform output story_gateway_ip`
   prints).
2. Change the host in `app/k8s/55-ingress.yaml` and the domain list on the
   `ManagedCertificate`.
3. Apply those manifests and wait until the certificate status is `Active`
   (often 15–60 minutes after DNS is visible publicly).
4. You can leave the Cloud Endpoints hostname in place as a second name, or
   remove it from the certificate and Ingress once the new name is working.

### Cost and teardown

The HTTPS front door uses a global static IP and an HTTP(S) load balancer
(typically two forwarding rules, ports 80 and 443). In list prices that is
roughly £3/month for an in-use static IP plus about £15–20/month per
forwarding rule, plus a small per-GB processing charge. The earlier HTTP
LoadBalancer has been switched to ClusterIP, so the Ingress is the only
public entry.

To take the HTTPS front door down: delete the Ingress, ManagedCertificate,
FrontendConfig, BackendConfig and `gateway-https` Service, then
`terraform destroy -target=google_compute_global_address.story_gateway_ip`.
Remove the Cloud Endpoints service with
`gcloud endpoints services delete story.endpoints.project-9c70954c-4c32-4214-8ff.cloud.goog`
if you no longer need the hostname.

## Generate a story

```bash
# Stand-in text, no Gemini spend
./scripts/demo-story.sh false

# A short real Gemini run (counts towards the daily cap of 80)
./scripts/demo-story.sh true
```

In the UI you can also tick "Write with Gemini", shape the story mid-way,
and open the same story in a second browser to see updates arrive live.

## Scale and failover

```bash
./scripts/scale-agents.sh 6
./scripts/scale-agents.sh 3
./scripts/scale-agents.sh 1      # only the plot agent stays up
./scripts/scale-agents.sh default

./scripts/kill-agent.sh
./scripts/kill-leader.sh
./scripts/drain-node.sh
```

The 1/3/6 scale demos take the HPAs off first, because you cannot scale a
Deployment to 0 while an HPA still wants at least one replica. `default`
puts the HPAs back.

## Evaluation

```bash
# Mock turns only, 6 concurrent users, at 1 then 3 then 6 agent replicas
./eval/run_eval.sh
```

CSV, JSON and a chart land in `eval/results/`.

## Tear down the app (keeps the cluster)

The load balancer and the etcd disks keep charging until you remove them.

```bash
kubectl delete -k /workspace/gke-storytelling/app/k8s
kubectl -n storytelling delete pvc -l app=etcd
```

To stop everything, including the nodes and NAT, go back to the parent
folder and run `terraform destroy`.

## ConfigMap settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `LLM_BACKEND` | `aistudio` | `aistudio`, `vertex` or `mock` |
| `LLM_MODEL` | `gemini-flash-lite-latest` | Model used on the AI Studio path |
| `VERTEX_LOCATION` | `europe-west2` | London, used if you switch to Vertex |
| `VERTEX_MODEL` | `gemini-3.5-flash` | Vertex model name |
| `MAX_OUTPUT_TOKENS` | `400` | Upper bound per model call (256-400) |
| `LLM_RPM` | `10` | Cluster-wide cap, kept under the free-tier rate |
| `LLM_DAILY_CAP` | `80` | Successful calls today; after this we use stand-in text |
| `MOCK_LLM` | `false` | If true, never call Gemini even when the UI asks |
| `PROPOSE_TIMEOUT_S` | `90` | How long the orchestrator waits for proposals |
| `EVALUATE_TIMEOUT_S` | `180` | How long it waits for the scoring round |

A turn only calls Gemini when the request has `use_llm: true`, `MOCK_LLM` is
false, and the daily success cap has not been reached.
