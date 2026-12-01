# Design notes (for our write-up, not to paste into the report)

These are working notes on *why* the system looks like this, and what was
considered instead. Task 1–3 of the assignment must be written in your own
words. Use this file as a study aid: check you can explain each heading
without looking, and then write from that understanding.

## What was already in place

The private GKE cluster (`storytelling`, zonal `europe-west2-a`, three Spot
`e2-standard-2` nodes, private nodes, Artifact Registry, Workload Identity,
namespace `storytelling`, default-deny NetworkPolicy, ResourceQuota) is the
Task 2 “private cloud”. This application is the Task 3 system that runs on it.

Cost is the hard constraint ($220 credit). A regional on-demand cluster was
rejected because it would burn the credit in under a month. The zonal + Spot
shape (~$2.90/day for three nodes, plus the HTTPS load balancer and static
IP at roughly £20–40/month if you leave them up, plus Vertex calls) is the compromise: you can still show three
nodes, pod anti-affinity, and a node drain, but you do not have multi-zone
control-plane HA. That trade-off is worth being honest about.

## Components and what each is for

| Piece | Technology | Job |
| --- | --- | --- |
| Compute / orchestration | GKE Standard | Schedules containers, service discovery (DNS), rolling updates, HPA, PDB |
| Shared story state | etcd 3-member StatefulSet | Strongly consistent versioned log, leader lease |
| Messaging | NATS (core, not JetStream) | Propose / evaluate / generate / UI events; queue groups for scale-out |
| Orchestrator | Our Python process, 2 replicas | Only the leader runs the turn loop and CAS-commits |
| Agents | Four Deployments: plot, character, dialogue write; critic reviews and votes | Analyse, propose (writers only), peer-evaluate, adapt to live constraints |
| Unified front door | FastAPI gateway + static UI, GKE Ingress with HTTPS | One HTTPS URL for every user; SSE so new users get the latest state |
| Story generation | Gemini via AI Studio (`gemini-flash-lite-latest`), or mock | Optional per turn, with a daily cap and a Vertex fallback option |

## Coursework constraint: no open-source agent frameworks

Agents, the orchestrator, peer evaluation and turn coordination are our own
Python (`src/storytelling/agents.py` and `orchestrator.py`). We did not use
LangChain, LangGraph, CrewAI, AutoGen, Semantic Kernel, LlamaIndex, or
similar agent frameworks. FastAPI, etcd, NATS and the Vertex AI / Gemini
SDK are infrastructure and LLM client libraries, not agent frameworks.


**Story text: Google AI Studio (Gemini API) rather than Vertex AI, for this credit-funded project.**
Vertex AI rejected calls with a billing-eligibility error. The agents now default to
`LLM_BACKEND=aistudio` and `gemini-flash-lite-latest` (the latest Flash-Lite model
the free-tier key could actually call; full Flash models were listed but returned
503 high demand). The key is a Kubernetes Secret, not a file in the repo. Vertex
remains a switch (`LLM_BACKEND=vertex`). Call caps count only successful generations;
429s are retried with backoff, and mock text is used only after a failed call.

## Technology choices versus alternatives

**Container orchestration: GKE vs docker-compose on VMs vs Cloud Run vs Autopilot.**
The brief wants multiple nodes, dynamic scale, and fault tolerance. Compose on
VMs would work for a demo but you would have to invent scheduling, service
discovery, and healing. Cloud Run is a managed service, not “your” private
cloud, and sticky shared state is awkward. Autopilot is simpler but hides the
nodes you need to talk about. Standard GKE lets you show node spread and a drain.

**Shared state: etcd vs Redis vs Postgres vs in-memory gossip.**
- Redis is fast and familiar; with a single primary it is a CP-ish bottleneck,
  and Redis Cluster leans toward AP / eventual behaviour unless you are very
  careful. Easy to use, weaker “this is the narrative source of truth” story.
- Postgres (Cloud SQL, or Patroni) gives strong consistency and transactions,
  but it is heavier, costs more, and is another moving part. Fine in industry,
  noisy for a three-node coursework cluster.
- In-memory replication (CRDTs, gossip) is a good AP lecture example, but two
  users could see two different “latest” stories. Hard to defend for narrative
  coherence.
- etcd is what Kubernetes itself uses. Raft, linearizable reads, built-in
  leases, compare-and-swap. A 3-member StatefulSet with required anti-affinity
  puts one member on each node. If one node dies, quorum remains. That maps
  cleanly onto the brief.

