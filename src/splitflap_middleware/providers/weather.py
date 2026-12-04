from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

import httpx

from splitflap_middleware.formatter import format_weather
from splitflap_middleware.models import ChannelDescriptor, ConfigFieldSchema, FieldOption
from splitflap_middleware.providers.base import ProviderContext, RecipeProvider

_COORD_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
_US_ZIP_RE = re.compile(r"^\d{5}$")

_US_STATES = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "DC": "District of Columbia",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
}

_WMO_CONDITIONS = {
    0: "CLEAR",
    1: "MOSTLY CLEAR",
    2: "PARTLY CLOUDY",
    3: "OVERCAST",
    45: "FOG",
    48: "FOG",
    51: "DRIZZLE",
    53: "DRIZZLE",
    55: "DRIZZLE",
    61: "RAIN",
    63: "RAIN",
    65: "HEAVY RAIN",
    71: "SNOW",
    73: "SNOW",
    75: "HEAVY SNOW",
    80: "RAIN SHOWERS",
    81: "RAIN SHOWERS",
    82: "HEAVY RAIN",
    95: "THUNDERSTORM",
    96: "THUNDERSTORM",
    99: "THUNDERSTORM",
}


class WeatherProvider(RecipeProvider):
    """Keyless Open-Meteo + Zippopotam.us weather provider with location caching."""

    def __init__(self) -> None:
        self._geo_cache: dict[str, tuple[float, float]] = {}

    def clear_cache(self) -> None:
        self._geo_cache.clear()

    def descriptor(self) -> ChannelDescriptor:
        return ChannelDescriptor(
            type="weather",
            name="Local Weather",
            description="Current temperature and sky conditions via Open-Meteo.",
            icon="wb_sunny",
            category="info",
            default_refresh_minutes=15,
            fields=[
                ConfigFieldSchema(
                    key="location",
                    label="Location",
                    type="text",
                    required=True,
                    placeholder="64151, Kansas City, MO, or 39.24,-94.64",
                    helper_text="US ZIP, City, City, State, or lat,lon",
                ),
                ConfigFieldSchema(
                    key="units",
                    label="Temperature Units",
                    type="select",
                    default="F",
                    options=[
                        FieldOption(label="Fahrenheit (°F)", value="F"),
                        FieldOption(label="Celsius (°C)", value="C"),
                    ],
                ),
            ],
        )

    def sample_preview(self, config: dict[str, Any], rows: int, cols: int) -> str:
        unit = str(config.get("units") or config.get("unit") or "F").strip().upper()
        temp = 22 if unit == "C" else 72
        return format_weather(temp, "CLEAR", rows, cols, unit=unit)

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

    async def _geocode_open_meteo(
        self, name: str, count: int, ctx: ProviderContext
    ) -> list[dict[str, Any]]:
        resp = await ctx.http_client.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": name, "count": count, "language": "en", "format": "json"},
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []
        return [r for r in results if isinstance(r, dict)]

    async def _geocode_zippopotam(
        self, zip_code: str, ctx: ProviderContext
    ) -> tuple[float, float] | None:
        resp = await ctx.http_client.get(f"https://api.zippopotam.us/us/{zip_code}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        places = resp.json().get("places") or []
        if not places:
            return None
        first = places[0]
        return float(first["latitude"]), float(first["longitude"])

    @staticmethod
    def _pick_suffix_match(
        results: list[dict[str, Any]], suffix: str
    ) -> dict[str, Any]:
        clean_suffix = suffix.strip()
        state_full = _US_STATES.get(clean_suffix.upper(), "").lower()
        suffix_lower = clean_suffix.lower()

        for item in results:
            admin1 = str(item.get("admin1") or "").strip().lower()
            country_code = str(item.get("country_code") or "").strip().lower()
            country = str(item.get("country") or "").strip().lower()
            if state_full and admin1 == state_full:
                return item
            if suffix_lower and suffix_lower in {admin1, country_code, country}:
                return item
        return results[0]

    async def _resolve_coords(
        self, config: dict[str, Any], ctx: ProviderContext
    ) -> tuple[float, float]:
        if "latitude" in config and "longitude" in config:
            return float(config["latitude"]), float(config["longitude"])

        location = str(config.get("location") or config.get("city") or "Chicago").strip()

        # 1. Direct "lat,lon" coordinates
        coord_match = _COORD_RE.match(location)
        if coord_match:
            lat = float(coord_match.group(1))
            lon = float(coord_match.group(2))
            if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                return lat, lon

        cache_key = location.lower()
        if cache_key in self._geo_cache:
            return self._geo_cache[cache_key]

        coords: tuple[float, float] | None = None

        # 2. 5-digit US ZIP code -> Open-Meteo first, Zippopotam.us fallback
        if _US_ZIP_RE.match(location):
            results = await self._geocode_open_meteo(location, 1, ctx)
            if results:
                coords = (float(results[0]["latitude"]), float(results[0]["longitude"]))
            else:
                coords = await self._geocode_zippopotam(location, ctx)

        # 3. Comma-separated "City, State" / "City, Country"
        elif "," in location:
            results = await self._geocode_open_meteo(location, 1, ctx)
            if results:
                chosen = results[0]
            else:
                city_part, suffix_part = [p.strip() for p in location.split(",", 1)]
                retry_results = (
                    await self._geocode_open_meteo(city_part, 10, ctx) if city_part else []
                )
                chosen = (
                    self._pick_suffix_match(retry_results, suffix_part)
                    if retry_results
                    else None
                )
            if chosen is not None:
                coords = (float(chosen["latitude"]), float(chosen["longitude"]))

        # 4. Plain city name
        else:
            results = await self._geocode_open_meteo(location, 1, ctx)
            if results:
                coords = (float(results[0]["latitude"]), float(results[0]["longitude"]))

        if coords is None:
            raise ValueError(f"Location not found: {location}")

        self._geo_cache[cache_key] = coords
        return coords

    async def render(self, config: dict[str, Any], ctx: ProviderContext) -> str:
        lat, lon = await self._resolve_coords(config, ctx)
        unit = str(config.get("units") or config.get("unit") or "F").strip().upper()
        temp_unit = "celsius" if unit == "C" else "fahrenheit"

        resp = await ctx.http_client.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,weather_code",
                "temperature_unit": temp_unit,
            },
        )
        resp.raise_for_status()
        current = resp.json().get("current") or {}
        temp = float(current.get("temperature_2m", 0.0))
        code = int(current.get("weather_code", 0))
        condition = _WMO_CONDITIONS.get(code, "CLEAR")
        return format_weather(temp, condition, ctx.rows, ctx.cols, unit=unit)
