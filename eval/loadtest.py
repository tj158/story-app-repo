#!/usr/bin/env python3
"""Concurrent-user load test against the gateway (MOCK turns only)."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import statistics
import time
from dataclasses import dataclass, asdict
from pathlib import Path

import httpx

PREMISE = (
    "A lighthouse keeper finds the lamp rotating the wrong way, and the ships "
    "in the bay begin to answer with the same signal."
)


@dataclass
class Sample:
    name: str
    ok: bool
    latency_s: float
    status: int
    detail: str = ""


async def wait_for_turns(client: httpx.AsyncClient, story_id: str, want: int, timeout: float) -> tuple[bool, float, str]:
    start = time.perf_counter()
    status = "timeout"
    while time.perf_counter() - start < timeout:
        try:
            r = await client.get(f"/api/stories/{story_id}")
            if r.status_code == 200:
                count = r.json()["meta"]["turn_count"]
                st = r.json()["meta"]["status"]
                if count >= want:
                    return True, time.perf_counter() - start, "committed"
                if st == "error":
                    return False, time.perf_counter() - start, r.json()["meta"].get("last_error") or "error"
        except httpx.HTTPError as exc:
            status = str(exc)
        await asyncio.sleep(0.4)
    return False, time.perf_counter() - start, status


async def user_flow(client: httpx.AsyncClient, idx: int, timeout: float) -> list[Sample]:
    samples: list[Sample] = []
    t0 = time.perf_counter()
    try:
        r = await client.post(
            "/api/stories",
            json={"title": f"Load {idx}", "premise": PREMISE, "constraints": {"goals": "Be brief"}},
        )
        latency = time.perf_counter() - t0
        samples.append(Sample("create_story", r.status_code == 201, latency, r.status_code))
        if r.status_code != 201:
            return samples
        story_id = r.json()["id"]
    except httpx.HTTPError as exc:
        samples.append(Sample("create_story", False, time.perf_counter() - t0, 0, str(exc)))
        return samples

    t1 = time.perf_counter()
    try:
        r = await client.get(f"/api/stories/{story_id}")
        samples.append(Sample("get_story", r.status_code == 200, time.perf_counter() - t1, r.status_code))
    except httpx.HTTPError as exc:
        samples.append(Sample("get_story", False, time.perf_counter() - t1, 0, str(exc)))

    t2 = time.perf_counter()
    try:
        r = await client.post(f"/api/stories/{story_id}/turns", json={"turns": 1, "use_llm": False})
        accepted = r.status_code == 200 and r.json().get("accepted")
        samples.append(Sample("request_turn", bool(accepted), time.perf_counter() - t2, r.status_code, r.text[:200]))
    except httpx.HTTPError as exc:
        samples.append(Sample("request_turn", False, time.perf_counter() - t2, 0, str(exc)))
        return samples

    ok, latency, detail = await wait_for_turns(client, story_id, 1, timeout)
    samples.append(Sample("turn_complete", ok, latency, 200 if ok else 0, detail))
    return samples


async def run(base: str, users: int, timeout: float) -> list[Sample]:
    limits = httpx.Timeout(30.0, read=30.0)
    async with httpx.AsyncClient(base_url=base, timeout=limits) as client:
        health = await client.get("/readyz")
        health.raise_for_status()
        results = await asyncio.gather(*[user_flow(client, i, timeout) for i in range(users)])
    return [s for batch in results for s in batch]


def summarise(samples: list[Sample], name: str) -> dict:
    chosen = [s for s in samples if s.name == name]
    lats = [s.latency_s for s in chosen]
    oks = [s for s in chosen if s.ok]
    def pct(p):
        if not lats:
            return 0.0
        ordered = sorted(lats)
        i = min(len(ordered) - 1, max(0, int(round((p / 100) * (len(ordered) - 1)))))
        return ordered[i]
    return {
        "name": name,
        "n": len(chosen),
        "ok": len(oks),
        "errors": len(chosen) - len(oks),
        "p50_s": pct(50),
        "p95_s": pct(95),
        "mean_s": statistics.mean(lats) if lats else 0.0,
        "min_s": min(lats) if lats else 0.0,
        "max_s": max(lats) if lats else 0.0,
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--base", required=True)
    p.add_argument("--users", type=int, default=6)
    p.add_argument("--agents", type=int, required=True)
    p.add_argument("--timeout", type=float, default=90)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()

    wall0 = time.perf_counter()
    samples = asyncio.run(run(args.base.rstrip("/"), args.users, args.timeout))
    wall = time.perf_counter() - wall0
    completes = [s for s in samples if s.name == "turn_complete" and s.ok]
    throughput = len(completes) / wall if wall else 0.0
    rows = [summarise(samples, n) for n in ("create_story", "get_story", "request_turn", "turn_complete")]
    payload = {
        "agents": args.agents,
        "users": args.users,
        "wall_s": wall,
        "completed_turns": len(completes),
        "throughput_turns_per_s": throughput,
        "summaries": rows,
        "samples": [asdict(s) for s in samples],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, indent=2))
    csv_path = args.out.with_suffix(".csv")
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) + ["agents", "users", "throughput_turns_per_s", "wall_s"])
        w.writeheader()
        for row in rows:
            w.writerow({**row, "agents": args.agents, "users": args.users, "throughput_turns_per_s": throughput, "wall_s": wall})
    print(json.dumps({k: payload[k] for k in payload if k != "samples"}, indent=2))


if __name__ == "__main__":
    main()
