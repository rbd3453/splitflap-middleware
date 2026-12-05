from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
import yaml
from fastapi.testclient import TestClient

from splitflap_middleware import __version__
from splitflap_middleware.config import load_settings
from splitflap_middleware.main import WEB_DIR, create_app
from splitflap_middleware.storage.sqlite_store import SqliteStateStore
from splitflap_middleware.transport.http_lan import HttpLanTransport


def _make_app(
    tmp_path: Path,
    *,
    deploy_mode: str = "local",
    api_token: str = "",
    trust_ha_ingress: bool = True,
    enable_web_ui: bool | None = None,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    settings = load_settings(
        options_path=tmp_path / "missing.json",
        env_file=tmp_path / "missing.env",
        container_data_dir=tmp_path,
        deploy_mode=deploy_mode,
        board_host="http://192.168.0.90",
        api_token=api_token,
        trust_ha_ingress=trust_ha_ingress,
        enable_web_ui=enable_web_ui,
        data_dir=str(data_dir),
    )
    store = SqliteStateStore(data_dir=str(data_dir))
    lan_client = httpx.AsyncClient(base_url="http://192.168.0.90")
    transport = HttpLanTransport("http://192.168.0.90", client=lan_client)
    return create_app(settings, store=store, transport=transport, start_scheduler=False)


def test_web_ui_served_in_local_mode(tmp_path: Path) -> None:
    app = _make_app(tmp_path, deploy_mode="local")
    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        assert "text/html" in index_resp.headers["content-type"]
        assert "no-cache" in index_resp.headers.get("cache-control", "")
        assert "Split-Flap Hub" in index_resp.text

        css_resp = client.get("/ui/styles.css")
        assert css_resp.status_code == 200
        assert ".flap-tile" in css_resp.text

        js_resp = client.get("/ui/app.js")
        assert js_resp.status_code == 200
        assert "apiFetch" in js_resp.text


def test_web_ui_disabled_in_cloud_mode_by_default_and_overridable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ENABLE_WEB_UI", raising=False)
    app_default = _make_app(tmp_path / "default", deploy_mode="cloud")
    with TestClient(app_default) as client:
        assert client.get("/").status_code == 404

    monkeypatch.setenv("ENABLE_WEB_UI", "true")
    settings = load_settings(
        options_path=tmp_path / "missing.json",
        env_file=tmp_path / "missing.env",
        container_data_dir=tmp_path,
        deploy_mode="cloud",
        data_dir=str(tmp_path / "override_data"),
    )
    assert settings.enable_web_ui is True

    app_override = _make_app(
        tmp_path / "override",
        deploy_mode="cloud",
        enable_web_ui=settings.enable_web_ui,
    )
    with TestClient(app_override) as client:
        assert client.get("/").status_code == 200


def test_ingress_relative_url_hygiene() -> None:
    index_html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    app_js = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    for forbidden in ('"/api/', "'/api/", '"/ui/', "'/ui/", 'href="/', 'src="/'):
        assert forbidden not in index_html, f"Found non-relative URL {forbidden!r} in index.html"
        assert forbidden not in app_js, f"Found non-relative URL {forbidden!r} in app.js"


@respx.mock
def test_ha_ingress_auth_bypass_and_spoof_protection(tmp_path: Path) -> None:
    respx.get("http://192.168.0.90/api/info").mock(
        return_value=httpx.Response(
            200,
            json={
                "device_id": "esp32-master",
                "version": "1.3.0",
                "current_text": "HI ",
                "dimensions": {"total_characters": 3, "rows": 1, "cols": 3},
                "status": {"is_busy": False},
                "rotors": [],
            },
        )
    )

    app = _make_app(tmp_path / "local", deploy_mode="local", api_token="secret")

    # Normal LAN request: UI assets open, protected API returns 401 without Bearer token
    with TestClient(app) as lan_client:
        assert lan_client.get("/").status_code == 200
        assert lan_client.get("/ui/app.js").status_code == 200
        assert lan_client.get("/api/v1/board").status_code == 401

    # Trusted HA Supervisor proxy IP + X-Ingress-Path header -> 200 without Bearer token
    with TestClient(app, client=("172.30.32.2", 50000)) as ha_client:
        ok = ha_client.get(
            "/api/v1/board",
            headers={"X-Ingress-Path": "/api/hassio_ingress/abc123"},
        )
        assert ok.status_code == 200
        # Missing X-Ingress-Path from 172.30.32.2 still requires Bearer token
        assert ha_client.get("/api/v1/board").status_code == 401

    # Spoofed X-Ingress-Path from non-Supervisor IP -> 401
    with TestClient(app, client=("192.168.1.99", 50000)) as spoof_client:
        spoofed = spoof_client.get(
            "/api/v1/board",
            headers={"X-Ingress-Path": "/api/hassio_ingress/abc123"},
        )
        assert spoofed.status_code == 401

    # trust_ha_ingress=False rejects even from 172.30.32.2
    app_no_trust = _make_app(
        tmp_path / "no_trust",
        deploy_mode="local",
        api_token="secret",
        trust_ha_ingress=False,
    )
    with TestClient(app_no_trust, client=("172.30.32.2", 50000)) as ha_client:
        rejected = ha_client.get(
            "/api/v1/board",
            headers={"X-Ingress-Path": "/api/hassio_ingress/abc123"},
        )
        assert rejected.status_code == 401

    # Cloud mode never trusts X-Ingress-Path
    app_cloud = _make_app(tmp_path / "cloud", deploy_mode="cloud", api_token="secret")
    with TestClient(app_cloud, client=("172.30.32.2", 50000)) as cloud_client:
        cloud_rejected = cloud_client.get(
            "/api/v1/board",
            headers={"X-Ingress-Path": "/api/hassio_ingress/abc123"},
        )
        assert cloud_rejected.status_code == 401


def test_ha_config_yaml_valid_and_has_ingress() -> None:
    config_path = Path(__file__).resolve().parent.parent / "ha_app" / "config.yaml"
    data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    assert data["version"] == __version__
    assert data["ingress"] is True
    assert data["ingress_port"] == 8080
    assert data["panel_icon"] == "mdi:bulletin-board"
    assert data["panel_title"] == "Split-Flap"
    assert data["webui"] == "http://[HOST]:[PORT:8080]/"
    assert data["ports"] == {"8080/tcp": 8080}
