"""Orchestrator: only the etcd-elected leader commits turns.

Flow for each requested turn:
  1. Read the latest story snapshot from etcd (linearizable).
  2. Ask the writing roles (plot, character, dialogue) to propose (NATS, queue groups).
  3. Ask every role, including the critic, to evaluate those proposals.
  4. Resolve conflicts (weighted scores, critic veto). The critic never wins a turn.
  5. CAS-commit the winner onto the versioned etcd log.
  6. Publish a story event so the UI and other users see the same state.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections import defaultdict

from .bus import NatsBus
from .config import Settings
from .election import LeaderElector
from .mock import strip_fallback_tags
from .models import WRITER_ROLES, GenerateCommand, StoryEntry, StoryEvent
from .state import EtcdStore

log = logging.getLogger("storytelling.orchestrator")

ROLE_WEIGHT = {"plot": 1.0, "character": 1.0, "dialogue": 1.0, "critic": 1.5}
TURN_FOCUS = list(WRITER_ROLES)


class OrchestratorRuntime:
    def __init__(self, settings: Settings, store: EtcdStore, bus: NatsBus, elector: LeaderElector):
        self.settings = settings
        self.store = store
        self.bus = bus
        self.elector = elector
        self._inflight: set[str] = set()

    async def start(self) -> None:
        await self.bus.subscribe("commands.generate", self._on_command)
        log.info("orchestrator listening as %s", self.settings.pod_name)

    async def _on_command(self, data: bytes) -> None:
        if not self.elector.is_leader:
            return
        cmd = GenerateCommand.model_validate_json(data)
        asyncio.create_task(self._run_command(cmd), name=f"gen-{cmd.story_id}")

    async def _run_command(self, cmd: GenerateCommand) -> None:
        if cmd.story_id in self._inflight:
            log.info("skip overlapping generate for %s", cmd.story_id)
            return
        self._inflight.add(cmd.story_id)
        try:
            for _ in range(max(1, cmd.turns)):
                await self._run_turn(cmd)
        except Exception as exc:
            log.exception("generate failed for %s", cmd.story_id)
            try:
                meta = await asyncio.to_thread(self.store.get_meta, cmd.story_id)
                if meta:
                    meta.status = "error"
                    meta.last_error = str(exc)
                    await asyncio.to_thread(self.store.put_meta, meta)
                    await self.bus.publish_event(
                        StoryEvent(type="error", story_id=cmd.story_id, request_id=cmd.request_id, payload={"error": str(exc)})
                    )
            except Exception:
                log.exception("failed to record error status")
        finally:
            self._inflight.discard(cmd.story_id)

    async def _run_turn(self, cmd: GenerateCommand) -> None:
        meta = await asyncio.to_thread(self.store.get_meta, cmd.story_id)
        if meta is None:
            log.warning("generate for missing story %s", cmd.story_id)
            return
        meta.status = "generating"
        meta.last_error = ""
        await asyncio.to_thread(self.store.put_meta, meta)
        await self.bus.publish_event(
            StoryEvent(type="turn_started", story_id=cmd.story_id, request_id=cmd.request_id, payload={"version": meta.version})
        )

        request_id = cmd.request_id or str(uuid.uuid4())[:8]
        # Unique id per turn so later turns of a multi-turn command don't mix replies.
        turn_req = f"{request_id}-{meta.version + 1}"
        use_llm = cmd.use_llm
        propose_t = self.settings.mock_propose_timeout_s if not use_llm else self.settings.propose_timeout_s
        eval_t = self.settings.mock_evaluate_timeout_s if not use_llm else self.settings.evaluate_timeout_s

        proposals = await self._collect_proposals(cmd.story_id, turn_req, use_llm, propose_t)
        if not proposals:
            raise RuntimeError("no agent proposals arrived; check agent pods and NATS")

        await self.bus.publish_event(
            StoryEvent(
                type="proposals",
                story_id=cmd.story_id,
                request_id=turn_req,
                payload={"count": len(proposals), "roles": [p["role"] for p in proposals]},
            )
        )

        evaluations = await self._collect_evaluations(cmd.story_id, turn_req, use_llm, proposals, eval_t)
        winner, scored = self._resolve(proposals, evaluations, focus=TURN_FOCUS[meta.version % len(TURN_FOCUS)])
        winner["content"] = strip_fallback_tags(winner.get("content") or "")
        winner["analysis"] = strip_fallback_tags(winner.get("analysis") or "")
        meta.critic_feedback = self._critic_feedback(winner, evaluations)
        entry = StoryEntry(
            seq=meta.version + 1,
            role=winner["role"],
            author_pod=winner["author_pod"],
            content=winner["content"],
            analysis=winner.get("analysis") or "",
            proposal_id=winner["proposal_id"],
            votes=scored[winner["proposal_id"]]["votes"],
            score=scored[winner["proposal_id"]]["score"],
            committed_by=self.settings.pod_name,
        )
        committed = await asyncio.to_thread(self.store.cas_commit, cmd.story_id, meta.version, entry, meta)
        if not committed:
            # Rare: version moved. Re-read; do not clobber the other commit.
            log.warning("CAS conflict on %s v%s; skipping this turn", cmd.story_id, meta.version)
            await self.bus.publish_event(
                StoryEvent(type="cas_conflict", story_id=cmd.story_id, request_id=turn_req, payload={"version": meta.version})
            )
            return

        await self.bus.publish_event(
            StoryEvent(
                type="committed",
                story_id=cmd.story_id,
                request_id=turn_req,
                payload={
                    "entry": json.loads(entry.model_dump_json()),
                    "version": meta.version,
                    "focus": TURN_FOCUS[(meta.version - 1) % len(TURN_FOCUS)],
                    "leader": self.settings.pod_name,
                },
            )
        )
        log.info("committed story=%s v%s role=%s score=%.2f", cmd.story_id, meta.version, entry.role, entry.score)

    async def _collect_proposals(self, story_id: str, request_id: str, use_llm: bool, timeout: float) -> list[dict]:
        collected: list[dict] = []
        got = asyncio.Event()

        async def _handler(data: bytes) -> None:
            proposal = json.loads(data)
            collected.append(proposal)
            roles = {p["role"] for p in collected if p.get("role") in WRITER_ROLES}
            if len(roles) >= len(WRITER_ROLES):
                got.set()

        sub = await self.bus.subscribe(f"proposals.{request_id}", _handler)
        agents = await asyncio.to_thread(self.store.list_agents)
        await self.bus.publish_proposal_task(
            {"request_id": request_id, "story_id": story_id, "use_llm": use_llm, "role": "all", "agents_seen": len(agents)}
        )
        try:
            await asyncio.wait_for(got.wait(), timeout=timeout)
        except TimeoutError:
            pass
        try:
            await sub.unsubscribe()
        except Exception:
            pass
        # Keep the last proposal per role (queue groups should already have given one each).
        by_role: dict[str, dict] = {}
        for p in collected:
            by_role[p["role"]] = p
        return list(by_role.values()) or collected

    async def _collect_evaluations(
        self, story_id: str, request_id: str, use_llm: bool, proposals: list[dict], timeout: float
    ) -> list[dict]:
        collected: list[dict] = []
        expected = max(1, len(proposals)) * 4  # up to 4 roles scoring each proposal
        done = asyncio.Event()

        async def _handler(data: bytes) -> None:
            collected.append(json.loads(data))
            if len(collected) >= expected:
                done.set()

        sub = await self.bus.subscribe(f"evaluations.{request_id}", _handler)
        await self.bus.publish_evaluate_task(
            {"request_id": request_id, "story_id": story_id, "use_llm": use_llm, "proposals": proposals}
        )
        try:
            await asyncio.wait_for(done.wait(), timeout=timeout)
        except TimeoutError:
            pass
        try:
            await sub.unsubscribe()
        except Exception:
            pass
        return collected

    def _critic_feedback(self, winner: dict, evaluations: list[dict]) -> str:
        notes = []
        for ev in evaluations:
            if ev.get("evaluator_role") != "critic":
                continue
            if ev.get("proposal_id") != winner.get("proposal_id"):
                continue
            text = (ev.get("rationale") or "").strip()
            if text:
                notes.append(text)
        return " ".join(notes)[:400]

    def _resolve(self, proposals: list[dict], evaluations: list[dict], focus: str) -> tuple[dict, dict]:
        writers = [p for p in proposals if p.get("role") in WRITER_ROLES]
        if not writers:
            raise RuntimeError("no writing-role proposals arrived; the critic cannot be the story author")
        by_id = {p["proposal_id"]: p for p in writers}
        votes: dict[str, list[dict]] = defaultdict(list)
        for ev in evaluations:
            votes[ev["proposal_id"]].append(ev)

        scored: dict[str, dict] = {}
        for pid, proposal in by_id.items():
            evs = votes.get(pid, [])
            if evs:
                weighted = 0.0
                weight = 0.0
                for ev in evs:
                    w = ROLE_WEIGHT.get(ev["evaluator_role"], 1.0)
                    # Slightly down-weight a self-score so peer review leads.
                    if ev["evaluator_pod"] == proposal.get("author_pod"):
                        w *= 0.5
                    weighted += ev["score"] * w
                    weight += w
                score = weighted / weight if weight else 0.0
            else:
                score = 5.0
            vetoed = any(ev.get("veto") and ev.get("evaluator_role") == "critic" for ev in evs)
            if vetoed:
                score -= 3.0
            if proposal.get("role") == focus:
                score += 0.4  # light tie-break towards the turn's focus role
            scored[pid] = {"score": score, "votes": evs, "vetoed": vetoed}

        # Highest score wins; vetoed proposals lose unless everything was vetoed.
        ranked = sorted(by_id.values(), key=lambda p: scored[p["proposal_id"]]["score"], reverse=True)
        for candidate in ranked:
            if not scored[candidate["proposal_id"]]["vetoed"]:
                return candidate, scored
        return ranked[0], scored
