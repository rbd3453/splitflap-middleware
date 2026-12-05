from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from splitflap_middleware import __version__
from splitflap_middleware.api.routes import router
from splitflap_middleware.config import Settings, load_settings
from splitflap_middleware.orchestrator import Orchestrator
from splitflap_middleware.providers import ProviderRegistry, default_registry, load_plugins
from splitflap_middleware.storage.base import StateStore
from splitflap_middleware.storage.sqlite_store import SqliteStateStore
from splitflap_middleware.transport.base import BoardTransport
from splitflap_middleware.transport.http_lan import HttpLanTransport
from splitflap_middleware.updater import UpdateService

logger = logging.getLogger("splitflap_middleware")
WEB_DIR = Path(__file__).resolve().parent / "web"


def _build_store(settings: Settings) -> StateStore:
    if settings.deploy_mode == "cloud":
        from splitflap_middleware.storage.firestore_store import FirestoreStateStore

        return FirestoreStateStore(board_id=settings.board_id, project=settings.gcp_project)
    return SqliteStateStore(data_dir=settings.data_dir)


def _build_transport(settings: Settings, store: StateStore) -> BoardTransport:
    if settings.deploy_mode == "cloud":
        from splitflap_middleware.transport.mqtt_cloud import MqttCloudTransport

        return MqttCloudTransport(
            board_id=settings.board_id,
            store=store,
            broker=settings.mqtt_broker,
            port=settings.mqtt_port,
            username=settings.mqtt_user,
            password=settings.mqtt_pass,
            tls=settings.mqtt_tls,
            topic_prefix=settings.mqtt_topic_prefix,
        )
    return HttpLanTransport(board_host=settings.board_host)


async def _scheduler_loop(orchestrator: Orchestrator, interval_seconds: int) -> None:
    while True:
        try:
            await orchestrator.tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Background scheduler tick failed")
        await asyncio.sleep(interval_seconds)


def create_app(
    settings: Settings | None = None,
    *,
    store: StateStore | None = None,
    transport: BoardTransport | None = None,
    http_client: httpx.AsyncClient | None = None,
    registry: ProviderRegistry | None = None,
    updater: UpdateService | None = None,
    start_scheduler: bool | None = None,
) -> FastAPI:
    resolved_settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        active_store = store or _build_store(resolved_settings)
        await active_store.initialize()

        active_registry = registry or default_registry.clone()
        if resolved_settings.enable_plugins:
            load_plugins(Path(resolved_settings.data_dir) / "plugins", active_registry)

        active_transport = transport or _build_transport(resolved_settings, active_store)
        owns_http_client = http_client is None
        active_http = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=10.0, write=10.0, pool=10.0)
        )

        orchestrator = Orchestrator(
            settings=resolved_settings,
            store=active_store,
            transport=active_transport,
            http_client=active_http,
            registry=active_registry,
        )
        active_updater = updater or UpdateService(
            settings=resolved_settings,
            http_client=active_http,
        )

        app.state.settings = resolved_settings
        app.state.store = active_store
        app.state.registry = active_registry
        app.state.transport = active_transport
        app.state.http_client = active_http
        app.state.orchestrator = orchestrator
        app.state.updater = active_updater

        should_run_scheduler = (
            resolved_settings.deploy_mode == "local"
            if start_scheduler is None
            else start_scheduler
        )
        ticker_task: asyncio.Task[None] | None = None
        if should_run_scheduler:
            ticker_task = asyncio.create_task(
                _scheduler_loop(orchestrator, resolved_settings.poll_interval_seconds)
            )

        try:
            yield
        finally:
            if ticker_task is not None:
                ticker_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await ticker_task
            await active_updater.cancel_pending_restart()
            if owns_http_client:
                await active_http.aclose()
            await active_transport.close()
            await active_store.close()

    app = FastAPI(
        title="Split-Flap Middleware",
        version=__version__,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)

    if resolved_settings.enable_web_ui:
        @app.get("/", include_in_schema=False)
        async def web_dashboard() -> HTMLResponse:
            html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
            return HTMLResponse(content=html, headers={"Cache-Control": "no-cache"})

        app.mount("/ui", StaticFiles(directory=str(WEB_DIR)), name="ui")

    return app


app = create_app()
