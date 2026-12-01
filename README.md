
# Distributed Storytelling Application – Group 720

## Overview

A distributed multi-agent storytelling application where AI agents collaboratively generate the next passage of a shared story.

The application consists of:

- **Plot Agent** – Suggests story developments.
- **Character Agent** – Suggests character actions and decisions.
- **Dialogue Agent** – Generates dialogue suggestions.
- **Critic Agent** – Evaluates and scores proposals.
- **Orchestrator** – Selects the best proposal and commits the next story turn.

Agents communicate through **NATS**, while **etcd** stores shared application state. A web interface allows users to interact with the storytelling system.

The agent coordination and propose/evaluate/commit workflow are implemented directly using Python, without an external agent framework.

## Technology Stack

- Python 3.12
- FastAPI
- NATS – Agent messaging
- etcd – Shared state and coordination
- Google Gemini – AI-generated story content
- HTML, CSS and JavaScript – Web interface
- Docker and Docker Compose

## Project Structure

```text
story-app-repo/
│
├── src/
│   └── storytelling/       # Python application and agent services
│
├── ui/                     # Web interface (HTML, CSS, JavaScript)
│
├── scripts/                # Demo and application scripts
│
├── eval/                   # Evaluation scripts and results
│   └── results/
│
├── Dockerfile              # Application container image
├── docker-compose.yml      # Local development services
├── requirements.txt        # Python dependencies
└── README.md               # Project documentation
```

## Running Locally

**Requirements:** Python 3.12, Docker and Docker Compose.

Start the local services:

```bash
docker compose up --build
```

Open the application:

```text
http://127.0.0.1:8080
```

For the complete storytelling workflow, the gateway, orchestrator and four agents must be running and connected to the same NATS and etcd services.

## AI Configuration

The application supports three LLM backends:

- `aistudio` – Google Gemini through AI Studio.
- `vertex` – Google Vertex AI.
- `mock` – Stand-in responses without external model calls.

Set `GEMINI_API_KEY` as an environment variable when using AI Studio. Never commit API keys to the repository.

## Infrastructure and Deployment

This repository contains application code and Docker image configuration only.

Kubernetes manifests, cluster configuration, networking, Ingress and deployment scripts are maintained separately in **`story-infra-repo`**.

The infrastructure repository builds, tags and deploys the application image.

## Demo and Evaluation

Run the demo against a running gateway:

```bash
export GATEWAY_URL=http://127.0.0.1:8080
./scripts/demo-story.sh false
```

Run the evaluation:

```bash
export GATEWAY_URL=http://127.0.0.1:8080
./eval/run_eval.sh
```

Evaluation outputs are saved in `eval/results/`.
