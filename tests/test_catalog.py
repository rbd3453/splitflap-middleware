from __future__ import annotations

import shutil
from datetime import date, timedelta
from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient

from splitflap_middleware.config import load_settings
from splitflap_middleware.main import create_app
from splitflap_middleware.transport.http_lan import HttpLanTransport

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def _build_catalog_app(tmp_path: Path, *, enable_plugins: bool = True):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    settings = load_settings(
        options_path=tmp_path / "missing.json",
        env_file=tmp_path / "missing.env",
        container_data_dir=tmp_path,
        deploy_mode="local",
        board_host="http://192.168.0.90",
        data_dir=str(data_dir),
        enable_plugins=enable_plugins,
    )
    lan_client = httpx.AsyncClient(base_url="http://192.168.0.90")
    transport = HttpLanTransport("http://192.168.0.90", client=lan_client)
    return create_app(settings, transport=transport, start_scheduler=False)


def test_catalog_lists_all_builtin_channels_and_schemas(tmp_path: Path) -> None:
    app = _build_catalog_app(tmp_path)
    with TestClient(app) as client:
        resp = client.get("/api/v1/catalog")
        assert resp.status_code == 200
        body = resp.json()
        assert body["schema_version"] == 1

        channels = {ch["type"]: ch for ch in body["channels"]}
        assert set(channels.keys()) == {
            "weather",
            "clock",
            "sports",
            "flights",
            "quotes",
            "stocks",
            "spotify",
        }

        weather_fields = {f["key"]: f for f in channels["weather"]["fields"]}
        assert weather_fields["location"]["type"] == "text"
        assert weather_fields["location"]["required"] is True
        assert weather_fields["units"]["type"] == "select"
        assert [o["value"] for o in weather_fields["units"]["options"]] == ["F", "C"]

        flights = channels["flights"]
        assert flights["default_transient"] is True
        assert flights["default_hold_seconds"] == 45

        spotify = channels["spotify"]
        assert spotify["requires_auth"] is True
        assert spotify["auth_url"] == "/api/v1/auth/spotify/start"
        assert spotify["fields"][0]["type"] == "secret"


@respx.mock
def test_preview_sample_live_fallback_and_validation(tmp_path: Path) -> None:
    respx.get("https://geocoding-api.open-meteo.com/v1/search").mock(
        return_value=httpx.Response(
            200,
            json={"results": [{"latitude": 39.09, "longitude": -94.58}]},
        )
    )
    weather_route = respx.get("https://api.open-meteo.com/v1/forecast").mock(
        return_value=httpx.Response(
            200,
            json={"current": {"temperature_2m": 68.4, "weather_code": 0}},
        )
    )

    app = _build_catalog_app(tmp_path)
    with TestClient(app) as client:
        # Unknown channel -> 404
        assert (
            client.post("/api/v1/catalog/nonexistent/preview", json={"rows": 1, "cols": 3}).status_code
            == 404
        )

        # Exceeding max board size (> 256) -> 422
        assert (
            client.post("/api/v1/catalog/weather/preview", json={"rows": 16, "cols": 17}).status_code
            == 422
        )

        # Sample preview across 1x3, 1x8, 2x6 (zero network calls)
        for rows, cols, expected in (
            (1, 3, "72F"),
            (1, 8, "72F CLEA"),
            (2, 6, "72F   CLEAR "),
        ):
            res = client.post(
                "/api/v1/catalog/weather/preview",
                json={"config": {"location": "64151", "units": "F"}, "rows": rows, "cols": cols, "live": False},
            )
            assert res.status_code == 200
            data = res.json()
            assert data["used_live_data"] is False
            assert data["text"] == expected
            assert len(data["text"]) == rows * cols
            assert data["grid"] == [expected[i * cols : (i + 1) * cols] for i in range(rows)]

        # Live preview succeeds with mocked Open-Meteo
        live_res = client.post(
            "/api/v1/catalog/weather/preview",
            json={"config": {"location": "64151", "units": "F"}, "rows": 1, "cols": 3, "live": True},
        )
        assert live_res.status_code == 200
        assert live_res.json()["used_live_data"] is True
        assert live_res.json()["text"] == "68F"

        # Upstream error falls back gracefully to sample_preview
        weather_route.mock(return_value=httpx.Response(502))
        fallback_res = client.post(
            "/api/v1/catalog/weather/preview",
            json={"config": {"location": "64151", "units": "F"}, "rows": 1, "cols": 3, "live": True},
        )
        assert fallback_res.status_code == 200
        assert fallback_res.json()["used_live_data"] is False
        assert fallback_res.json()["text"] == "72F"


