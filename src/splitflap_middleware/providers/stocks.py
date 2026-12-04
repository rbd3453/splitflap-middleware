from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from splitflap_middleware.formatter import format_to_grid
from splitflap_middleware.models import ChannelDescriptor, ConfigFieldSchema
from splitflap_middleware.providers.base import ProviderContext, RecipeProvider


class StocksProvider(RecipeProvider):
    """Lightweight stock ticker provider with graceful fallback on upstream errors."""

    def descriptor(self) -> ChannelDescriptor:
        return ChannelDescriptor(
            type="stocks",
            name="Stock Ticker",
            description="Display stock ticker symbols and latest market prices.",
            icon="show_chart",
            category="live",
            default_refresh_minutes=15,
            fields=[
                ConfigFieldSchema(
                    key="symbol",
                    label="Ticker Symbol",
                    type="text",
                    required=True,
                    placeholder="GOOG",
                ),
            ],
        )

    def sample_preview(self, config: dict[str, Any], rows: int, cols: int) -> str:
        symbol = str(config.get("symbol") or "GOOG").strip().upper() or "GOOG"
        if rows * cols <= 3:
            return format_to_grid(symbol[:3], rows, cols)
        return format_to_grid(f"{symbol} 185.40", rows, cols)

    async def fetch_text(self, config: dict[str, Any], rows: int, cols: int) -> str:
        async with httpx.AsyncClient(timeout=10.0) as client:
            ctx = ProviderContext(
                rows=rows,
                cols=cols,
                timezone="UTC",
                http_client=client,
                now=datetime.now(timezone.utc),
            )
            return await self.render(config, ctx)

    async def render(self, config: dict[str, Any], ctx: ProviderContext) -> str:
        symbol = str(config.get("symbol") or "AAPL").strip().upper()
        total = ctx.rows * ctx.cols

        try:
            resp = await ctx.http_client.get(
                f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
                params={"interval": "1d", "range": "1d"},
                headers={"User-Agent": "splitflap-middleware/0.1"},
            )
            resp.raise_for_status()
            result = (resp.json().get("chart") or {}).get("result") or []
            meta = (result[0] or {}).get("meta") if result else {}
            price = meta.get("regularMarketPrice") if isinstance(meta, dict) else None
            if price is None:
                return format_to_grid(symbol, ctx.rows, ctx.cols)

            num_price = float(price)
            if total <= 3:
                rounded = str(round(num_price))
                text = rounded if (config.get("show_price") and len(rounded) <= 3) else symbol[:3]
                return format_to_grid(text, ctx.rows, ctx.cols)

            price_str = f"{num_price:.2f}"
            candidate = f"{symbol} {price_str}"
            if ctx.rows == 1 and len(candidate) > ctx.cols:
                candidate = f"{symbol} {round(num_price)}"
            return format_to_grid(candidate, ctx.rows, ctx.cols)
        except Exception:
            return format_to_grid(symbol, ctx.rows, ctx.cols)