**Messaging: NATS vs Redis Streams vs Kafka vs gRPC fan-out.**
Kafka is excellent and too much (brokers, disks, cost). Redis Streams would
have combined messaging with state and muddled the consistency story. gRPC
would couple agents to the orchestrator’s service endpoints and make scale-out
messier. NATS is small, has queue groups (extra agent replicas auto-share
work by subscribing to the same subject + group), and is easy to run as one
Deployment. We used *core* NATS, not JetStream: etcd is the durable log; if
NATS restarts mid-turn the orchestrator times out and the user retries. That
is a deliberate split of responsibilities.

**Leader election: etcd lease vs Kubernetes Lease vs a single orchestrator pod.**
A single replica is simple and is a single point of failure. Kubernetes Leases
work, but the brief asks for an etcd lease, and it is consistent with using
etcd as the coordination kernel. Two orchestrator pods campaign on
`/orchestrator/leader`; the lease is refreshed; on death the key expires and
the follower becomes leader.

**LLM: Vertex Gemini vs the public Gemini API vs a local model.**
Vertex would have kept the calls inside the same project, with Workload
Identity and no API key. `gemini-3.5-flash` is available as a single-region
endpoint in London. In practice this student billing account was not allowed
to use Vertex Gemini, so we switched the default to the free-tier Gemini API
in AI Studio and kept Vertex as an option. A local model would avoid usage
cost but does not fit these small nodes well, and would weaken the story in
the demo video. Mock mode is still there so load tests do not spend quota.

**Front door: LoadBalancer vs Ingress vs IAP vs ClusterIP + port-forward.**

The production front door (GKE Ingress, managed certificate, Cloud Endpoints DNS) is defined in `story-infra-repo`. This note records the design choice.

Port-forward is not a unified service for users. We first shipped a
passthrough Network LoadBalancer on HTTP (about $18/month). For a proper
HTTPS URL we moved the public entry to a GKE Ingress (external Application
Load Balancer) with a reserved global IP, a Google-managed certificate, and
a free Cloud Endpoints DNS name
(`story.endpoints.<project-id>.cloud.goog`). That still costs a load
balancer (typically two forwarding rules plus the static IP). IAP would add
Google-account login, which is more than this coursework demo needs.
The older HTTP LoadBalancer can be switched to ClusterIP once HTTPS is
confirmed, so only the Ingress stays public.

## CAP trade-off

CAP says a distributed system, during a partition, can keep consistency or
availability, not both.

We chose **CP (strong consistency)** for the story log.

- Why: the “global story state” has to be one story. If two orchestrators or
  two users could commit different turn 4s, narrative coherence is gone, and
  a late user could be handed the wrong plot. Compare-and-swap on
  `/stories/{id}/version` means exactly one commit wins for a given version.
- What we give up: if etcd loses quorum (two of the three members down),
  writes , and leader election , stop until quorum returns. The UI will error
  rather than invent a fork of the story. That is the availability cost.
- Partition inside a working quorum: a single node drain or a killed agent
  does *not* lose the log. The remaining etcd members still have a majority.
- Eventual consistency (AP) would be a defensible alternative for “typing
  indicators” or presence, not for the committed narrative. If you mention
  AP, be clear about *which* data would be allowed to diverge.

Reads of the story go to etcd (via any gateway replica). All gateways therefore
see the same committed state. SSE then pushes new commits live.

## Conflict resolution

A turn is not “whoever replies first”.

1. The leader publishes a propose task to the writing roles (plot, character,
   dialogue). Queue groups mean that if you have two plot pods, only one of
   them takes that job. The critic does not receive a propose task.
2. Each writing agent *analyses* the current story + live user constraints,
   then *proposes* a passage. Critic notes from the previous turn are included
   in that brief so the writers can act on them.
3. The leader publishes the set of proposals; every role, including the
   critic, *evaluates* them (score 0-10, optional critic veto, short rationale).
4. The leader computes a weighted average (critic has weight 1.5; a self-score
   is down-weighted). A critic veto subtracts from the score. Only plot,
   character and dialogue can win. A small bonus is given to the role that is
   the “focus” of this turn (those three in rotation) so the narrative does
   not always prefer the same voice in a tie.
5. The winner is CAS-committed. If the version moved (very rare; e.g. a
   stale leader), the commit is rejected and not overwritten.

