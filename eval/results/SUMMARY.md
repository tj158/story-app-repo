# Evaluation results (26 Nov 2026, times in the log files)

Load tests used 6 concurrent users, MOCK turns only (`use_llm=false`), against
`http://<gateway-load-balancer-ip>`. Charts: `latency_throughput.png`.

| Agent replicas | Roles present | Completed turns | Throughput (turns/s) | Turn p50 (s) | Turn p95 (s) | Errors |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | plot only | 6/6 | 0.754 | 7.39 | 7.42 | 0 |
| 3 | plot, character, dialogue | 6/6 | 0.750 | 7.39 | 7.43 | 0 |
| 6 | all four roles (2+2+1+1) | 6/6 | 5.199 | 0.59 | 0.61 | 0 |

Create/get/request_turn latencies were ~80–180 ms in every run. Almost all of
the 7.4 s at 1 and 3 replicas is the orchestrator waiting for missing roles
until the propose (4 s) and evaluate (3 s) mock timeouts fire. Once all four
roles are present, a mock turn finishes in about 0.6 s and the six concurrent
stories complete in parallel. Extra replicas help when every role is staffed
and when many stories run at once; they do not speed up a turn that is still
waiting for a missing role.

A short real-LLM run (story `864ea289`, two turns, “Use Gemini”) is in
`real-llm-story.txt`. Many Vertex calls returned HTTP 403: “Access requires an
eligible paid billing account in a supported region”. The daily cap counter
still went to 32 (the increment happens before the call). Agents fell back to
mock text. Mid-story constraint PATCH did persist after the CAS fix.

Fault-tolerance scripts: `kill-agent.txt`, `kill-leader.txt`, `drain-node.txt`.
