from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from splitflap_middleware.formatter import format_sports, format_to_grid
from splitflap_middleware.models import ChannelDescriptor, ConfigFieldSchema, FieldOption
from splitflap_middleware.providers.base import ProviderContext, RecipeProvider

_LEAGUE_MAP = {
    "nfl": ("football", "nfl"),
    "ncaaf": ("football", "college-football"),
    "nba": ("basketball", "nba"),
    "wnba": ("basketball", "wnba"),
    "mlb": ("baseball", "mlb"),
    "nhl": ("hockey", "nhl"),
    "mls": ("soccer", "usa.1"),
    "epl": ("soccer", "eng.1"),
}


class SportsProvider(RecipeProvider):
    """Keyless ESPN public scoreboard JSON provider."""

    def descriptor(self) -> ChannelDescriptor:
        return ChannelDescriptor(
            type="sports",
            name="Sports Scores",
            description="Live and final game scores via ESPN public scoreboards.",
            icon="sports_football",
            category="live",
            default_refresh_minutes=5,
            fields=[
                ConfigFieldSchema(
                    key="league",
                    label="League",
                    type="select",
                    default="NFL",
                    options=[
                        FieldOption(label="NFL", value="NFL"),
                        FieldOption(label="MLB", value="MLB"),
                        FieldOption(label="NBA", value="NBA"),
                        FieldOption(label="NHL", value="NHL"),
                    ],
                ),
                ConfigFieldSchema(
                    key="team",
                    label="Team Abbreviation",
                    type="text",
                    required=True,
                    placeholder="KC",
                    helper_text="3-letter team abbreviation or name",
                ),
            ],
        )

    def sample_preview(self, config: dict[str, Any], rows: int, cols: int) -> str:
        team = str(config.get("team") or "KC").strip().upper() or "KC"
        opponent = "BUF" if team != "BUF" else "KC"
        return format_sports(team, 24, opponent, 20, rows, cols, focus_team=team)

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
        league_key = str(config.get("league") or "nfl").strip().lower()
        sport, league_slug = _LEAGUE_MAP.get(league_key, ("football", league_key))
        team_filter = str(config.get("team") or "").strip().upper()

        url = f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league_slug}/scoreboard"
        resp = await ctx.http_client.get(url)
        resp.raise_for_status()
        events = resp.json().get("events") or []

        selected_event = None
        for event in events:
            competitions = event.get("competitions") or []
            if not competitions:
                continue
            competitors = competitions[0].get("competitors") or []
            if not team_filter:
                selected_event = competitions[0]
                break
            for comp in competitors:
                team_info = comp.get("team") or {}
                abbr = str(team_info.get("abbreviation") or "").upper()
                name = str(team_info.get("displayName") or "").upper()
                if team_filter == abbr or team_filter in name:
                    selected_event = competitions[0]
                    break
            if selected_event is not None:
                break

        if selected_event is None:
            fallback = team_filter or league_key.upper()
            return format_to_grid(fallback, ctx.rows, ctx.cols)

        competitors = selected_event.get("competitors") or []
        home = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if home is None or away is None:
            if len(competitors) >= 2:
                away, home = competitors[0], competitors[1]
            else:
                return format_to_grid(team_filter or league_key.upper(), ctx.rows, ctx.cols)

        away_abbr = str((away.get("team") or {}).get("abbreviation") or "AWY")
        home_abbr = str((home.get("team") or {}).get("abbreviation") or "HME")
        away_score = str(away.get("score") or "0")
        home_score = str(home.get("score") or "0")

        return format_sports(
            away_abbr=away_abbr,
            away_score=away_score,
            home_abbr=home_abbr,
            home_score=home_score,
            rows=ctx.rows,
            cols=ctx.cols,
            focus_team=team_filter or None,
        )
