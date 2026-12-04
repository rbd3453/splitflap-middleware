from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from splitflap_middleware.formatter import format_clock
from splitflap_middleware.models import ChannelDescriptor, ConfigFieldSchema, FieldOption
from splitflap_middleware.providers.base import ProviderContext, RecipeProvider


class ClockProvider(RecipeProvider):
    """Timezone-aware 12h/24h clock provider."""

    def descriptor(self) -> ChannelDescriptor:
        return ChannelDescriptor(
            type="clock",
            name="Digital Clock",
            description="Timezone-aware 12-hour or 24-hour local time display.",
            icon="schedule",
            category="info",
            default_refresh_minutes=1,
            fields=[
                ConfigFieldSchema(
                    key="format",
                    label="Time Format",
                    type="select",
                    default="12h",
                    options=[
                        FieldOption(label="12-Hour", value="12h"),
                        FieldOption(label="24-Hour", value="24h"),
                    ],
                ),
                ConfigFieldSchema(
                    key="timezone",
                    label="Timezone",
                    type="text",
                    default="America/Chicago",
                    placeholder="America/Chicago",
                ),
            ],
        )

    @staticmethod
    def _is_24h(config: dict[str, Any]) -> bool:
        if "format" in config:
            return str(config["format"]).strip().lower() == "24h"
        return bool(config.get("use_24h", False))

    def sample_preview(self, config: dict[str, Any], rows: int, cols: int) -> str:
        sample_dt = datetime(2026, 6, 1, 22, 28)
        return format_clock(sample_dt, rows, cols, use_24h=self._is_24h(config))

    async def fetch_text(self, config: dict[str, Any], rows: int, cols: int) -> str:
        tz_name = str(config.get("timezone") or "UTC")
        try:
            tz: ZoneInfo | timezone = ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            tz = timezone.utc
        local_dt = datetime.now(timezone.utc).astimezone(tz)
        return format_clock(local_dt, rows, cols, use_24h=self._is_24h(config))

    async def render(self, config: dict[str, Any], ctx: ProviderContext) -> str:
        tz_name = str(config.get("timezone") or ctx.timezone or "UTC")
        try:
            tz: ZoneInfo | timezone = ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            tz = timezone.utc

        base_dt = ctx.now if ctx.now.tzinfo is not None else ctx.now.replace(tzinfo=timezone.utc)
        local_dt = base_dt.astimezone(tz)
        return format_clock(local_dt, ctx.rows, ctx.cols, use_24h=self._is_24h(config))
