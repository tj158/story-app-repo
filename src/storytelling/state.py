"""Strongly consistent story state on a 3-member etcd Raft cluster.

Commits use etcd transactions (compare-and-swap on a per-story version
key). If two leaders ever raced, only one commit would succeed; the
loser retries after a re-read. This is the CP side of the CAP trade-off.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable

import etcd3

from .models import Constraints, StoryEntry, StoryMeta, StorySnapshot

log = logging.getLogger("storytelling.state")

LEADER_KEY = "/orchestrator/leader"
LLM_DAY_PREFIX = "/llm/daily/"
AGENT_PREFIX = "/agents/"


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _meta_key(story_id: str) -> str:
    return f"/stories/{story_id}/meta"


def _version_key(story_id: str) -> str:
    return f"/stories/{story_id}/version"


def _entry_key(story_id: str, seq: int) -> str:
    return f"/stories/{story_id}/entries/{seq:08d}"


def _lock_key(story_id: str) -> str:
    return f"/stories/{story_id}/lock"


class EtcdStore:
    def __init__(self, endpoints: list[str]):
        self.endpoints = endpoints
        self._client: etcd3.Etcd3Client | None = None
        self._lock = threading.Lock()

    def connect(self) -> etcd3.Etcd3Client:
        last_error: Exception | None = None
        for endpoint in self.endpoints:
            host, _, port = endpoint.partition(":")
            port_i = int(port or "2379")
            try:
                client = etcd3.client(host=host, port=port_i, timeout=5)
                # Cheap liveness check.
                client.status()
                self._client = client
                log.info("connected to etcd %s:%s", host, port_i)
                return client
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                log.warning("etcd %s:%s not reachable: %s", host, port_i, exc)
        raise RuntimeError(f"no etcd endpoint reachable: {last_error}")

    @property
    def client(self) -> etcd3.Etcd3Client:
        if self._client is None:
            return self.connect()
        return self._client

    def reconnect(self) -> etcd3.Etcd3Client:
        with self._lock:
            self._client = None
            return self.connect()

    def _call(self, fn: Callable, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            self.reconnect()
            return fn(*args, **kwargs)

    def healthy(self) -> bool:
        try:
            self.client.status()
            return True
        except Exception:
            try:
                self.reconnect()
                self.client.status()
                return True
            except Exception:
                return False

    # ----- stories -----

    def create_story(self, story_id: str, title: str, premise: str, constraints: Constraints) -> StoryMeta:
        now = _utc()
        meta = StoryMeta(
            id=story_id,
            title=title,
            premise=premise,
            constraints=constraints,
            version=0,
            status="idle",
            created_at=now,
            updated_at=now,
            turn_count=0,
        )
        txn = self.client
        ok, _ = self._call(
            txn.transaction,
            compare=[txn.transactions.create(_meta_key(story_id)) == 0],
            success=[
                txn.transactions.put(_meta_key(story_id), meta.model_dump_json()),
                txn.transactions.put(_version_key(story_id), "0"),
            ],
            failure=[],
        )
        if not ok:
            raise ValueError(f"story {story_id} already exists")
        return meta

    def get_meta(self, story_id: str) -> StoryMeta | None:
        raw, _ = self._call(self.client.get, _meta_key(story_id))
        if raw is None:
            return None
        return StoryMeta.model_validate_json(raw)

    def put_meta(self, meta: StoryMeta) -> None:
        meta.updated_at = _utc()
        self._call(self.client.put, _meta_key(meta.id), meta.model_dump_json())

    def list_stories(self) -> list[StoryMeta]:
        stories: list[StoryMeta] = []
        for raw, kv in self._call(self.client.get_prefix, "/stories/"):
            key = kv.key.decode() if kv and kv.key else ""
            if key.endswith("/meta") and raw:
                try:
                    stories.append(StoryMeta.model_validate_json(raw))
                except Exception:
                    log.exception("skipping bad meta at %s", key)
        stories.sort(key=lambda s: s.updated_at, reverse=True)
        return stories

    def list_entries(self, story_id: str) -> list[StoryEntry]:
        entries: list[StoryEntry] = []
        prefix = f"/stories/{story_id}/entries/"
        for raw, kv in self._call(self.client.get_prefix, prefix):
            if raw:
                entries.append(StoryEntry.model_validate_json(raw))
        entries.sort(key=lambda e: e.seq)
        return entries

    def snapshot(self, story_id: str) -> StorySnapshot | None:
        meta = self.get_meta(story_id)
        if meta is None:
            return None
        return StorySnapshot(meta=meta, entries=self.list_entries(story_id))

    def update_constraints(self, story_id: str, constraints: Constraints) -> StoryMeta:
        meta = self.get_meta(story_id)
        if meta is None:
            raise KeyError(story_id)
        meta.constraints = constraints
        self.put_meta(meta)
        return meta

    def cas_commit(self, story_id: str, expected_version: int, entry: StoryEntry, meta: StoryMeta) -> bool:
        """Atomically append an entry if the story version still matches.

        Compare-and-swap on /stories/{id}/version. Returns False on conflict
        so the caller can re-read and retry.
        """
        client = self.client
        version_key = _version_key(story_id)
        new_version = expected_version + 1
        # Re-read meta so a mid-turn constraints PATCH is not clobbered.
        latest = self.get_meta(story_id) or meta
        latest.version = new_version
        latest.turn_count = new_version
        latest.status = "idle"
        latest.last_error = ""
        latest.updated_at = _utc()
        entry.seq = new_version
        entry.committed_at = latest.updated_at
        ok, _ = self._call(
            client.transaction,
            compare=[client.transactions.value(version_key) == str(expected_version).encode()],
            success=[
                client.transactions.put(version_key, str(new_version)),
                client.transactions.put(_entry_key(story_id, new_version), entry.model_dump_json()),
                client.transactions.put(_meta_key(story_id), latest.model_dump_json()),
            ],
            failure=[],
        )
        return bool(ok)

    # ----- leader / agents / caps -----

    def get_leader(self) -> str | None:
        raw, _ = self._call(self.client.get, LEADER_KEY)
        return raw.decode() if raw else None

    def put_agent_heartbeat(self, pod: str, role: str, node: str, lease_id: int) -> None:
        payload = json.dumps({"pod": pod, "role": role, "node": node, "ts": _utc()})
        self._call(self.client.put, f"{AGENT_PREFIX}{pod}", payload, lease=lease_id)

    def list_agents(self) -> list[dict[str, Any]]:
        agents: list[dict[str, Any]] = []
        for raw, kv in self._call(self.client.get_prefix, AGENT_PREFIX):
            if raw:
                try:
                    agents.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue
        return agents

    def grant_lease(self, ttl: int):
        return self._call(self.client.lease, ttl)

    def increment_llm_daily(self, cap: int) -> tuple[int, bool]:
        """Increment today's Vertex call counter. Returns (count, allowed)."""
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        key = f"{LLM_DAY_PREFIX}{day}"
        client = self.client
        raw, _ = self._call(client.get, key)
        current = int(raw.decode()) if raw else 0
        if current >= cap:
            return current, False
        nxt = current + 1
        ok, _ = self._call(
            client.transaction,
            compare=([client.transactions.value(key) == raw] if raw is not None else [client.transactions.create(key) == 0]),
            success=[client.transactions.put(key, str(nxt))],
            failure=[],
        )
        if not ok:
            # Another pod incremented first; retry once.
            time.sleep(0.05)
            raw, _ = self._call(client.get, key)
            current = int(raw.decode()) if raw else 0
            if current >= cap:
                return current, False
            nxt = current + 1
            self._call(client.put, key, str(nxt))
            return nxt, True
        return nxt, True

    def llm_daily_count(self) -> int:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        raw, _ = self._call(self.client.get, f"{LLM_DAY_PREFIX}{day}")
        return int(raw.decode()) if raw else 0
