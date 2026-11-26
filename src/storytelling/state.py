"""Story state on a 3-member etcd cluster.

Each commit is a compare-and-swap on a per-story version key. If two
writers ever raced, only one would succeed and the other would re-read.
That is the strong-consistency (CP) choice for the narrative log.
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
        latest.critic_feedback = meta.critic_feedback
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

    def _llm_day_key(self) -> str:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return f"{LLM_DAY_PREFIX}{day}"

    def _blank_llm_stats(self) -> dict[str, Any]:
        return {
            "attempts": 0,
            "successes": 0,
            "fallbacks": 0,
            "rate_limited": 0,
            "last_error": "",
        }

    def _parse_llm_stats(self, raw: bytes | None) -> dict[str, Any]:
        stats = self._blank_llm_stats()
        if not raw:
            return stats
        text = raw.decode()
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            try:
                stats["successes"] = int(text)
                stats["attempts"] = stats["successes"]
            except ValueError:
                pass
            return stats
        if isinstance(data, int):
            stats["successes"] = data
            stats["attempts"] = data
            return stats
        if isinstance(data, dict):
            for key in ("attempts", "successes", "fallbacks", "rate_limited"):
                try:
                    stats[key] = int(data.get(key, 0) or 0)
                except (TypeError, ValueError):
                    pass
            err = data.get("last_error") or ""
            stats["last_error"] = str(err)[:240]
        return stats

    def llm_stats(self) -> dict[str, Any]:
        raw, _ = self._call(self.client.get, self._llm_day_key())
        return self._parse_llm_stats(raw)

    def llm_daily_count(self) -> int:
        """Successful LLM calls today (the cap is applied to this number)."""
        return int(self.llm_stats().get("successes") or 0)

    def llm_slot_available(self, cap: int) -> tuple[dict[str, Any], bool]:
        stats = self.llm_stats()
        return stats, stats["successes"] < cap

    def record_llm_event(
        self,
        *,
        attempt: bool = False,
        success: bool = False,
        fallback: bool = False,
        rate_limited: bool = False,
        error: str | None = None,
    ) -> dict[str, Any]:
        """Update today's LLM counters. Successes are incremented only here, after a real call works."""
        key = self._llm_day_key()
        client = self.client
        last: dict[str, Any] = self._blank_llm_stats()
        for _ in range(6):
            raw, _ = self._call(client.get, key)
            stats = self._parse_llm_stats(raw)
            if attempt:
                stats["attempts"] += 1
            if success:
                stats["successes"] += 1
            if fallback:
                stats["fallbacks"] += 1
            if rate_limited:
                stats["rate_limited"] += 1
            if error is not None:
                stats["last_error"] = str(error)[:240]
            payload = json.dumps(stats)
            ok, _ = self._call(
                client.transaction,
                compare=(
                    [client.transactions.value(key) == raw]
                    if raw is not None
                    else [client.transactions.create(key) == 0]
                ),
                success=[client.transactions.put(key, payload)],
                failure=[],
            )
            if ok:
                return stats
            time.sleep(0.05)
            last = stats
        # Last-resort put if CAS kept colliding.
        self._call(client.put, key, json.dumps(last))
        return last

    def acquire_llm_rpm(self, rpm: int, timeout_s: float = 70.0) -> None:
        """Cluster-wide per-minute limiter so four agents stay under the free-tier RPM."""
        rpm = max(int(rpm), 1)
        deadline = time.time() + timeout_s
        client = self.client
        while time.time() < deadline:
            minute = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
            key = f"/llm/rpm/{minute}"
            raw, _ = self._call(client.get, key)
            current = int(raw.decode()) if raw else 0
            if current >= rpm:
                # Sleep into the next UTC minute, with a small cushion.
                now = datetime.now(timezone.utc)
                wait = max(0.2, 60.0 - now.second - now.microsecond / 1_000_000 + 0.15)
                time.sleep(min(wait, max(0.0, deadline - time.time())))
                continue
            nxt = current + 1
            ok, _ = self._call(
                client.transaction,
                compare=(
                    [client.transactions.value(key) == raw]
                    if raw is not None
                    else [client.transactions.create(key) == 0]
                ),
                success=[client.transactions.put(key, str(nxt))],
                failure=[],
            )
            if ok:
                return
            time.sleep(0.05)
        raise TimeoutError(f"cluster LLM RPM cap ({rpm}) not acquired in time")

    def increment_llm_daily(self, cap: int) -> tuple[int, bool]:
        """Deprecated: kept for callers that still expect a pre-increment.

        The live path uses llm_slot_available + record_llm_event(success=True)
        so failed calls do not consume the daily cap.
        """
        stats, allowed = self.llm_slot_available(cap)
        if not allowed:
            return stats["successes"], False
        updated = self.record_llm_event(attempt=True, success=True)
        return updated["successes"], True
