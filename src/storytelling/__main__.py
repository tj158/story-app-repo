"""Process entrypoint. APP_MODE / --mode selects gateway, orchestrator, or agent."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal

import uvicorn

from .agents import AgentRuntime
from .bus import NatsBus
from .config import load_settings
from .election import LeaderElector
from .gateway import create_app
from .llm import LLM
from .orchestrator import OrchestratorRuntime
from .state import EtcdStore


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


async def _wait_deps(store: EtcdStore, bus: NatsBus) -> None:
    log = logging.getLogger("storytelling.boot")
    for attempt in range(1, 61):
        try:
            store.connect()
            if store.healthy():
                break
        except Exception as exc:
            log.warning("waiting for etcd (%s/60): %s", attempt, exc)
        await asyncio.sleep(2)
    else:
        raise SystemExit("etcd not reachable")
    for attempt in range(1, 61):
        try:
            await bus.connect()
            if bus.healthy():
                break
        except Exception as exc:
            log.warning("waiting for NATS (%s/60): %s", attempt, exc)
            await asyncio.sleep(2)
    else:
        raise SystemExit("NATS not reachable")


def main() -> None:
    _setup_logging()
    parser = argparse.ArgumentParser(description="Storytelling process")
    parser.add_argument("--mode", choices=["gateway", "orchestrator", "agent"], default=None)
    args = parser.parse_args()
    settings = load_settings()
    if args.mode:
        settings.mode = args.mode

    store = EtcdStore(settings.etcd_endpoints)
    bus = NatsBus(settings.nats_url)
    log = logging.getLogger("storytelling")
    log.info("starting mode=%s role=%s pod=%s", settings.mode, settings.role, settings.pod_name)

    if settings.mode == "gateway":
        asyncio.run(_run_gateway(settings, store, bus))
    elif settings.mode == "orchestrator":
        asyncio.run(_run_orchestrator(settings, store, bus))
    elif settings.mode == "agent":
        asyncio.run(_run_agent(settings, store, bus))
    else:
        raise SystemExit(f"unknown mode {settings.mode}")


async def _serve_http(app, settings, extra_tasks=None) -> None:
    config = uvicorn.Config(app, host=settings.http_host, port=settings.http_port, log_level="info")
    server = uvicorn.Server(config)
    tasks = [asyncio.create_task(server.serve(), name="http")]
    for coro in extra_tasks or []:
        tasks.append(asyncio.create_task(coro, name="runtime"))
    stop = asyncio.get_event_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            stop.add_signal_handler(sig, server.should_exit.__setattr__ and (lambda: setattr(server, "should_exit", True)))
        except NotImplementedError:
            pass
    await asyncio.gather(*tasks)


async def _run_gateway(settings, store, bus) -> None:
    await _wait_deps(store, bus)
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    # Health app is created after deps are up so /readyz is meaningful.
    app = create_app(settings, store, bus)
    await _serve_http(app, settings)


async def _run_orchestrator(settings, store, bus) -> None:
    await _wait_deps(store, bus)
    elector = LeaderElector(settings, store)
    elector.start()
    runtime = OrchestratorRuntime(settings, store, bus, elector)
    await runtime.start()

    from fastapi import FastAPI

    app = FastAPI()

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "pod": settings.pod_name}

    @app.get("/readyz")
    def readyz():
        return {"ok": store.healthy() and bus.healthy(), "leader": elector.is_leader, "pod": settings.pod_name}

    @app.get("/leader")
    def leader():
        return {
            "is_leader": elector.is_leader,
            "identity": settings.pod_name,
            "current": store.get_leader(),
        }

    try:
        await _serve_http(app, settings)
    finally:
        elector.stop()
        await bus.close()


async def _run_agent(settings, store, bus) -> None:
    await _wait_deps(store, bus)
    llm = LLM(settings, store)
    runtime = AgentRuntime(settings, store, bus, llm)
    await runtime.start()

    from fastapi import FastAPI

    app = FastAPI()

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "role": settings.role, "pod": settings.pod_name}

    @app.get("/readyz")
    def readyz():
        if not (store.healthy() and bus.healthy()):
            from fastapi import HTTPException

            raise HTTPException(status_code=503, detail="dependencies not ready")
        return {"ok": True, "role": settings.role, "pod": settings.pod_name}

    try:
        await _serve_http(app, settings)
    finally:
        await bus.close()


if __name__ == "__main__":
    main()
