from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx

from splitflap_middleware.formatter import format_flight, format_to_grid
from splitflap_middleware.models import ChannelDescriptor, ConfigFieldSchema
from splitflap_middleware.providers.base import ProviderContext, RecipeProvider


class FlightsProvider(RecipeProvider):
    """OpenSky Network bounding-box overhead flight provider."""

    def descriptor(self) -> ChannelDescriptor:
        return ChannelDescriptor(
            type="flights",
            name="Overhead Flights",
            description="Track the nearest airborne aircraft passing near your coordinates.",
            icon="flight",
            category="live",
            default_refresh_minutes=2,
            default_transient=True,
            default_hold_seconds=45,
            fields=[
                ConfigFieldSchema(
                    key="lat",
                    label="Latitude",
                    type="number",
                    required=True,
                    placeholder="41.8781",
                ),
                ConfigFieldSchema(
                    key="lon",
                    label="Longitude",
                    type="number",
                    required=True,
                    placeholder="-87.6298",
                ),
                ConfigFieldSchema(
                    key="radius_miles",
                    label="Radius (miles)",
                    type="number",
                    default=10,
                    min_value=1,
                    max_value=50,
                ),
            ],
        )

    def sample_preview(self, config: dict[str, Any], rows: int, cols: int) -> str:
        airport = str(config.get("airport") or "ORD").strip().upper()
        return format_flight("DAL", "DAL412", airport, rows, cols)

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
        lat = float(config.get("lat", config.get("latitude", 41.8781)))
        lon = float(config.get("lon", config.get("longitude", -87.6298)))
        if "radius_deg" in config:
            radius = float(config["radius_deg"])
        else:
            radius_miles = float(config.get("radius_miles", 10))
            radius = max(0.01, radius_miles / 69.0)
        airport_hint = str(config.get("airport") or "").strip().upper()

        resp = await ctx.http_client.get(
            "https://opensky-network.org/api/states/all",
            params={
                "lamin": lat - radius,
                "lamax": lat + radius,
                "lomin": lon - radius,
                "lomax": lon + radius,
            },
        )
        resp.raise_for_status()
        states = resp.json().get("states") or []

        best_state: list[Any] | None = None
        best_dist = float("inf")
        for state in states:
            if not isinstance(state, list) or len(state) < 9:
                continue
            callsign = str(state[1] or "").strip()
            on_ground = bool(state[8])
            if not callsign or on_ground:
                continue
            s_lon = state[5]
            s_lat = state[6]
            if s_lat is not None and s_lon is not None:
                dist = (float(s_lat) - lat) ** 2 + (float(s_lon) - lon) ** 2
            else:
                dist = 999.0
            if dist < best_dist:
                best_dist = dist
                best_state = state

        if best_state is None:
            return format_to_grid("SKY", ctx.rows, ctx.cols)

        callsign = str(best_state[1] or "").strip().upper()
        airline_code = callsign[:3]
        details = airport_hint
        if not details and len(best_state) > 7 and best_state[7] is not None:
            alt_ft = round(float(best_state[7]) * 3.28084 / 1000)
            details = f"{alt_ft}K"
        return format_flight(airline_code, callsign, details, ctx.rows, ctx.cols)
