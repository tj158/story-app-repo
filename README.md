# Distributed Storytelling Application (Group 720)

This repository is the **application code** only: the Python services, the
web UI, the container image, demo and evaluation scripts, and the design
notes. It has no Terraform and no Kubernetes manifests.

The cluster, networking, Ingress, DNS and deployment live in a separate
repository: **`story-infra-repo`**. Images built from this repo are deployed
by that infra repo.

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
`gemini-flash-lite-latest`). The API key is supplied at run time (locally
as `GEMINI_API_KEY`, or in the cluster as the Kubernetes Secret
`gemini-api-key`) and is not in this repository. You can switch back to
Vertex AI with `LLM_BACKEND=vertex`. If a model call fails, the agents use
stand-in text and `/api/status` records it.

Please write the individual report in your own words. `DESIGN-NOTES.md` is
our working notes, not something to paste in. `REQUIREMENTS-CHECKLIST.md`
points at the files and commands that match each part of the brief.

## Image name and tag convention

The infra repo builds, pushes and deploys this image. The name and tag it
expects are:

```
europe-west2-docker.pkg.dev/<gcp-project-id>/storytelling/app:<tag>
```

For this coursework the default project and repository are:

```
europe-west2-docker.pkg.dev/project-9c70954c-4c32-4214-8ff/storytelling/app
```

Tags are a `v` followed by a incrementing integer (`v16`, `v17`, …). The
tag that is currently deployed is set in `story-infra-repo` in
`k8s/app/kustomization.yaml` (`images.newTag`). Do not change image names
inside this application repo; the Dockerfile only builds a local tag, and
the infra repo retags and pushes it.

## Run locally (Python)

You need Python 3.12 and, for a working story loop, a local etcd and NATS
(the `docker compose` section below starts those for you). The UI and
`/healthz` come up even if etcd or NATS are down; creating a story or a
turn needs both.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

export PYTHONPATH=src
export UI_DIR="$PWD/ui"
export ETCD_ENDPOINTS=127.0.0.1:2379
export NATS_URL=nats://127.0.0.1:4222
export LLM_BACKEND=mock
export APP_MODE=gateway

python -m storytelling --mode gateway
# then open http://127.0.0.1:8080
```

To run the full loop on your machine you also need an orchestrator and the
four agents, each in its own process, with the same `ETCD_ENDPOINTS` and
`NATS_URL`:

```bash
python -m storytelling --mode orchestrator
APP_MODE=agent AGENT_ROLE=plot      python -m storytelling --mode agent
APP_MODE=agent AGENT_ROLE=character python -m storytelling --mode agent
APP_MODE=agent AGENT_ROLE=dialogue  python -m storytelling --mode agent
APP_MODE=agent AGENT_ROLE=critic    python -m storytelling --mode agent
```

Set `GEMINI_API_KEY` and `LLM_BACKEND=aistudio` if you want a real model
call instead of stand-in text.

## Build the image and run with Docker

From this repository root:

```bash
docker build -t storytelling-app:local .
docker run --rm -p 8080:8080 \
  -e LLM_BACKEND=mock \
  -e ETCD_ENDPOINTS=host.docker.internal:2379 \
  -e NATS_URL=nats://host.docker.internal:4222 \
  storytelling-app:local
```

The image listens on port 8080. The default command starts the gateway;
override it the same way the Kubernetes Deployments do, for example
`docker run ... storytelling-app:local python -m storytelling --mode orchestrator`.

### Docker Compose (gateway + etcd + NATS, mock LLM)

```bash
docker compose up --build
# UI: http://127.0.0.1:8080
```

This is enough to open the page and exercise `/healthz`. To generate turns
you still need orchestrator and agent containers (or the Python processes
above) talking to the same etcd and NATS. The production layout — two
orchestrators, four agent Deployments, HPAs and Ingress — is applied from
`story-infra-repo`.

## Push and deploy

This repo does not deploy itself. From **`story-infra-repo`** run
`deploy/build-and-push-app.sh` with the path to this checkout, then
`deploy/deploy-app.sh`. That script tags the image as
`europe-west2-docker.pkg.dev/<project>/storytelling/app:<tag>` and updates
the tag in the infra repo's Kustomize overlay.

The public URL of the deployed app is a Cloud Endpoints hostname served
over HTTPS. See the infra repo README for the hostname, certificate and
teardown notes.

## Demo a story against a running gateway

Point the script at any gateway (local or the deployed HTTPS URL):

```bash
export GATEWAY_URL=http://127.0.0.1:8080
./scripts/demo-story.sh false          # stand-in text, no Gemini spend
./scripts/demo-story.sh true           # a short real Gemini run
```

Cluster scale and failover scripts (`scale-agents.sh`, `kill-agent.sh`,
`kill-leader.sh`, `drain-node.sh`) live in `story-infra-repo/scripts/`,
because they talk to Kubernetes.

## Evaluation

```bash
export GATEWAY_URL=http://127.0.0.1:8080
# Mock turns only. To also scale cluster replicas, set INFRA_REPO to a
# checkout of story-infra-repo (which provides scripts/scale-agents.sh).
./eval/run_eval.sh
```

CSV, JSON and a chart land in `eval/results/`.

## Config settings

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
| `ETCD_ENDPOINTS` | in-cluster DNS | Comma-separated `host:port` list |
| `NATS_URL` | in-cluster DNS | NATS URL |
| `UI_DIR` | `/app/ui` | Path to the static UI (set this when running outside Docker) |
| `GEMINI_API_KEY` | empty | AI Studio key; never commit this |

A turn only calls Gemini when the request has `use_llm: true`, `MOCK_LLM` is
false, and the daily success cap has not been reached.
