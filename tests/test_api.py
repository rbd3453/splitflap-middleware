from __future__ import annotations

from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient

from splitflap_middleware.config import load_settings
from splitflap_middleware.main import create_app
from splitflap_middleware.transport.http_lan import HttpLanTransport


def _build_test_app(
    tmp_path: Path,
    *,
    api_token: str = "",
    cloud_tick_secret: str = "",
    deploy_mode: str = "local",
):
    settings = load_settings(
        options_path=tmp_path / "missing.json",
        env_file=tmp_path / "missing.env",
        container_data_dir=tmp_path,
        deploy_mode=deploy_mode,
        board_host="http://192.168.0.90",
        api_token=api_token,
        cloud_tick_secret=cloud_tick_secret,
        data_dir=str(tmp_path / "data"),
    )
    lan_client = httpx.AsyncClient(base_url="http://192.168.0.90")
    transport = HttpLanTransport("http://192.168.0.90", client=lan_client)
    return create_app(settings, transport=transport, start_scheduler=False)


@respx.mock
def test_api_full_contract_and_firmware_fallbacks(tmp_path: Path) -> None:
    # /api/info returns 404 -> falls back to /api/fleet (v1.2.29 flat JSON)
    respx.get("http://192.168.0.90/api/info").mock(return_value=httpx.Response(404))
    respx.get("http://192.168.0.90/api/fleet").mock(
        return_value=httpx.Response(
            200,
            json={
                "device_id": "esp32-master",
                "version": "1.2.29",
                "total_rotors": 3,
                "current_text": "HI ",
                "is_busy": False,
                "free_heap": 182000,
                "rotors": [
                    {
                        "index": 0,
                        "role": "master",
                        "status": "ready",
                        "current_char": "H",
                        "home_char": " ",
                        "step_offset": 0,
                    }
                ],
            },
        )
    )
    display_route = respx.post("http://192.168.0.90/api/display").mock(
        return_value=httpx.Response(200, json={"status": "ok"})
    )
    respx.post("http://192.168.0.90/api/calibrate/action").mock(
        return_value=httpx.Response(200, json={"status": "calibrated"})
    )
    # /api/rotors/* returns 404 -> falls back to /api/slaves/*
    respx.get("http://192.168.0.90/api/rotors/discovered").mock(return_value=httpx.Response(404))
    respx.get("http://192.168.0.90/api/slaves/discovered").mock(
        return_value=httpx.Response(200, json=[{"mac": "AA:BB:CC:DD:EE:01"}])
    )
    respx.post("http://192.168.0.90/api/rotors/identify").mock(return_value=httpx.Response(404))
    respx.post("http://192.168.0.90/api/slaves/identify").mock(
        return_value=httpx.Response(200, json={"identifying": True})
    )
    respx.post("http://192.168.0.90/api/rotors/pair").mock(return_value=httpx.Response(404))
    respx.post("http://192.168.0.90/api/slaves/pair").mock(
        return_value=httpx.Response(200, json={"paired": True})
    )

    app = _build_test_app(tmp_path, cloud_tick_secret="tick-secret-123")
    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert health.json()["board_reachable"] is True
        assert health.json()["mode"] == "local"

        board = client.get("/api/v1/board")
        assert board.status_code == 200
        board_data = board.json()
        assert board_data["version"] == "1.2.29"
        assert board_data["dimensions"] == {"total_characters": 3, "rows": 1, "cols": 3}

        # Invalid layout (2x2 != 3) returns 400
        bad_layout = client.post("/api/v1/layout", json={"rows": 2, "cols": 2})
        assert bad_layout.status_code == 400

        # Valid layout (3x1 == 3) persists and overlays GET /api/v1/board
        good_layout = client.post("/api/v1/layout", json={"rows": 3, "cols": 1})
        assert good_layout.status_code == 200
        assert client.get("/api/v1/board").json()["dimensions"] == {
            "total_characters": 3,
            "rows": 3,
            "cols": 1,
        }

        # Reset layout back to 1x3 and test camelCase display input
        assert client.post("/api/v1/layout", json={"rows": 1, "cols": 3}).status_code == 200
        disp = client.post(
            "/api/v1/display",
            json={"text": "Yo!", "transient": True, "holdSeconds": 45, "priority": 70},
        )
        assert disp.status_code == 200
        assert disp.json()["formatted_text"] == "YO!"
        assert display_route.called

        # Calibration & Rotor/Slave fallback endpoints
        assert (
            client.post("/api/v1/calibrate/action", json={"action": "home", "rotorIndex": 0}).json()
            == {"status": "calibrated"}
        )
        assert client.get("/api/v1/rotors/discovered").json() == [{"mac": "AA:BB:CC:DD:EE:01"}]
        assert (
            client.post("/api/v1/rotors/identify", json={"mac": "AA:BB:CC:DD:EE:01"}).json()
            == {"identifying": True}
        )
        assert (
            client.post("/api/v1/rotors/pair", json={"mac": "AA:BB:CC:DD:EE:01", "index": 1}).json()
            == {"paired": True}
        )

        # Recipes CRUD + Push
        put_recipe = client.put(
            "/api/v1/recipes/q1",
            json={
                "name": "Daily Quote",
                "provider": "quotes",
                "enabled": True,
                "priority": 25,
                "refreshIntervalMinutes": 15,
                "config": {"index": 0},
            },
        )
        assert put_recipe.status_code == 200
        assert len(client.get("/api/v1/recipes").json()) == 1

        pushed = client.post("/api/v1/recipes/q1/push")
        assert pushed.status_code == 200
        assert pushed.json()["formatted_text"] == "NOW"

        assert client.delete("/api/v1/recipes/q1").status_code == 200
        assert client.get("/api/v1/recipes").json() == []

        # Schedules CRUD (including camelCase cronExpression)
        bad_sched = client.put(
            "/api/v1/schedules/s1",
            json={"name": "Bad", "text": "HI", "cron": "not a cron"},
        )
        assert bad_sched.status_code == 400

        put_sched = client.put(
            "/api/v1/schedules/s1",
            json={
                "name": "Morning",
                "text": "GM!",
                "cronExpression": "0 8 * * *",
                "holdSeconds": 60,
            },
        )
        assert put_sched.status_code == 200
        assert len(client.get("/api/v1/schedules").json()) == 1
        assert client.delete("/api/v1/schedules/s1").status_code == 200

        # /internal/tick requires secret
        assert client.post("/internal/tick").status_code == 401
        tick_ok = client.post("/internal/tick", headers={"X-Tick-Secret": "tick-secret-123"})
        assert tick_ok.status_code == 200


