from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from croniter import croniter

from splitflap_middleware.config import Settings
from splitflap_middleware.formatter import DEFAULT_CHARACTER_SET, format_to_grid
from splitflap_middleware.models import (
    AppRecipe,
    DisplayPayload,
    DisplayResult,
    RuntimeState,
    ScheduledMessage,
    TickSummary,
)
from splitflap_middleware.providers import ProviderContext, ProviderRegistry, default_registry
from splitflap_middleware.storage.base import StateStore
from splitflap_middleware.transport.base import BoardTransport

logger = logging.getLogger("splitflap_middleware.orchestrator")


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _get_zoneinfo(tz_name: str) -> ZoneInfo | timezone:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return timezone.utc


class Orchestrator:
    """Stateless-safe scheduler, priority resolver, deduplicator, and transient manager."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: StateStore,
        transport: BoardTransport,
        http_client: httpx.AsyncClient,
        registry: ProviderRegistry | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.transport = transport
        self.http_client = http_client
        self.registry = registry or default_registry

    async def resolve_dimensions(self) -> tuple[int, int, str]:
        layout = await self.store.get_layout()
        board = await self.store.get_board_cache()
        charset = board.character_set if board else DEFAULT_CHARACTER_SET
        if layout is not None:
            return layout.rows, layout.cols, charset
        if board is not None:
            return board.dimensions.rows, board.dimensions.cols, charset
        return 1, 3, charset

    async def _send_to_board(
        self,
        *,
        formatted_text: str,
        transient: bool,
        hold_seconds: int,
        priority: int,
    ) -> None:
        await self.transport.send_display(
            text=formatted_text,
            transient=transient,
            hold_seconds=hold_seconds,
            priority=priority,
        )

    async def dispatch_display(
        self,
        payload: DisplayPayload,
        *,
        now: datetime | None = None,
    ) -> DisplayResult:
        utc_now = _ensure_utc(now)
        rows, cols, charset = await self.resolve_dimensions()

        if payload.layout is not None:
            rows, cols = payload.layout.rows, payload.layout.cols
        else:
            if payload.rows is not None:
                rows = payload.rows
            if payload.cols is not None:
                cols = payload.cols

        formatted = format_to_grid(payload.text, rows, cols, character_set=charset)
        runtime = await self.store.get_runtime_state()

        if not payload.force and formatted == runtime.last_displayed_text:
            return DisplayResult(
                dispatched=False,
                formatted_text=formatted,
                rows=rows,
                cols=cols,
                transient=payload.transient,
                reason="deduplicated",
            )

        await self._send_to_board(
            formatted_text=formatted,
            transient=payload.transient,
            hold_seconds=payload.hold_seconds,
            priority=payload.priority,
        )

        runtime.last_displayed_text = formatted
        if payload.transient:
            runtime.revert_at = utc_now + timedelta(seconds=payload.hold_seconds)
            runtime.active_priority = payload.priority
        else:
            runtime.base_text = formatted
            runtime.revert_at = None
            runtime.active_priority = 0

        await self.store.save_runtime_state(runtime)
        return DisplayResult(
            dispatched=True,
            formatted_text=formatted,
            rows=rows,
            cols=cols,
            transient=payload.transient,
            reason="ok",
        )

    async def evaluate_recipe(
        self,
        recipe: AppRecipe,
        *,
        now: datetime | None = None,
    ) -> str:
        utc_now = _ensure_utc(now)
        rows, cols, charset = await self.resolve_dimensions()
        provider = self.registry.get(recipe.type)
        ctx = ProviderContext(
            rows=rows,
            cols=cols,
            timezone=self.settings.timezone,
            http_client=self.http_client,
            now=utc_now,
        )
        raw = await provider.render(recipe.config, ctx)
        return format_to_grid(raw, rows, cols, character_set=charset)

    async def push_recipe(
        self,
        recipe_id: str,
        *,
        now: datetime | None = None,
    ) -> DisplayResult:
        utc_now = _ensure_utc(now)
        recipe = await self.store.get_recipe(recipe_id)
        if recipe is None:
            raise KeyError(f"Recipe not found: {recipe_id}")

        formatted = await self.evaluate_recipe(recipe, now=utc_now)
        runtime = await self.store.get_runtime_state()
        runtime.recipe_last_run[recipe.id] = utc_now.isoformat()
        await self.store.save_runtime_state(runtime)

        return await self.dispatch_display(
            DisplayPayload(
                text=formatted,
                transient=recipe.transient,
                hold_seconds=recipe.hold_seconds if recipe.transient else 0,
                priority=recipe.priority,
                force=True,
            ),
            now=utc_now,
        )

    def _is_transient_active(self, runtime: RuntimeState, utc_now: datetime) -> bool:
        if runtime.revert_at is None:
            return False
        return utc_now < _ensure_utc(runtime.revert_at)

    def _recipe_due(self, recipe: AppRecipe, runtime: RuntimeState, utc_now: datetime) -> bool:
        last_iso = runtime.recipe_last_run.get(recipe.id)
        if not last_iso:
            return True
        try:
            last_run = _ensure_utc(datetime.fromisoformat(last_iso))
        except ValueError:
            return True
        return (utc_now - last_run) >= timedelta(minutes=recipe.refresh_interval_minutes)

    async def tick(self, now: datetime | None = None) -> TickSummary:
        """Run one stateless scheduling pass: revert check -> schedules -> recipes."""
        utc_now = _ensure_utc(now)
        rows, cols, charset = await self.resolve_dimensions()
        runtime = await self.store.get_runtime_state()
        reverted = False
        dispatched_text: str | None = None

        # 1. Transient Revert Check
        if runtime.revert_at is not None and utc_now >= _ensure_utc(runtime.revert_at):
            restore_text = format_to_grid(runtime.base_text, rows, cols, character_set=charset)
            runtime.revert_at = None
            runtime.active_priority = 0
            if restore_text != runtime.last_displayed_text:
                await self._send_to_board(
                    formatted_text=restore_text,
                    transient=False,
                    hold_seconds=0,
                    priority=0,
                )
                runtime.last_displayed_text = restore_text
                dispatched_text = restore_text
            reverted = True
            await self.store.save_runtime_state(runtime)

        # 2. Scheduled Messages (cron in configured timezone)
        schedules = [s for s in await self.store.list_schedules() if s.enabled]
        schedules.sort(key=lambda s: (-s.priority, s.id))

        tz = _get_zoneinfo(self.settings.timezone)
        local_minute = utc_now.astimezone(tz).replace(second=0, microsecond=0)
        minute_key = local_minute.strftime("%Y-%m-%dT%H:%M")

        evaluated_schedules = 0
        for schedule in schedules:
            evaluated_schedules += 1
            if self._is_transient_active(runtime, utc_now) and schedule.priority <= runtime.active_priority:
                continue
            if runtime.schedule_last_fired.get(schedule.id) == minute_key:
                continue
            if not croniter.match(schedule.cron, local_minute):
                continue

            formatted = format_to_grid(schedule.text, rows, cols, character_set=charset)
            runtime.schedule_last_fired[schedule.id] = minute_key
            if formatted != runtime.last_displayed_text:
                await self._send_to_board(
                    formatted_text=formatted,
                    transient=schedule.transient,
                    hold_seconds=schedule.hold_seconds,
                    priority=schedule.priority,
                )
                runtime.last_displayed_text = formatted
                dispatched_text = formatted
            if schedule.transient:
                runtime.revert_at = utc_now + timedelta(seconds=schedule.hold_seconds)
                runtime.active_priority = schedule.priority
            else:
                runtime.base_text = formatted
                runtime.revert_at = None
                runtime.active_priority = 0

            await self.store.save_runtime_state(runtime)
            return TickSummary(
                evaluated_schedules=evaluated_schedules,
                evaluated_recipes=0,
                dispatched_text=dispatched_text,
                reverted=reverted,
                skipped_reason="deduplicated" if dispatched_text is None else None,
            )

        # 3. App Recipes (ordered by priority descending)
        recipes = [r for r in await self.store.list_recipes() if r.enabled]
        recipes.sort(key=lambda r: (-r.priority, r.id))

        evaluated_recipes = 0
        transient_active = self._is_transient_active(runtime, utc_now)
        errors: list[str] = []

        for recipe in recipes:
            evaluated_recipes += 1
            if transient_active and recipe.priority <= runtime.active_priority:
                continue
            if not self._recipe_due(recipe, runtime, utc_now):
                continue

            try:
                formatted = await self.evaluate_recipe(recipe, now=utc_now)
            except Exception as exc:
                logger.warning(
                    "Recipe '%s' (%s) failed during tick: %s",
                    recipe.id,
                    recipe.type,
                    exc,
                )
                errors.append(f"{recipe.id}: {exc}")
                continue

            runtime.recipe_last_run[recipe.id] = utc_now.isoformat()

            if formatted == runtime.last_displayed_text:
                await self.store.save_runtime_state(runtime)
                return TickSummary(
                    evaluated_schedules=evaluated_schedules,
                    evaluated_recipes=evaluated_recipes,
                    dispatched_text=dispatched_text,
                    reverted=reverted,
                    skipped_reason="deduplicated",
                    errors=errors,
                )

            await self._send_to_board(
                formatted_text=formatted,
                transient=recipe.transient,
                hold_seconds=recipe.hold_seconds if recipe.transient else 0,
                priority=recipe.priority,
            )
            runtime.last_displayed_text = formatted
            if recipe.transient and recipe.hold_seconds > 0:
                runtime.revert_at = utc_now + timedelta(seconds=recipe.hold_seconds)
                runtime.active_priority = recipe.priority
            else:
                runtime.base_text = formatted
                runtime.revert_at = None
                runtime.active_priority = 0
            await self.store.save_runtime_state(runtime)
            return TickSummary(
                evaluated_schedules=evaluated_schedules,
                evaluated_recipes=evaluated_recipes,
                dispatched_text=formatted,
                reverted=reverted,
                errors=errors,
            )

        return TickSummary(
            evaluated_schedules=evaluated_schedules,
            evaluated_recipes=evaluated_recipes,
            dispatched_text=dispatched_text,
            reverted=reverted,
            skipped_reason="active_transient" if transient_active and recipes else None,
            errors=errors,
        )
