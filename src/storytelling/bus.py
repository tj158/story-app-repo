"""NATS messaging: proposals, evaluations, commands, and UI events."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable

import nats
from nats.aio.client import Client as NatsClient
from nats.aio.subscription import Subscription

from .models import ALL_ROLES, WRITER_ROLES, Evaluation, GenerateCommand, Proposal, StoryEvent

log = logging.getLogger("storytelling.bus")

Handler = Callable[[bytes], Awaitable[None]]


class NatsBus:
    def __init__(self, url: str):
        self.url = url
        self.nc: NatsClient | None = None
        self._subs: list[Subscription] = []

    async def connect(self) -> None:
        self.nc = await nats.connect(
            servers=[self.url],
            name="storytelling",
            reconnect_time_wait=1,
            max_reconnect_attempts=-1,
        )
        log.info("connected to NATS at %s", self.url)

    @property
    def client(self) -> NatsClient:
        if self.nc is None or self.nc.is_closed:
            raise RuntimeError("NATS is not connected")
        return self.nc

    def healthy(self) -> bool:
        return self.nc is not None and self.nc.is_connected

    async def close(self) -> None:
        for sub in self._subs:
            try:
                await sub.unsubscribe()
            except Exception:
                pass
        if self.nc is not None:
            await self.nc.drain()

    async def subscribe(self, subject: str, handler: Handler, queue: str | None = None) -> Subscription:
        async def _cb(msg):
            try:
                await handler(msg.data)
            except Exception:
                log.exception("handler failed for %s", subject)

        sub = await self.client.subscribe(subject, queue=queue or "", cb=_cb)
        self._subs.append(sub)
        log.info("subscribed to %s queue=%s", subject, queue)
        return sub

    async def publish(self, subject: str, payload: dict | str | bytes) -> None:
        if isinstance(payload, (dict, list)):
            data = json.dumps(payload).encode()
        elif isinstance(payload, str):
            data = payload.encode()
        else:
            data = payload
        await self.client.publish(subject, data)

    async def publish_command(self, cmd: GenerateCommand) -> None:
        await self.publish("commands.generate", cmd.model_dump())

    async def publish_proposal_task(self, task: dict) -> None:
        # One subject per role so queue groups do not steal work from other roles.
        role = task.get("role") or "all"
        if role == "all":
            # Only plot, character and dialogue write story turns.
            for r in WRITER_ROLES:
                await self.publish(f"tasks.propose.{r}", task | {"role": r})
        else:
            await self.publish(f"tasks.propose.{role}", task)

    async def publish_evaluate_task(self, task: dict) -> None:
        # Every role, including the critic, scores the writing proposals.
        for role in ALL_ROLES:
            await self.publish(f"tasks.evaluate.{role}", task)

    async def publish_proposal(self, proposal: Proposal) -> None:
        await self.publish(f"proposals.{proposal.request_id}", proposal.model_dump())

    async def publish_evaluation(self, ev: Evaluation) -> None:
        await self.publish(f"evaluations.{ev.request_id}", ev.model_dump())

    async def publish_event(self, event: StoryEvent) -> None:
        await self.publish(f"events.story.{event.story_id}", event.model_dump())
        await self.publish("events.story.*".replace("*", "all"), event.model_dump())
