from __future__ import annotations

from datetime import date, datetime
from typing import Any

from splitflap_middleware.formatter import format_to_grid
from splitflap_middleware.models import ChannelDescriptor, ConfigFieldSchema
from splitflap_middleware.providers.base import RecipeProvider


class CountdownProvider(RecipeProvider):
    """Example drop-in plugin counting down days until a target YYYY-MM-DD date."""

    def descriptor(self) -> ChannelDescriptor:
        return ChannelDescriptor(
            type="countdown",
            name="Day Countdown",
            description="Count down remaining days to an upcoming trip or milestone.",
            icon="event",
            category="custom",
            default_refresh_minutes=60,
            fields=[
                ConfigFieldSchema(key="label", label="Event Label", type="text", default="TRIP", placeholder="TRIP"),
                ConfigFieldSchema(key="target_date", label="Target Date (YYYY-MM-DD)", type="text", required=True, placeholder="2026-12-25"),
            ],
        )

    def _format_days(self, label: str, days: int, rows: int, cols: int) -> str:
        if rows * cols <= 3:
            return format_to_grid(f"{days}D", rows, cols)
        full = f"{label} {days} DAYS"
        text = full if (rows > 1 or len(full) <= cols) else f"{label} {days}D"
        return format_to_grid(text, rows, cols)

    def sample_preview(self, config: dict[str, Any], rows: int, cols: int) -> str:
        label = str(config.get("label") or "TRIP").strip().upper() or "TRIP"
        return self._format_days(label, 14, rows, cols)

    async def fetch_text(self, config: dict[str, Any], rows: int, cols: int) -> str:
        label = str(config.get("label") or "TRIP").strip().upper() or "TRIP"
        raw_date = str(config.get("target_date") or "").strip()
        try:
            target = date.fromisoformat(raw_date)
            days = max(0, (target - datetime.now().date()).days)
        except ValueError:
            days = 0
        return self._format_days(label, days, rows, cols)
