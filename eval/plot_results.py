#!/usr/bin/env python3
"""Build comparison charts from loadtest JSON files."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main() -> None:
    paths = [Path(p) for p in sys.argv[1:]]
    if not paths:
        raise SystemExit("usage: plot_results.py run-1.json run-3.json run-6.json")
    runs = [json.loads(p.read_text()) for p in paths]
    runs.sort(key=lambda r: r["agents"])
    agents = [r["agents"] for r in runs]
    out = paths[0].parent

    def metric(run, name, field):
        for s in run["summaries"]:
            if s["name"] == name:
                return s[field]
        return 0

    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2))
    axes[0].plot(agents, [metric(r, "turn_complete", "p50_s") for r in runs], marker="o", label="p50")
    axes[0].plot(agents, [metric(r, "turn_complete", "p95_s") for r in runs], marker="o", label="p95")
    axes[0].set_xlabel("Agent replicas")
    axes[0].set_ylabel("Turn completion latency (s)")
    axes[0].set_title("Mock-mode turn latency")
    axes[0].legend()
    axes[0].grid(True, alpha=0.3)

    axes[1].plot(agents, [r["throughput_turns_per_s"] for r in runs], marker="o", color="#8c2f1b")
    axes[1].set_xlabel("Agent replicas")
    axes[1].set_ylabel("Completed turns / s")
    axes[1].set_title("Mock-mode throughput")
    axes[1].grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "latency_throughput.png", dpi=140)
    print("wrote", out / "latency_throughput.png")


if __name__ == "__main__":
    main()
