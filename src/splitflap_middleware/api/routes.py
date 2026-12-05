from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from croniter import croniter
from fastapi import APIRouter, Depends, HTTPException, Request, status

from splitflap_middleware.auth import get_settings, verify_api_auth, verify_tick_auth
from splitflap_middleware.config import Settings
from splitflap_middleware.formatter import DEFAULT_CHARACTER_SET, format_to_grid
from splitflap_middleware.models import (
    AppRecipe,
    BoardDevice,
    CalibrateActionRequest,
    CatalogResponse,
    DisplayPayload,
    DisplayResult,
    HealthResponse,
    LayoutConfig,
    PreviewRequest,
    PreviewResponse,
    RotorIdentifyRequest,
    RotorPairRequest,
    ScheduledMessage,
    TickSummary,
    UpdateApplyResponse,
    UpdateStatusResponse,
)
from splitflap_middleware.orchestrator import Orchestrator
from splitflap_middleware.providers import ProviderContext, ProviderRegistry
from splitflap_middleware.storage.base import StateStore
from splitflap_middleware.transport.base import BoardTransport
from splitflap_middleware.updater import (
    UpdateConflictError,
    UpdateFailedError,
    UpdateNotAllowedError,
    UpdateService,
)

SECRET_MASK = "********"
logger = logging.getLogger("splitflap_middleware.api")

router = APIRouter()


def get_store(request: Request) -> StateStore:
    return request.app.state.store


def get_transport(request: Request) -> BoardTransport:
    return request.app.state.transport


def get_orchestrator(request: Request) -> Orchestrator:
    return request.app.state.orchestrator


def get_registry(request: Request) -> ProviderRegistry:
    return request.app.state.registry


def get_http_client(request: Request) -> httpx.AsyncClient:
    return request.app.state.http_client


def get_updater(request: Request) -> UpdateService:
    return request.app.state.updater


def _secret_field_keys(registry: ProviderRegistry, channel_type: str) -> set[str]:
    if not registry.has(channel_type):
        return set()
    descriptor = registry.get(channel_type).descriptor()
    return {field.key for field in descriptor.fields if field.type == "secret"}


def _mask_recipe_secrets(recipe: AppRecipe, registry: ProviderRegistry) -> AppRecipe:
    secret_keys = _secret_field_keys(registry, recipe.type)
    if not secret_keys or not recipe.config:
        return recipe
    masked_config = dict(recipe.config)
    changed = False
    for key in secret_keys:
        val = masked_config.get(key)
        if isinstance(val, str) and val != "":
            masked_config[key] = SECRET_MASK
            changed = True
    return recipe.model_copy(update={"config": masked_config}) if changed else recipe


@router.get("/api/v1/health", response_model=HealthResponse)
async def health(
    settings: Settings = Depends(get_settings),
    store: StateStore = Depends(get_store),
    transport: BoardTransport = Depends(get_transport),
) -> HealthResponse:
    reachable = False
    try:
        board = await transport.fetch_board_info()
        reachable = board.reachable
        if reachable:
            await store.save_board_cache(board)
    except (httpx.HTTPError, NotImplementedError, OSError):
        reachable = False
    return HealthResponse(
        status="ok",
        mode=settings.deploy_mode,
        board_reachable=reachable,
        version=settings.version,
    )


@router.get(
    "/api/v1/board",
    response_model=BoardDevice,
    dependencies=[Depends(verify_api_auth)],
)
async def get_board(
    settings: Settings = Depends(get_settings),
    store: StateStore = Depends(get_store),
    transport: BoardTransport = Depends(get_transport),
) -> BoardDevice:
    board: BoardDevice | None = None
    try:
        board = await transport.fetch_board_info()
        await store.save_board_cache(board)
    except (httpx.HTTPError, OSError):
        cached = await store.get_board_cache()
        if cached is not None:
            board = cached.model_copy(update={"reachable": False})
        else:
            board = BoardDevice(device_id=settings.board_id, reachable=False)

    layout = await store.get_layout()
    if layout is not None:
        dims = board.dimensions.model_copy(update={"rows": layout.rows, "cols": layout.cols})
        board = board.model_copy(update={"dimensions": dims})
    return board


@router.post(
    "/api/v1/display",
    response_model=DisplayResult,
    dependencies=[Depends(verify_api_auth)],
)
async def post_display(
    payload: DisplayPayload,
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> DisplayResult:
    try:
        return await orchestrator.dispatch_display(payload)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to send display to board: {exc}",
        ) from exc


