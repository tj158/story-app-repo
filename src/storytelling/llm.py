"""Gemini client (AI Studio or Vertex) with a mock mode and hard caps.

Real calls only happen when a turn sets use_llm=true, the backend is not
mock, MOCK_LLM is not forced, and today's successful-call counter is under
LLM_DAILY_CAP. RPM limiting is cluster-wide via etcd so four agent pods
cannot together exceed the free-tier rate.
"""

from __future__ import annotations

import asyncio
import logging

from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
    RetryError,
)

from .config import Settings
from .mock import context_from_snapshot, mock_evaluation, mock_proposal, strip_fallback_tags
from .state import EtcdStore

log = logging.getLogger("storytelling.llm")


def _is_rate_limited(exc: BaseException) -> bool:
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if code == 429:
        return True
    text = str(exc).upper()
    return "429" in text or "RESOURCE_EXHAUSTED" in text or "TOO MANY REQUESTS" in text


def _is_retryable(exc: BaseException) -> bool:
    code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if code in {429, 503, 500}:
        return True
    text = str(exc).upper()
    return any(
        token in text
        for token in (
            "429",
            "503",
            "RESOURCE_EXHAUSTED",
            "UNAVAILABLE",
            "HIGH DEMAND",
            "TOO MANY REQUESTS",
        )
    )


def _safe_error(exc: BaseException) -> str:
    """Short error string with no credentials."""
    text = f"{type(exc).__name__}: {exc}"
    # Belt and braces: never keep query-string key parameters if a URL leaked.
    if "key=" in text.lower():
        parts = []
        for chunk in text.split("&"):
            if "key=" in chunk.lower():
                continue
            parts.append(chunk)
        text = "&".join(parts)
    return text[:240]


class LLM:
    def __init__(self, settings: Settings, store: EtcdStore):
        self.settings = settings
        self.store = store
        self._client = None

    def _backend(self) -> str:
        if self.settings.mock_llm:
            return "mock"
        return self.settings.llm_backend

    def _model_name(self) -> str:
        if self._backend() == "vertex":
            return self.settings.vertex_model
        return self.settings.llm_model

    def _client_for(self):
        if self._client is None:
            from google import genai

            backend = self._backend()
            if backend == "aistudio":
                if not self.settings.gemini_api_key:
                    raise RuntimeError("GEMINI_API_KEY is not set")
                self._client = genai.Client(api_key=self.settings.gemini_api_key)
            elif backend == "vertex":
                self._client = genai.Client(
                    vertexai=True,
                    project=self.settings.project_id,
                    location=self.settings.vertex_location,
                )
            else:
                raise RuntimeError(f"no client for backend={backend}")
        return self._client

    def mock_text(self, role: str, kind: str, prompt: str, snapshot: dict | None = None, proposal: dict | None = None) -> str:
        ctx = context_from_snapshot(snapshot)
        if kind == "evaluate":
            return mock_evaluation(role, proposal or {}, ctx)
        if role == "critic":
            # The critic does not write story turns; this is review-only wording.
            goals = ctx.get("goals") or "the current brief"
            return (
                f"ANALYSIS:\nThe writing roles should stay on the brief: {goals}.\n"
                f"PROPOSAL:\nReview only. This line is not for the story log."
            )
        analysis, content = mock_proposal(role, ctx)
        return f"ANALYSIS:\n{analysis}\nPROPOSAL:\n{content}"

    async def generate(
        self,
        *,
        role: str,
        kind: str,
        prompt: str,
        use_llm: bool,
        snapshot: dict | None = None,
        proposal: dict | None = None,
    ) -> tuple[str, bool]:
        """Return (text, used_llm). Falls back to mock if capped or on error.

        Fallback reasons are logged and counted on /api/status. They are never
        appended to the story text itself.
        """
        backend = self._backend()
        if not use_llm or backend == "mock":
            return self.mock_text(role, kind, prompt, snapshot, proposal), False

        stats, allowed = await asyncio.to_thread(self.store.llm_slot_available, self.settings.llm_daily_cap)
        if not allowed:
            log.warning("daily LLM success cap reached (%s); using stand-in text", stats.get("successes"))
            await asyncio.to_thread(
                self.store.record_llm_event,
                fallback=True,
                error="daily success cap reached",
            )
            return self.mock_text(role, kind, prompt, snapshot, proposal), False

        try:
            await asyncio.to_thread(self.store.acquire_llm_rpm, self.settings.llm_rpm)
        except Exception as exc:  # noqa: BLE001
            log.warning("rpm wait failed: %s; using stand-in text", _safe_error(exc))
            await asyncio.to_thread(
                self.store.record_llm_event,
                attempt=True,
                fallback=True,
                error=_safe_error(exc),
            )
            return self.mock_text(role, kind, prompt, snapshot, proposal), False

        await asyncio.to_thread(self.store.record_llm_event, attempt=True)

        try:
            text = await asyncio.to_thread(self._call_with_retry, prompt)
            count = await asyncio.to_thread(self.store.record_llm_event, success=True)
            log.info(
                "llm ok backend=%s model=%s role=%s kind=%s daily_successes=%s",
                backend,
                self._model_name(),
                role,
                kind,
                count.get("successes"),
            )
            return strip_fallback_tags(text), True
        except Exception as exc:  # noqa: BLE001
            rate_limited = _is_rate_limited(exc)
            if isinstance(exc, RetryError):
                inner = exc.last_attempt.exception() if exc.last_attempt else exc
                rate_limited = rate_limited or _is_rate_limited(inner or exc)
                exc = inner or exc
            err = _safe_error(exc)
            log.warning("llm generate failed; falling back to stand-in text: %s", err)
            await asyncio.to_thread(
                self.store.record_llm_event,
                fallback=True,
                rate_limited=rate_limited,
                error=err,
            )
            return self.mock_text(role, kind, prompt, snapshot, proposal), False

    def _call_with_retry(self, prompt: str) -> str:
        @retry(
            wait=wait_exponential(multiplier=1, min=2, max=20),
            stop=stop_after_attempt(4),
            retry=retry_if_exception(_is_retryable),
            reraise=True,
        )
        def _once() -> str:
            return self._call_model(prompt)

        return _once()

    def _call_model(self, prompt: str) -> str:
        client = self._client_for()
        from google.genai import types

        response = client.models.generate_content(
            model=self._model_name(),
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
