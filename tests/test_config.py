from __future__ import annotations

import json
from pathlib import Path

import pytest

from splitflap_middleware.config import load_settings
from splitflap_middleware.transport.http_lan import HttpLanTransport


def test_defaults_and_fallback_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DEPLOY_MODE",
        "BOARD_HOST",
        "BOARD_ID",
        "API_TOKEN",
        "CLOUD_TICK_SECRET",
        "DATA_DIR",
        "TIMEZONE",
        "POLL_INTERVAL_SECONDS",
        "PORT",
    ):
        monkeypatch.delenv(key, raising=False)

    missing_options = tmp_path / "missing_options.json"
    missing_data = tmp_path / "no_such_data_dir"
    settings = load_settings(
        options_path=missing_options,
        env_file=tmp_path / "missing.env",
        container_data_dir=missing_data,
    )

    assert settings.deploy_mode == "local"
    assert settings.board_host == "http://192.168.0.90"
    assert settings.board_id == "default"
    assert settings.api_token == ""
    assert settings.timezone == "America/Chicago"
    assert settings.poll_interval_seconds == 60
    assert settings.port == 8080
    assert settings.data_dir == "./data"


def test_auto_detects_writable_container_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DATA_DIR", raising=False)
    container_data = tmp_path / "data"
    container_data.mkdir()

    settings = load_settings(
        options_path=tmp_path / "missing.json",
        env_file=tmp_path / "missing.env",
        container_data_dir=container_data,
    )
    assert settings.data_dir == str(container_data)


def test_precedence_env_over_ha_options_over_dotenv_over_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        "\n".join(
            [
                "BOARD_HOST=http://10.0.0.10",
                "API_TOKEN=dotenv-token",
                "TIMEZONE=America/New_York",
                "POLL_INTERVAL_SECONDS=120",
            ]
        ),
        encoding="utf-8",
    )

    options_file = tmp_path / "options.json"
    options_file.write_text(
        json.dumps(
            {
                "board_host": "http://192.168.1.55/",
                "api_token": "ha-token",
                "timezone": "Europe/London",
                "poll_interval_seconds": 45,
            }
        ),
        encoding="utf-8",
    )

    # Without env overrides: /data/options.json overrides .env and defaults
    for key in ("BOARD_HOST", "API_TOKEN", "TIMEZONE", "POLL_INTERVAL_SECONDS"):
        monkeypatch.delenv(key, raising=False)

    from_options = load_settings(
        options_path=options_file,
        env_file=dotenv_file,
        container_data_dir=tmp_path / "nonexistent",
    )
    assert from_options.board_host == "http://192.168.1.55"
    assert from_options.api_token == "ha-token"
    assert from_options.timezone == "Europe/London"
    assert from_options.poll_interval_seconds == 45

    # Env vars override /data/options.json
    monkeypatch.setenv("BOARD_HOST", "http://192.168.0.200/")
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "30")

    from_env = load_settings(
        options_path=options_file,
        env_file=dotenv_file,
        container_data_dir=tmp_path / "nonexistent",
    )
    assert from_env.board_host == "http://192.168.0.200"
    assert from_env.poll_interval_seconds == 30
    assert from_env.api_token == "ha-token"
    assert from_env.timezone == "Europe/London"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("192.168.0.90", "http://192.168.0.90"),
        ("splitflap.local/", "http://splitflap.local"),
        ("https://board.example.com/", "https://board.example.com"),
        ("HTTP://192.168.0.90/", "HTTP://192.168.0.90"),
        ("  10.0.0.42/  ", "http://10.0.0.42"),
    ],
)
def test_board_host_normalization_in_config_and_transport(
    tmp_path: Path, raw: str, expected: str
) -> None:
    settings = load_settings(
        options_path=tmp_path / "missing.json",
        env_file=tmp_path / "missing.env",
        container_data_dir=tmp_path,
        board_host=raw,
    )
    assert settings.board_host == expected

    transport = HttpLanTransport(raw)
    assert transport.board_host == expected
    assert str(transport._client.base_url).rstrip("/") == expected.lower() or (
        raw.startswith("HTTP://") and str(transport._client.base_url).rstrip("/") == "http://192.168.0.90"
    )
