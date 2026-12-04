from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest
import respx

from splitflap_middleware.providers import ProviderContext, get_provider


def _ctx(client: httpx.AsyncClient, rows: int = 1, cols: int = 3) -> ProviderContext:
    return ProviderContext(
        rows=rows,
        cols=cols,
        timezone="America/Chicago",
        http_client=client,
        now=datetime(2026, 6, 1, 15, 30, tzinfo=timezone.utc),  # 10:30 AM Chicago
    )


@respx.mock
@pytest.mark.asyncio
async def test_weather_provider_open_meteo_mocked() -> None:
    respx.get("https://geocoding-api.open-meteo.com/v1/search").mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"latitude": 41.88, "longitude": -87.63}]},
        )
    )
    respx.get("https://api.open-meteo.com/v1/forecast").mock(
        return_value=httpx.Response(
            200,
            json={"current": {"temperature_2m": 72.2, "weather_code": 0}},
        )
    )

    provider = get_provider("weather")
    provider.clear_cache()
    async with httpx.AsyncClient() as client:
        assert await provider.render({"city": "Chicago"}, _ctx(client, 1, 3)) == "72F"
        assert await provider.render({"city": "Chicago"}, _ctx(client, 2, 6)) == "72F   CLEAR "


@respx.mock
@pytest.mark.asyncio
async def test_weather_provider_zip_city_state_direct_coords_and_cache() -> None:
    provider = get_provider("weather")
    provider.clear_cache()

    def _geo_handler(request: httpx.Request) -> httpx.Response:
        name = request.url.params.get("name", "")
        if name in {"64151", "Kansas City, MO"}:
            return httpx.Response(200, json={"results": []})
        if name == "Kansas City":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {"latitude": 39.11, "longitude": -94.63, "admin1": "Kansas", "country_code": "US"},
                        {"latitude": 39.10, "longitude": -94.58, "admin1": "Missouri", "country_code": "US"},
                    ]
                },
            )
        return httpx.Response(200, json={"results": []})

    geo_route = respx.get("https://geocoding-api.open-meteo.com/v1/search").mock(
        side_effect=_geo_handler
    )
    zip_route = respx.get("https://api.zippopotam.us/us/64151").mock(
        return_value=httpx.Response(
            200,
            json={"places": [{"latitude": "39.24", "longitude": "-94.64"}]},
        )
    )
    forecast_route = respx.get("https://api.open-meteo.com/v1/forecast").mock(
        return_value=httpx.Response(
            200,
            json={"current": {"temperature_2m": 72.0, "weather_code": 0}},
        )
    )

    async with httpx.AsyncClient() as client:
        # 1. US ZIP fallback to Zippopotam.us + in-memory cache hit on second call
        assert await provider.render({"location": "64151"}, _ctx(client, 1, 3)) == "72F"
        assert zip_route.call_count == 1
        assert await provider.render({"location": "64151"}, _ctx(client, 1, 3)) == "72F"
        assert zip_route.call_count == 1  # served from cache

        # 2. "Kansas City, MO" retries "Kansas City" and picks Missouri (39.10, -94.58)
        assert await provider.render({"location": "Kansas City, MO"}, _ctx(client, 1, 3)) == "72F"
        last_forecast_params = forecast_route.calls[-1].request.url.params
        assert last_forecast_params["latitude"] == "39.1"
        assert last_forecast_params["longitude"] == "-94.58"

        # 3. Direct "lat,lon" skips geocoding completely
        geo_calls_before = geo_route.call_count
        assert await provider.render({"location": "39.24,-94.64"}, _ctx(client, 1, 3)) == "72F"
        assert geo_route.call_count == geo_calls_before
        direct_params = forecast_route.calls[-1].request.url.params
        assert direct_params["latitude"] == "39.24"
        assert direct_params["longitude"] == "-94.64"


@pytest.mark.asyncio
async def test_clock_provider_timezone_aware() -> None:
    provider = get_provider("clock")
    async with httpx.AsyncClient() as client:
        assert await provider.render({}, _ctx(client, 1, 3)) == "10A"
        assert await provider.render({}, _ctx(client, 1, 8)) == "10:30 AM"
        assert await provider.render({"use_24h": True}, _ctx(client, 1, 8)) == "10:30   "


@respx.mock
@pytest.mark.asyncio
async def test_sports_provider_espn_mocked() -> None:
    respx.get("https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard").mock(
        return_value=httpx.Response(
            200,
            json={
                "events": [
                    {
                        "competitions": [
                            {
                                "competitors": [
                                    {"homeAway": "away", "score": "24", "team": {"abbreviation": "KC"}},
                                    {"homeAway": "home", "score": "20", "team": {"abbreviation": "BUF"}},
                                ]
                            }
                        ]
                    }
                ]
            },
        )
    )

    provider = get_provider("sports")
    async with httpx.AsyncClient() as client:
        assert await provider.render({"league": "nfl", "team": "KC"}, _ctx(client, 1, 3)) == "KC "
        assert await provider.render({"league": "nfl", "team": "KC"}, _ctx(client, 2, 6)) == "KC 24 BUF 20"


@respx.mock
@pytest.mark.asyncio
async def test_flights_provider_opensky_mocked() -> None:
    respx.get("https://opensky-network.org/api/states/all").mock(
        return_value=httpx.Response(
            200,
            json={
                "states": [
                    ["abc", "DAL412  ", "United States", 0, 0, -87.62, 41.88, 3048.0, False],
                ]
            },
        )
    )

    provider = get_provider("flights")
    async with httpx.AsyncClient() as client:
        assert await provider.render({"latitude": 41.88, "longitude": -87.63}, _ctx(client, 1, 3)) == "DAL"
        assert await provider.render({"airport": "ORD"}, _ctx(client, 2, 6)) == "DAL412ORD   "


@pytest.mark.asyncio
async def test_quotes_provider_adapts_to_width() -> None:
    provider = get_provider("quotes")
    async with httpx.AsyncClient() as client:
        short_out = await provider.render({"index": 0}, _ctx(client, 1, 3))
        wide_out = await provider.render({"index": 0}, _ctx(client, 2, 6))
        assert len(short_out) == 3
        assert short_out == "NOW"
        assert wide_out == "STAY  HUNGRY"


@respx.mock
@pytest.mark.asyncio
async def test_stocks_provider_success_and_graceful_fallback() -> None:
    route = respx.get("https://query1.finance.yahoo.com/v8/finance/chart/AAPL").mock(
        return_value=httpx.Response(
            200,
            json={"chart": {"result": [{"meta": {"regularMarketPrice": 215.4}}]}},
        )
    )
    provider = get_provider("stocks")
    async with httpx.AsyncClient() as client:
        assert await provider.render({"symbol": "AAPL", "show_price": True}, _ctx(client, 1, 3)) == "215"
        assert await provider.render({"symbol": "AAPL"}, _ctx(client, 2, 6)) == "AAPL  215.40"

        route.mock(return_value=httpx.Response(503))
        assert await provider.render({"symbol": "AAPL"}, _ctx(client, 1, 3)) == "AAP"


@pytest.mark.asyncio
async def test_spotify_provider_stub() -> None:
    provider = get_provider("spotify")
    async with httpx.AsyncClient() as client:
        assert await provider.render({}, _ctx(client, 1, 3)) == "SPT"
        assert await provider.render({}, _ctx(client, 1, 8)) == "SPOTIFY "
