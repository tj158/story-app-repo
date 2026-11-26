"""Role-specialised agents that propose and peer-evaluate story turns.

Each process has AGENT_ROLE in {plot, character, dialogue, critic}.
Scaled replicas of the same role share a NATS queue group, so extra
pods auto-join and share work without a central registry (they also
write an etcd heartbeat so the UI can show who is alive and on which
node).
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid

from .bus import NatsBus
from .config import Settings
from .llm import LLM
from .models import Evaluation, Proposal
from .state import EtcdStore

log = logging.getLogger("storytelling.agents")

ROLE_INSTRUCTIONS = {
    "plot": "You are the plot agent. Advance the story: cause and effect, stakes, and the next turning point. Do not write long dialogue.",
    "character": "You are the character agent. Deepen motivation, relationships, and interior change. Keep plot movement modest.",
    "dialogue": "You are the dialogue agent. Write a short scene of spoken exchange that reveals character and moves the moment forward.",
    "critic": "You are the critic/refiner. Propose a tighter rewrite of the latest direction: fix incoherence, cliché, or constraint drift. Be concrete.",
}


def _story_brief(snapshot: dict) -> str:
    meta = snapshot["meta"]
    constraints = meta.get("constraints") or {}
    entries = snapshot.get("entries") or []
    recent = entries[-6:]
    narrative = "\n\n".join(f"[{e['seq']} {e['role']}] {e['content']}" for e in recent) or "(The story has not started.)"
    return (
        f"Title: {meta.get('title')}\n"
        f"Premise: {meta.get('premise')}\n"
        f"User goals: {constraints.get('goals') or '(none)'}\n"
        f"Style: {constraints.get('style') or '(none)'}\n"
        f"Tone: {constraints.get('tone') or '(none)'}\n"
        f"Banned: {constraints.get('banned') or '(none)'}\n"
        f"Notes: {constraints.get('notes') or '(none)'}\n"
        f"Turn: {meta.get('turn_count', 0)}\n\n"
        f"Story so far:\n{narrative}\n"
    )


class AgentRuntime:
    def __init__(self, settings: Settings, store: EtcdStore, bus: NatsBus, llm: LLM):
        self.settings = settings
        self.store = store
        self.bus = bus
        self.llm = llm
        self.role = settings.role
        self._lease = None

    async def start(self) -> None:
        self._lease = await asyncio.to_thread(self.store.grant_lease, 15)
        await self._heartbeat()
        await self.bus.subscribe(
            f"tasks.propose.{self.role}",
            self._on_propose,
            queue=f"agents-{self.role}",
        )
        await self.bus.subscribe(
            f"tasks.evaluate.{self.role}",
            self._on_evaluate,
            queue=f"agents-{self.role}",
        )
        asyncio.create_task(self._heartbeat_loop(), name="agent-heartbeat")
        log.info("agent ready role=%s pod=%s node=%s", self.role, self.settings.pod_name, self.settings.node_name)

    async def _heartbeat_loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self._lease.refresh)
                await self._heartbeat()
            except Exception:
                log.exception("heartbeat failed; granting a new lease")
                try:
                    self._lease = await asyncio.to_thread(self.store.grant_lease, 15)
                    await self._heartbeat()
                except Exception:
                    log.exception("re-lease failed")
            await asyncio.sleep(5)

    async def _heartbeat(self) -> None:
        await asyncio.to_thread(
            self.store.put_agent_heartbeat,
            self.settings.pod_name,
            self.role,
            self.settings.node_name,
            self._lease.id,
        )

    async def _on_propose(self, data: bytes) -> None:
        task = json.loads(data)
        story_id = task["story_id"]
        request_id = task["request_id"]
        use_llm = bool(task.get("use_llm"))
        snap = await asyncio.to_thread(self.store.snapshot, story_id)
        if snap is None:
            log.warning("propose skipped; story %s missing", story_id)
            return
        brief = _story_brief(json.loads(snap.model_dump_json()))
        prompt = (
            f"{ROLE_INSTRUCTIONS[self.role]}\n\n"
            f"{brief}\n"
            "First, briefly analyse what the story needs next from your role, "
            "especially any new or changed user constraints. "
            "Then propose the next short passage (80-160 words). "
            "Format exactly as:\nANALYSIS:\n...\nPROPOSAL:\n...\n"
        )
        text, used = await self.llm.generate(role=self.role, kind="propose", prompt=prompt, use_llm=use_llm)
        analysis, content = _split_analysis(text)
        proposal = Proposal(
            proposal_id=str(uuid.uuid4())[:8],
            request_id=request_id,
            story_id=story_id,
            role=self.role,
            author_pod=self.settings.pod_name,
            node_name=self.settings.node_name,
            analysis=analysis,
            content=content,
            used_llm=used,
        )
        await self.bus.publish_proposal(proposal)
        log.info("proposed role=%s story=%s used_llm=%s", self.role, story_id, used)

    async def _on_evaluate(self, data: bytes) -> None:
        task = json.loads(data)
        story_id = task["story_id"]
        request_id = task["request_id"]
        use_llm = bool(task.get("use_llm"))
        proposals = task.get("proposals") or []
        snap = await asyncio.to_thread(self.store.snapshot, story_id)
        brief = _story_brief(json.loads(snap.model_dump_json())) if snap else ""
        for p in proposals:
            if p.get("author_pod") == self.settings.pod_name:
                # Still evaluate own work, but note it; peer review includes self-score at lower weight later.
                pass
            prompt = (
                f"{ROLE_INSTRUCTIONS[self.role]}\n\n{brief}\n"
                f"Evaluate this {p.get('role')} proposal for coherence, constraint fit, and quality.\n"
                f"Analysis from author: {p.get('analysis')}\n"
                f"Proposal:\n{p.get('content')}\n\n"
                "Reply as:\nSCORE: <0-10>\nVETO: <yes/no>\nRATIONALE: <one or two sentences>\n"
            )
            text, _used = await self.llm.generate(role=self.role, kind="evaluate", prompt=prompt, use_llm=use_llm)
            score, veto, rationale = _parse_eval(text, p, self.role)
            ev = Evaluation(
                request_id=request_id,
                story_id=story_id,
                proposal_id=p["proposal_id"],
                evaluator_role=self.role,
                evaluator_pod=self.settings.pod_name,
                score=score,
                rationale=rationale,
                veto=veto,
            )
            await self.bus.publish_evaluation(ev)


def _split_analysis(text: str) -> tuple[str, str]:
    upper = text
    if "PROPOSAL:" in upper:
        pre, _, post = upper.partition("PROPOSAL:")
        analysis = pre.replace("ANALYSIS:", "").strip()
        return analysis or "Role analysis complete.", post.strip() or text.strip()
    if "ANALYSIS:" in upper:
        return upper.split("ANALYSIS:", 1)[-1].strip(), text.strip()
    return "Role analysis complete.", text.strip()


def _parse_eval(text: str, proposal: dict, role: str) -> tuple[float, bool, str]:
    score = 7.0
    veto = False
    rationale = text.strip()[:400]
    for line in text.splitlines():
        line_s = line.strip()
        if line_s.upper().startswith("SCORE:"):
            raw = line_s.split(":", 1)[1].strip().split()[0].replace("/10", "")
            try:
                score = max(0.0, min(10.0, float(raw)))
            except ValueError:
                pass
        elif line_s.upper().startswith("VETO:"):
            veto = line_s.split(":", 1)[1].strip().lower().startswith("y")
        elif line_s.upper().startswith("RATIONALE:"):
            rationale = line_s.split(":", 1)[1].strip()
    # Mock path: deterministic, slightly prefer on-role proposals so the loop is stable.
    if "Coherent and on-role" in text:
        score = 8.0 if proposal.get("role") == role or role == "critic" else 7.2
        if role == "critic" and proposal.get("role") == "critic":
            score = 7.4
        veto = False
        rationale = text.strip()[:400]
    return score, veto, rationale
