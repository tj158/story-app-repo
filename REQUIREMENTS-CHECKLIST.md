# Requirements checklist

A map from each requirement in the brief to the files that implement it,
and a command you can run to show it. kubectl should be using the Connect
Gateway kubeconfig from the root README. The namespace is `storytelling`.

| Requirement | Where it lives | How to demo |
| --- | --- | --- |
| Autonomous agents, each in its own container | Four Deployments in `story-infra-repo/k8s/app/40-agents.yaml`; process in `src/storytelling/agents.py` | `kubectl -n storytelling get deploy,pods -l component=agent -o wide` |
| Each agent analyses, evaluates and adapts; writing roles also propose | `agents.py` (`_on_propose`, `_on_evaluate`); constraints are re-read every task; critic feedback is passed to the next turn | Generate a turn, then `PATCH` constraints (UI “Shape your story” or `scripts/demo-story.sh`) and generate again; read `analysis` on each entry |
| Roles: plot, character, dialogue write the story; critic reviews and votes | One Deployment per role; `AGENT_ROLE` env; orchestrator only commits writing roles | Four distinct deploy names; committed entries are plot, character or dialogue, never critic |
| Agentic orchestration layer | `src/storytelling/orchestrator.py`, Deployment `orchestrator` | `/api/status` shows the leader; logs show propose → vote → commit |
| Decentralised propose + peer-evaluate; orchestrator commits | NATS subjects `tasks.propose.*`, `tasks.evaluate.*`, `proposals.*`, `evaluations.*`; CAS in `state.py` | UI live note “Proposals in from …”; story JSON includes `votes` and `score` |
| Orchestrator ≥2 replicas, leader election on etcd lease | `story-infra-repo/k8s/app/30-orchestrator.yaml` replicas: 2; `election.py` key `/orchestrator/leader` | `story-infra-repo/scripts/kill-leader.sh` |
| Shared global state, strong consistency (CP) | 3-member etcd StatefulSet, Raft, versioned log + CAS | `kubectl -n storytelling get sts,pods -l app=etcd -o wide` (one pod per node); mention CAP in the report using `DESIGN-NOTES.md` as a study aid only |
| Messaging: NATS | `story-infra-repo/k8s/app/20-nats.yaml`, `bus.py` | `kubectl -n storytelling get deploy,pods -l app=nats` |
| ≥3 agent instances across separate nodes | Default 4 agent pods; `topologySpreadConstraints` + podAntiAffinity | `kubectl -n storytelling get pods -l component=agent -o wide` .  hostnames should differ |
| Horizontal scaling, HPA, demo script, auto-join | `story-infra-repo/k8s/app/60-hpa.yaml`; `story-infra-repo/scripts/scale-agents.sh`; NATS queue groups | `story-infra-repo/scripts/scale-agents.sh 6` then `3` then `default`; new pods start work without a registry |
| Unified service + web UI; concurrent users; SSE; new users get latest state | `story-infra-repo/k8s/app/50-gateway.yaml`, `gateway.py`, `ui/` | Open the HTTPS gateway URL in two browsers; start a story in one, watch it appear and update in the other (SSE snapshot on connect) |
| Fault tolerance: probes, PDBs, retries, demo scripts | probes in each manifest; `story-infra-repo/k8s/app/70-pdb.yaml`; etcd reconnect in `state.py` | `story-infra-repo/scripts/kill-agent.sh`, `story-infra-repo/scripts/kill-leader.sh`, `story-infra-repo/scripts/drain-node.sh` |
| QoS: requests/limits inside ResourceQuota | resources on every container; Burstable QoS | `kubectl -n storytelling describe quota` |
| NetworkPolicies kept (default-deny) + explicit allows + LB ingress | baseline in `story-infra-repo/k8s/networkpolicy.yaml`; extras in `story-infra-repo/k8s/app/80-networkpolicy.yaml` | `kubectl -n storytelling get netpol` |
| User access via HTTPS Ingress and a Cloud Endpoints hostname | Ingress and certificate in `story-infra-repo/k8s/app/55-ingress.yaml`; DNS in `story-infra-repo/deploy/endpoints/` | `kubectl -n storytelling get ingress gateway`; open the HTTPS hostname from the infra README |
| Story text from Gemini, with caps and a mock fallback | ConfigMap `LLM_BACKEND` / `LLM_MODEL` / caps; Secret `gemini-api-key`; `llm.py`. Vertex and Workload Identity are still available | `/api/status` shows backend, model, and calls left today; tick “Write with Gemini” in the UI; load tests use `use_llm=false` |
| Evaluation: load tests at 1/3/6 replicas in mock mode, plus a small real-LLM run, CSV + PNG | `eval/run_eval.sh`, `eval/results/` | `eval/run_eval.sh`; `scripts/demo-story.sh true` for a short real run |
