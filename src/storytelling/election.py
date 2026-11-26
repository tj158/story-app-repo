"""Leader election on an etcd lease.

Only the orchestrator leader runs the propose → vote → CAS-commit loop.
Followers keep a live lease campaign so failover is automatic when the
leader pod dies or its lease expires.
"""

from __future__ import annotations

import logging
import threading
import time

from .config import Settings
from .state import LEADER_KEY, EtcdStore

log = logging.getLogger("storytelling.election")


class LeaderElector:
    def __init__(self, settings: Settings, store: EtcdStore):
        self.settings = settings
        self.store = store
        self.identity = settings.pod_name
        self._is_leader = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lease = None

    @property
    def is_leader(self) -> bool:
        return self._is_leader

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="leader-elect", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._lease is not None:
            try:
                self._lease.revoke()
            except Exception:
                pass

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._campaign_once()
            except Exception:
                log.exception("election loop error")
                self._is_leader = False
                time.sleep(1)

    def _campaign_once(self) -> None:
        client = self.store.client
        ttl = self.settings.election_ttl_s
        lease = self.store.grant_lease(ttl)
        self._lease = lease
        ok, _ = client.transaction(
            compare=[client.transactions.create(LEADER_KEY) == 0],
            success=[client.transactions.put(LEADER_KEY, self.identity, lease=lease.id)],
            failure=[],
        )
        if ok:
            self._is_leader = True
            log.info("became leader identity=%s lease=%s", self.identity, lease.id)
            # Refresh the lease until we lose it or stop.
            while not self._stop.is_set():
                try:
                    lease.refresh()
                    raw, _ = client.get(LEADER_KEY)
                    if raw is None or raw.decode() != self.identity:
                        log.warning("lost leadership (key changed)")
                        self._is_leader = False
                        return
                except Exception:
                    log.exception("lease refresh failed; stepping down")
                    self._is_leader = False
                    return
                time.sleep(max(ttl / 3, 1))
            return

        self._is_leader = False
        # Wait until the key disappears, then try again.
        try:
            raw, _ = client.get(LEADER_KEY)
            current = raw.decode() if raw else None
            log.info("follower; current leader is %s", current)
            event = threading.Event()

            def _on_change(watch_response):  # noqa: ARG001
                event.set()

            cancel = client.add_watch_callback(LEADER_KEY, _on_change)
            # Also poll in case the watch drops.
            deadline = time.time() + ttl + 2
            while not self._stop.is_set() and not event.is_set() and time.time() < deadline:
                time.sleep(0.5)
                raw, _ = client.get(LEADER_KEY)
                if raw is None:
                    break
            try:
                cancel()
            except Exception:
                pass
        except Exception:
            log.exception("watch/poll of leader key failed")
            time.sleep(1)