@router.post(
    "/api/v1/layout",
    dependencies=[Depends(verify_api_auth)],
)
async def post_layout(
    layout: LayoutConfig,
    store: StateStore = Depends(get_store),
    transport: BoardTransport = Depends(get_transport),
) -> dict[str, Any]:
    cached = await store.get_board_cache()
    if cached is None:
        try:
            cached = await transport.fetch_board_info()
            await store.save_board_cache(cached)
        except (httpx.HTTPError, NotImplementedError, OSError):
            cached = None

    if cached is not None:
        total = cached.dimensions.total_characters
        if layout.rows * layout.cols != total:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Layout {layout.rows}x{layout.cols} does not match total_characters={total}",
            )

    await store.save_layout(layout)
    return {"status": "ok", "rows": layout.rows, "cols": layout.cols}


@router.post(
    "/api/v1/calibrate/action",
    dependencies=[Depends(verify_api_auth)],
)
async def post_calibrate_action(
    body: CalibrateActionRequest,
    transport: BoardTransport = Depends(get_transport),
) -> dict[str, Any]:
    try:
        return await transport.calibrate_action(body.model_dump(exclude_none=True))
    except NotImplementedError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Calibration request failed: {exc}",
        ) from exc


@router.get(
    "/api/v1/rotors/discovered",
    dependencies=[Depends(verify_api_auth)],
)
async def get_discovered_rotors(
    transport: BoardTransport = Depends(get_transport),
) -> Any:
    try:
        return await transport.get_discovered_rotors()
    except NotImplementedError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Discovery request failed: {exc}",
        ) from exc


@router.post(
    "/api/v1/rotors/identify",
    dependencies=[Depends(verify_api_auth)],
)
async def post_identify_rotor(
    body: RotorIdentifyRequest,
    transport: BoardTransport = Depends(get_transport),
) -> dict[str, Any]:
    try:
        return await transport.identify_rotor(body.model_dump(exclude_none=True))
    except NotImplementedError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Identify request failed: {exc}",
        ) from exc


@router.post(
    "/api/v1/rotors/pair",
    dependencies=[Depends(verify_api_auth)],
)
async def post_pair_rotor(
    body: RotorPairRequest,
    transport: BoardTransport = Depends(get_transport),
) -> dict[str, Any]:
    try:
        return await transport.pair_rotor(body.model_dump(exclude_none=True))
    except NotImplementedError as exc:
        raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Pair request failed: {exc}",
        ) from exc


@router.get(
    "/api/v1/catalog",
    response_model=CatalogResponse,
    dependencies=[Depends(verify_api_auth)],
)
async def get_catalog(
    registry: ProviderRegistry = Depends(get_registry),
) -> CatalogResponse:
    return CatalogResponse(schema_version=1, channels=registry.list_descriptors())


@router.post(
    "/api/v1/catalog/{channel_type}/preview",
    response_model=PreviewResponse,
    dependencies=[Depends(verify_api_auth)],
)
async def preview_channel(
    channel_type: str,
    req: PreviewRequest,
    settings: Settings = Depends(get_settings),
    registry: ProviderRegistry = Depends(get_registry),
    http_client: httpx.AsyncClient = Depends(get_http_client),
) -> PreviewResponse:
    if not registry.has(channel_type):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown channel type: {channel_type}",
        )

    provider = registry.get(channel_type)
    used_live_data = False
    if req.live:
        try:
            ctx = ProviderContext(
                rows=req.rows,
                cols=req.cols,
                timezone=settings.timezone,
                http_client=http_client,
                now=datetime.now(timezone.utc),
            )
            raw = await provider.render(req.config, ctx)
            used_live_data = True
        except Exception as exc:
            logger.warning(
                "Live preview failed for channel '%s', falling back to sample: %s",
                channel_type,
                exc,
            )
            raw = provider.sample_preview(req.config, req.rows, req.cols)
    else:
        raw = provider.sample_preview(req.config, req.rows, req.cols)

    charset = req.character_set or DEFAULT_CHARACTER_SET
    formatted = format_to_grid(raw, req.rows, req.cols, character_set=charset)
    grid = [formatted[i * req.cols : (i + 1) * req.cols] for i in range(req.rows)]

    return PreviewResponse(
        type=provider.name,
        text=formatted,
        grid=grid,
        rows=req.rows,
        cols=req.cols,
        used_live_data=used_live_data,
    )


