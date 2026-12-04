from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from splitflap_middleware.formatter import format_to_grid
from splitflap_middleware.models import ChannelDescriptor, ConfigFieldSchema
from splitflap_middleware.providers.base import ProviderContext, RecipeProvider


class SpotifyProvider(RecipeProvider):
    """Clean Spotify Now Playing stub ready for OAuth access_token configuration."""

    def descriptor(self) -> ChannelDescriptor:
        return ChannelDescriptor(
            type="spotify",
            name="Spotify Now Playing",
            description="Show the track currently playing on your Spotify account.",
            icon="music_note",
            category="lifestyle",
            default_refresh_minutes=1,
            requires_auth=True,
            auth_url="/api/v1/auth/spotify/start",
            fields=[
                ConfigFieldSchema(
                    key="access_token",
                    label="Access Token",
                    type="secret",
                    helper_text="Optional manual token until OAuth is configured",
                ),
            ],
        )

    def sample_preview(self, config: dict[str, Any], rows: int, cols: int) -> str:
        placeholder = "SPT" if rows * cols <= 3 else "SPOTIFY"
        return format_to_grid(placeholder, rows, cols)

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
        access_token = str(config.get("access_token") or "").strip()
        if not access_token:
            placeholder = "SPT" if ctx.rows * ctx.cols <= 3 else "SPOTIFY"
            return format_to_grid(placeholder, ctx.rows, ctx.cols)

        try:
            resp = await ctx.http_client.get(
                "https://api.spotify.com/v1/me/player/currently-playing",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if resp.status_code == 204 or resp.status_code >= 400:
                return format_to_grid(
                    "PAUSED" if ctx.rows * ctx.cols > 3 else "SPT", ctx.rows, ctx.cols
                )
            item = resp.json().get("item") or {}
            title = str(item.get("name") or "SPT")
            return format_to_grid(title, ctx.rows, ctx.cols)
        except Exception:
            return format_to_grid("SPT", ctx.rows, ctx.cols)