@respx.mock
def test_api_bearer_auth_enforcement_and_nested_v130_board(tmp_path: Path) -> None:
    respx.get("http://192.168.0.90/api/info").mock(
        return_value=httpx.Response(
            200,
            json={
                "device_id": "esp32-v130",
                "version": "1.3.0",
                "current_text": "72F",
                "dimensions": {"total_characters": 3, "rows": 1, "cols": 3},
                "status": {"is_busy": True, "free_heap": 195000},
                "rotors": [],
            },
        )
    )

    app = _build_test_app(tmp_path, api_token="secret-bearer", cloud_tick_secret="tick-secret")
    with TestClient(app) as client:
        # Health stays open
        assert client.get("/api/v1/health").status_code == 200

        # Protected endpoints reject missing/wrong token
        assert client.get("/api/v1/board").status_code == 401
        assert (
            client.get("/api/v1/board", headers={"Authorization": "Bearer wrong"}).status_code
            == 401
        )

        # Valid Bearer token succeeds and parses v1.3.0 nested JSON
        ok = client.get("/api/v1/board", headers={"Authorization": "Bearer secret-bearer"})
        assert ok.status_code == 200
        assert ok.json()["version"] == "1.3.0"
        assert ok.json()["status"]["is_busy"] is True
        assert ok.json()["dimensions"]["total_characters"] == 3


@respx.mock
def test_push_recipe_returns_400_on_unresolvable_location_and_502_on_upstream_error(
    tmp_path: Path,
) -> None:
    geo_route = respx.get("https://geocoding-api.open-meteo.com/v1/search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )

    app = _build_test_app(tmp_path)
    with TestClient(app) as client:
        save_resp = client.put(
            "/api/v1/recipes/w_bad",
            json={
                "type": "weather",
                "name": "Bad Location",
                "config": {"location": "NO_SUCH_PLACE_XYZ"},
            },
        )
        assert save_resp.status_code == 200

        push_400 = client.post("/api/v1/recipes/w_bad/push")
        assert push_400.status_code == 400
        assert "Location not found" in push_400.json()["detail"]

        geo_route.mock(return_value=httpx.Response(503))
        push_502 = client.post("/api/v1/recipes/w_bad/push")
        assert push_502.status_code == 502
        assert "Upstream provider error" in push_502.json()["detail"]
