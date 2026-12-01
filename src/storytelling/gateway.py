"""Web front door: the UI and a small API. Story state lives in etcd, so any replica can answer."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .bus import NatsBus
from .config import Settings
from .models import Constraints, GenerateCommand, StoryEvent
from .state import EtcdStore

log = logging.getLogger("storytelling.gateway")


class CreateStoryBody(BaseModel):
    title: str = "Untitled story"
    premise: str
    constraints: Constraints = Field(default_factory=Constraints)


class ConstraintsBody(BaseModel):
    goals: str = ""
    style: str = ""
    tone: str = ""
    banned: str = ""
    notes: str = ""


class TurnBody(BaseModel):
    turns: int = 1
    use_llm: bool = False


def create_app(settings: Settings, store: EtcdStore, bus: NatsBus) -> FastAPI:
    app = FastAPI(title="Storytelling gateway", version="1.0.0")
    ui_dir = Path(settings.ui_dir)

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "pod": settings.pod_name}

    @app.get("/readyz")
    def readyz():
        etcd_ok = store.healthy()
        nats_ok = bus.healthy()
        if not etcd_ok or not nats_ok:
            raise HTTPException(status_code=503, detail={"etcd": etcd_ok, "nats": nats_ok})
        return {"ok": True, "etcd": True, "nats": True, "pod": settings.pod_name}

    @app.get("/api/status")
    def status():
        agents = store.list_agents()
        llm = store.llm_stats()
        backend = "mock" if settings.mock_llm else settings.llm_backend
        model = settings.vertex_model if backend == "vertex" else settings.llm_model
        return {
            "pod": settings.pod_name,
            "node": settings.node_name,
            "leader": store.get_leader(),
            "agents": agents,
            "agent_count": len(agents),
            "etcd": store.healthy(),
            "nats": bus.healthy(),
            "llm": {
                "backend": backend,
                "model": model,
                "location": settings.vertex_location if backend == "vertex" else "aistudio",
                "daily_attempts": llm.get("attempts", 0),
                "daily_successes": llm.get("successes", 0),
                "daily_fallbacks": llm.get("fallbacks", 0),
                "daily_rate_limited": llm.get("rate_limited", 0),
                "daily_count": llm.get("successes", 0),
                "daily_cap": settings.llm_daily_cap,
                "rpm": settings.llm_rpm,
                "max_output_tokens": settings.max_output_tokens,
                "mock_forced": settings.mock_llm,
                "last_error": llm.get("last_error") or "",
            },
        }

    @app.post("/api/stories", status_code=201)
    def create_story(body: CreateStoryBody):
        if not body.premise.strip():
            raise HTTPException(status_code=400, detail="Please write a short premise before creating the story.")
        story_id = str(uuid.uuid4())[:8]
        meta = store.create_story(story_id, body.title.strip() or "Untitled story", body.premise.strip(), body.constraints)
        return meta.model_dump()

    @app.get("/api/stories")
    def list_stories():
        return [m.model_dump() for m in store.list_stories()]

    @app.get("/api/stories/{story_id}")
    def get_story(story_id: str):
        snap = store.snapshot(story_id)
        if snap is None:
            raise HTTPException(status_code=404, detail="We couldn't find that story.")
        return json.loads(snap.model_dump_json())

    @app.patch("/api/stories/{story_id}/constraints")
    async def patch_constraints(story_id: str, body: ConstraintsBody):
        try:
            meta = store.update_constraints(story_id, Constraints(**body.model_dump()))
        except KeyError:
            raise HTTPException(status_code=404, detail="We couldn't find that story.") from None
        await bus.publish_event(
            StoryEvent(type="constraints", story_id=story_id, payload={"constraints": meta.constraints.model_dump()})
        )
        return meta.model_dump()

    @app.post("/api/stories/{story_id}/turns")
    async def request_turns(story_id: str, body: TurnBody):
        meta = store.get_meta(story_id)
        if meta is None:
            raise HTTPException(status_code=404, detail="We couldn't find that story.")
        if not store.get_leader():
            raise HTTPException(status_code=503, detail="The orchestrator hasn't elected a leader yet. Try again in a moment.")
        cmd = GenerateCommand(
            request_id=str(uuid.uuid4())[:8],
            story_id=story_id,
            use_llm=body.use_llm,
            turns=max(1, min(body.turns, 5)),
            requested_by="api",
        )
        await bus.publish_command(cmd)
        return {"accepted": True, "request_id": cmd.request_id, "turns": cmd.turns, "use_llm": cmd.use_llm}

    @app.get("/api/stories/{story_id}/events")
    async def story_events(story_id: str):
        if store.get_meta(story_id) is None:
            raise HTTPException(status_code=404, detail="We couldn't find that story.")
        queue: asyncio.Queue[str] = asyncio.Queue()

        async def _handler(data: bytes) -> None:
            await queue.put(data.decode())

        sub = await bus.subscribe(f"events.story.{story_id}", _handler)

        async def gen():
            # New users (and refreshed tabs) get the latest committed state immediately.
            snap = store.snapshot(story_id)
            if snap:
                bootstrap = StoryEvent(type="snapshot", story_id=story_id, payload=json.loads(snap.model_dump_json()))
                yield f"data: {bootstrap.model_dump_json()}\n\n"
            try:
                while True:
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=20)
                        yield f"data: {item}\n\n"
                    except TimeoutError:
                        yield ":\n\n"
            finally:
                try:
                    await sub.unsubscribe()
                except Exception:
                    pass

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @app.middleware("http")
    async def ui_cache_headers(request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path == "/" or path.endswith("/index.html"):
            response.headers["Cache-Control"] = "no-store"
        elif path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    if ui_dir.is_dir():
        app.mount("/static", StaticFiles(directory=ui_dir), name="static")

        @app.get("/")
        def index():
            return FileResponse(ui_dir / "index.html", headers={"Cache-Control": "no-store"})

    return app
