from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from splitflap_middleware.formatter import format_to_grid
from splitflap_middleware.models import ChannelDescriptor, ConfigFieldSchema, FieldOption
from splitflap_middleware.providers.base import ProviderContext, RecipeProvider

_SHORT_BY_CATEGORY = {
    "all": ["NOW", "JOY", "ZEN", "TRY", "RUN", "FLY", "YES"],
    "inspirational": ["NOW", "FLY", "WIN", "TRY", "AIM"],
    "tech": ["DEV", "RUN", "API", "GIT", "OPS"],
    "humor": ["LOL", "OMG", "YAY", "NAP", "BRB"],
}

_WIDE_BY_CATEGORY = {
    "all": [
        "STAY HUNGRY",
        "LESS IS MORE",
        "KEEP MOVING",
        "SHIP IT NOW",
        "MAKE IT SO",
        "DO GOOD WORK",
        "START TODAY",
    ],
    "inspirational": ["STAY HUNGRY", "KEEP MOVING", "START TODAY", "DREAM BIG"],
    "tech": ["SHIP IT NOW", "CODE CLEAN", "ZERO BUGS", "PUSH MAIN"],
    "humor": ["COFFEE FIRST", "WORKS ON MINE", "NEEDS MORE RAM", "BRB LUNCH"],
}


class QuotesProvider(RecipeProvider):
    """Curated short quote rotator adapted to board width."""

    def descriptor(self) -> ChannelDescriptor:
        return ChannelDescriptor(
            type="quotes",
            name="Daily Quotes",
            description="Curated short quotes and mantras sized for your split-flap board.",
            icon="format_quote",
            category="lifestyle",
            default_refresh_minutes=60,
            fields=[
                ConfigFieldSchema(
                    key="category",
                    label="Category",
                    type="select",
                    default="all",
                    options=[
                        FieldOption(label="All", value="all"),
                        FieldOption(label="Inspirational", value="inspirational"),
                        FieldOption(label="Tech", value="tech"),
                        FieldOption(label="Humor", value="humor"),
                    ],
                ),
            ],
        )

    def _select_quote(
        self, config: dict[str, Any], rows: int, cols: int, now: datetime
    ) -> str:
        custom_quotes = config.get("quotes")
        category = str(config.get("category") or "all").strip().lower()
        if isinstance(custom_quotes, list) and custom_quotes:
            pool = [str(q) for q in custom_quotes]
        elif rows * cols <= 3:
            pool = _SHORT_BY_CATEGORY.get(category, _SHORT_BY_CATEGORY["all"])
        else:
            pool = _WIDE_BY_CATEGORY.get(category, _WIDE_BY_CATEGORY["all"])

        if "index" in config:
            idx = int(config["index"]) % len(pool)
        else:
            rotate_minutes = max(1, int(config.get("rotate_minutes", 60)))
            slot = int(now.timestamp() // (rotate_minutes * 60))
            idx = slot % len(pool)

        return format_to_grid(pool[idx], rows, cols)

    def sample_preview(self, config: dict[str, Any], rows: int, cols: int) -> str:
        sample_cfg = dict(config)
        sample_cfg.setdefault("index", 0)
        return self._select_quote(sample_cfg, rows, cols, datetime.now(timezone.utc))

    async def fetch_text(self, config: dict[str, Any], rows: int, cols: int) -> str:
        return self._select_quote(config, rows, cols, datetime.now(timezone.utc))

    async def render(self, config: dict[str, Any], ctx: ProviderContext) -> str:
        return self._select_quote(config, ctx.rows, ctx.cols, ctx.now)