@router.get(
    "/api/v1/recipes",
    response_model=list[AppRecipe],
    dependencies=[Depends(verify_api_auth)],
)
async def list_recipes(
    store: StateStore = Depends(get_store),
    registry: ProviderRegistry = Depends(get_registry),
) -> list[AppRecipe]:
    recipes = await store.list_recipes()
    return [_mask_recipe_secrets(recipe, registry) for recipe in recipes]


@router.put(
    "/api/v1/recipes/{recipe_id}",
    response_model=AppRecipe,
    dependencies=[Depends(verify_api_auth)],
)
async def put_recipe(
    recipe_id: str,
    recipe: AppRecipe,
    store: StateStore = Depends(get_store),
    registry: ProviderRegistry = Depends(get_registry),
) -> AppRecipe:
    if not registry.has(recipe.type):
        known = ", ".join(registry.list_types())
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown recipe type '{recipe.type}'. Known types: {known}",
        )

    merged_config = dict(recipe.config)
    secret_keys = _secret_field_keys(registry, recipe.type)
    if secret_keys:
        existing: AppRecipe | None = None
        for key in secret_keys:
            if merged_config.get(key) == SECRET_MASK:
                if existing is None:
                    existing = await store.get_recipe(recipe_id)
                if (
                    existing is not None
                    and existing.type == recipe.type
                    and isinstance(existing.config.get(key), str)
                    and existing.config.get(key)
                ):
                    merged_config[key] = existing.config[key]
                else:
                    merged_config.pop(key, None)

    saved = recipe.model_copy(update={"id": recipe_id, "config": merged_config})
    stored = await store.upsert_recipe(saved)
    return _mask_recipe_secrets(stored, registry)


@router.delete(
    "/api/v1/recipes/{recipe_id}",
    dependencies=[Depends(verify_api_auth)],
)
async def delete_recipe(
    recipe_id: str,
    store: StateStore = Depends(get_store),
) -> dict[str, Any]:
    deleted = await store.delete_recipe(recipe_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipe not found")
    return {"status": "deleted", "id": recipe_id}


@router.post(
    "/api/v1/recipes/{recipe_id}/push",
    response_model=DisplayResult,
    dependencies=[Depends(verify_api_auth)],
)
async def push_recipe(
    recipe_id: str,
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> DisplayResult:
    try:
        return await orchestrator.push_recipe(recipe_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except (httpx.HTTPError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Upstream provider error: {exc}",
        ) from exc


@router.get(
    "/api/v1/schedules",
    response_model=list[ScheduledMessage],
    dependencies=[Depends(verify_api_auth)],
)
async def list_schedules(store: StateStore = Depends(get_store)) -> list[ScheduledMessage]:
    return await store.list_schedules()


@router.put(
    "/api/v1/schedules/{schedule_id}",
    response_model=ScheduledMessage,
    dependencies=[Depends(verify_api_auth)],
)
async def put_schedule(
    schedule_id: str,
    schedule: ScheduledMessage,
    store: StateStore = Depends(get_store),
) -> ScheduledMessage:
    if not croniter.is_valid(schedule.cron):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid cron expression: {schedule.cron}",
        )
    saved = schedule.model_copy(update={"id": schedule_id})
    return await store.upsert_schedule(saved)


@router.delete(
    "/api/v1/schedules/{schedule_id}",
    dependencies=[Depends(verify_api_auth)],
)
async def delete_schedule(
    schedule_id: str,
    store: StateStore = Depends(get_store),
) -> dict[str, Any]:
    deleted = await store.delete_schedule(schedule_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Schedule not found")
    return {"status": "deleted", "id": schedule_id}


@router.post(
    "/internal/tick",
    response_model=TickSummary,
    dependencies=[Depends(verify_tick_auth)],
)
async def internal_tick(
    orchestrator: Orchestrator = Depends(get_orchestrator),
) -> TickSummary:
    return await orchestrator.tick()


@router.get(
    "/api/v1/system/update/status",
    response_model=UpdateStatusResponse,
    dependencies=[Depends(verify_api_auth)],
)
async def get_update_status(
    force: bool = False,
    updater: UpdateService = Depends(get_updater),
) -> UpdateStatusResponse:
    return await updater.get_status(force=force)


@router.post(
    "/api/v1/system/update/apply",
    response_model=UpdateApplyResponse,
    dependencies=[Depends(verify_api_auth)],
)
async def apply_system_update(
    updater: UpdateService = Depends(get_updater),
) -> UpdateApplyResponse:
    try:
        return await updater.apply_update()
    except UpdateConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except UpdateNotAllowedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except UpdateFailedError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
        ) from exc