Users can PATCH constraints mid-story. Agents read constraints on every
task, so the next analysis/proposal should adapt. That is the “changing
narrative requirements” requirement.

## Scaling and service discovery

- Horizontal Pod Autoscaler on each agent Deployment (CPU 70%, 1–3 replicas).
  In mock or light demos CPU may not rise enough to autoscale, so
  `scripts/scale-agents.sh` is the reliable demonstration.
- New replicas auto-join: writing roles subscribe to `tasks.propose.{role}`,
  every role subscribes to `tasks.evaluate.{role}` with a queue group, and they write a short-lived
  etcd heartbeat used only for the status UI. There is no manual registry.
- Kubernetes DNS names `etcd-0.etcd.storytelling.svc.cluster.local` and
  `nats.storytelling.svc.cluster.local` are how processes find state and the bus.
- The gateway is replicated and sitting behind one Service. Users do not
  care which replica they hit. New users receive a snapshot on SSE connect.

Throughput does not scale linearly with agent replicas for a *single* story,
because one turn waits for a proposal from each role and then a round of
votes. Extra replicas help when many stories are in flight (queue groups
share work) and for surviving a pod kill. The load-test charts at 1 / 3 / 6 replicas are there so we can talk about this in the evaluation.

## Fault tolerance and QoS

- Probes on every container. A pod that cannot reach etcd/NATS is not Ready.
- PDB: etcd `minAvailable: 2` (quorum), orchestrator and gateway
  `minAvailable: 1`, agents `maxUnavailable: 1` (so a drain can evict a
  1-replica agent).
- Orchestrator failover: kill the leader, the follower’s campaign succeeds
  when the lease expires (~8s).
- Node drain: one node at a time; etcd should stay at 2/3.
- Spot VMs can disappear underneath you , that is a cost trade-off, and a
  fair thing to mention as a limitation versus on-demand nodes.
- Requests/limits are sized to sit well inside the namespace ResourceQuota
  (8 CPU / 16Gi requests, 30 pods, 10 Deployments, 8 PVCs). QoS is Burstable
  so the small nodes can still bin-pack. etcd uses 4Gi `pd-standard` disks
  (a custom StorageClass; the cluster default is the dearer `pd-balanced`).

## Network

Baseline: default-deny, allow-within-namespace, allow-dns. The app adds
explicit etcd/NATS ingress, gateway ingress from the internet and Google
health-check ranges, and egress to the metadata server plus TCP/443 for
agents (Workload Identity, Vertex, and the AI Studio Gemini API). FQDN network policies were not used
because they are not enabled on this cluster; tightening 443 to Google
IP ranges would be a possible improvement.

## LLM caps (budget)

We first tried Vertex AI `gemini-3.5-flash` in London, with Workload
Identity and no API key in a Secret. On this student project the calls came
back 403: the billing account was not treated as eligible for Vertex Gemini,
even though the credit was in place. That is a billing policy issue, not a
missing IAM role.

So the default is now the free-tier Gemini API through Google AI Studio
(`LLM_BACKEND=aistudio`, model `gemini-flash-lite-latest`). We listed the
models the key can see; the full Flash models were there but returned 503
(high demand), and Flash-Lite answered reliably. The key is a Kubernetes
Secret, not a file in the repo. Vertex is still a switch
(`LLM_BACKEND=vertex`).

Limits: `MAX_OUTPUT_TOKENS=400`, a cluster-wide `LLM_RPM=10` (under the
usual free-tier rate), and `LLM_DAILY_CAP=80` successful calls, stored in
etcd. Failed calls do not count against the cap. 429s are retried with
backoff; after that we use stand-in text and record it on `/api/status`.
A turn only calls the model when the request sets `use_llm=true`. Load
tests stay in mock mode. The UI has a "Write with Gemini" checkbox.

## Limitations worth discussing

- Zonal cluster: node spread is across machines, not zones or regions.
- NATS is a single replica; a NATS restart drops in-flight turns (etcd is
  safe). A 3-node NATS cluster would be the production hardening.
- The orchestrator is still a single *active* leader (active/standby). It can
  run multiple stories concurrently, but one slow story does not use a second
  committer.
- Evaluations in mock mode are deterministic-ish; they demonstrate the
  protocol, not literary judgement.
- The HTTPS Ingress is public. Lock it down for anything beyond coursework.