def test_secret_field_masking_and_preservation(tmp_path: Path) -> None:
    app = _build_catalog_app(tmp_path)
    with TestClient(app) as client:
        # Unregistered recipe type -> 400
        bad = client.put("/api/v1/recipes/r0", json={"type": "bogus", "name": "Bad"})
        assert bad.status_code == 400

        # Save spotify recipe with real secret -> response masks secret
        put1 = client.put(
            "/api/v1/recipes/sp1",
            json={
                "type": "spotify",
                "name": "My Spotify",
                "config": {"access_token": "super-secret-oauth-token"},
            },
        )
        assert put1.status_code == 200
        assert put1.json()["config"]["access_token"] == "********"

        # GET /api/v1/recipes masks secret
        listed = client.get("/api/v1/recipes").json()
        assert listed[0]["config"]["access_token"] == "********"

        # PUT sending "********" back preserves the original secret in StateStore
        put2 = client.put(
            "/api/v1/recipes/sp1",
            json={
                "type": "spotify",
                "name": "My Spotify Renamed",
                "config": {"access_token": "********"},
            },
        )
        assert put2.status_code == 200
        assert put2.json()["config"]["access_token"] == "********"

        stored = client.app.state.store
        import asyncio

        persisted = asyncio.run(stored.get_recipe("sp1"))
        assert persisted is not None
        assert persisted.config["access_token"] == "super-secret-oauth-token"


@respx.mock
def test_dynamic_plugin_loader_and_broken_plugin_isolation(tmp_path: Path) -> None:
    plugins_dir = tmp_path / "data" / "plugins"
    plugins_dir.mkdir(parents=True, exist_ok=True)

    # Copy countdown example plugin and add an underscore helper file (ignored) + broken plugin
    shutil.copy(EXAMPLES_DIR / "countdown_plugin.py", plugins_dir / "countdown_plugin.py")
    (plugins_dir / "_helper.py").write_text("raise RuntimeError('should be ignored')", encoding="utf-8")
    (plugins_dir / "broken_plugin.py").write_text("def invalid syntax here(:", encoding="utf-8")

    display_route = respx.post("http://192.168.0.90/api/display").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )

    app = _build_catalog_app(tmp_path, enable_plugins=True)
    with TestClient(app) as client:
        catalog = client.get("/api/v1/catalog").json()
        types = {ch["type"] for ch in catalog["channels"]}
        assert "countdown" in types
        assert "weather" in types

        # Sample preview across 1x3 and 1x8
        p_1x3 = client.post(
            "/api/v1/catalog/countdown/preview",
            json={"config": {"label": "TRIP"}, "rows": 1, "cols": 3, "live": False},
        ).json()
        assert p_1x3["text"] == "14D"

        p_1x8 = client.post(
            "/api/v1/catalog/countdown/preview",
            json={"config": {"label": "TRIP"}, "rows": 1, "cols": 8, "live": False},
        ).json()
        assert p_1x8["text"] == "TRIP 14D"

        # Save countdown recipe with target_date 5 days from today and push it
        target_str = (date.today() + timedelta(days=5)).isoformat()
        save_resp = client.put(
            "/api/v1/recipes/trip1",
            json={
                "type": "countdown",
                "name": "Vacation",
                "config": {"label": "TRIP", "target_date": target_str},
            },
        )
        assert save_resp.status_code == 200

        push_resp = client.post("/api/v1/recipes/trip1/push")
        assert push_resp.status_code == 200
        assert push_resp.json()["formatted_text"] == "5D "
        assert display_route.called
