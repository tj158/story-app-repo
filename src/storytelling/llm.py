"""Vertex AI Gemini client with a mock mode and hard caps.

Real calls only happen when a turn sets use_llm=true, MOCK_LLM is not
forced, and the shared etcd daily counter is under LLM_DAILY_CAP.
Per-minute rate limiting is local to the process (agents are few).
"""

from __future__ import annotations

import asyncio
import logging
import time

from .config import Settings
from .state import EtcdStore

log = logging.getLogger("storytelling.llm")

ROLE_MOCK = {
    "plot": (
        "The path ahead forks. A delayed letter arrives, forcing the characters "
        "to choose between the original plan and a riskier truth."
    ),
    "character": (
        "Doubt settles in. A quiet habit — checking a worn compass — reveals "
        "what the character will not yet say out loud."
    ),
    "dialogue": (
        "\"We can still turn back,\" one says. \"Not after this,\" the other replies, "
        "folding the letter before the wind can take it."
    ),
    "critic": (
        "Tighten the last beat: show the choice through action rather than summary, "
        "and keep the new constraint in view without restating it."
    ),
}


class RateLimiter:
    def __init__(self, rpm: int):
        self.min_interval = 60.0 / max(rpm, 1)
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            wait = self.min_interval - (now - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last = time.monotonic()


class LLM:
    def __init__(self, settings: Settings, store: EtcdStore):
        self.settings = settings
        self.store = store
        self.limiter = RateLimiter(settings.llm_rpm)
        self._client = None

    def _vertex_client(self):
        if self._client is None:
            from google import genai

            self._client = genai.Client(
                vertexai=True,
                project=self.settings.project_id,
                location=self.settings.vertex_location,
            )
        return self._client

    def mock_text(self, role: str, kind: str, prompt: str) -> str:
        base = ROLE_MOCK.get(role, ROLE_MOCK["plot"])
        hint = ""
        if "constraint" in prompt.lower() or "goal" in prompt.lower():
            hint = " The turn also nods to the latest user constraint."
        if kind == "evaluate":
            return f"Coherent and on-role. {base[:80]}"
        return f"{base}{hint}"

    async def generate(self, *, role: str, kind: str, prompt: str, use_llm: bool) -> tuple[str, bool]:
        """Return (text, used_llm). Falls back to mock if capped or on error."""
        if not use_llm or self.settings.mock_llm:
            return self.mock_text(role, kind, prompt), False

        count, allowed = await asyncio.to_thread(self.store.increment_llm_daily, self.settings.llm_daily_cap)
        if not allowed:
            log.warning("daily Vertex cap reached (%s); using mock", count)
            return self.mock_text(role, kind, prompt) + " [daily cap; mock fallback]", False

        await self.limiter.acquire()
        try:
            text = await asyncio.to_thread(self._call_vertex, prompt)
            log.info("vertex ok role=%s kind=%s daily=%s", role, kind, count)
            return text, True
        except Exception:
            log.exception("vertex generate failed; falling back to mock")
            return self.mock_text(role, kind, prompt) + " [vertex error; mock fallback]", False

    def _call_vertex(self, prompt: str) -> str:
        client = self._vertex_client()
        from google.genai import types

        response = client.models.generate_content(
            model=self.settings.vertex_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                max_output_tokens=self.settings.max_output_tokens,
                temperature=0.8,
            ),
        )
        text = (response.text or "").strip()
        if not text:
            raise RuntimeError("empty model response")
        return text
