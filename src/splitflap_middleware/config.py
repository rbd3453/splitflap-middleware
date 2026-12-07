from __future__ import annotations

import contextvars
import json
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from splitflap_middleware import __version__

DEFAULT_HA_OPTIONS_PATH = Path("/data/options.json")
DEFAULT_CONTAINER_DATA_DIR = Path("/data")

_ha_options_path_ctx: contextvars.ContextVar[Path] = contextvars.ContextVar(
    "ha_options_path", default=DEFAULT_HA_OPTIONS_PATH
)
_container_data_dir_ctx: contextvars.ContextVar[Path] = contextvars.ContextVar(
    "container_data_dir", default=DEFAULT_CONTAINER_DATA_DIR
)

HA_OPTION_KEY_MAP = {
    "board_host": "board_host",
    "board_id": "board_id",
    "api_token": "api_token",
    "timezone": "timezone",
    "poll_interval_seconds": "poll_interval_seconds",
    "deploy_mode": "deploy_mode",
    "data_dir": "data_dir",
    "port": "port",
    "cloud_tick_secret": "cloud_tick_secret",
    "mqtt_broker": "mqtt_broker",
    "mqtt_port": "mqtt_port",
    "mqtt_user": "mqtt_user",
    "mqtt_pass": "mqtt_pass",
    "mqtt_tls": "mqtt_tls",
    "mqtt_topic_prefix": "mqtt_topic_prefix",
    "gcp_project": "gcp_project",
    "cors_origins": "cors_origins",
    "enable_plugins": "enable_plugins",
    "enable_web_ui": "enable_web_ui",
    "trust_ha_ingress": "trust_ha_ingress",
    "allow_self_update": "allow_self_update",
    "github_repo": "github_repo",
}


class HaOptionsSettingsSource(PydanticBaseSettingsSource):
    """Load settings from Home Assistant Supervisor's /data/options.json if present."""

    def __init__(self, settings_cls: type[BaseSettings], options_path: Path | None = None) -> None:
        super().__init__(settings_cls)
        self.options_path = options_path or _ha_options_path_ctx.get()
        self._data: dict[str, Any] = self._read_options()

    def _read_options(self) -> dict[str, Any]:
        if not self.options_path.is_file():
            return {}
        try:
            raw = json.loads(self.options_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}

        mapped: dict[str, Any] = {}
        for ha_key, field_name in HA_OPTION_KEY_MAP.items():
            if ha_key in raw and raw[ha_key] is not None:
                mapped[field_name] = raw[ha_key]
        return mapped

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        value = self._data.get(field_name)
        return value, field_name, False

    def __call__(self) -> dict[str, Any]:
        return dict(self._data)


def _is_writable_dir(path: Path) -> bool:
    return path.exists() and path.is_dir() and os.access(path, os.W_OK)


def normalize_board_host(value: str) -> str:
    """Normalize a board host URL by trimming slashes and prepending http:// if missing."""
    cleaned = value.strip().rstrip("/")
    if not cleaned:
        return ""
    if not cleaned.lower().startswith(("http://", "https://")):
        return f"http://{cleaned}"
    return cleaned


class Settings(BaseSettings):
    """Application settings resolved in order: Env > /data/options.json > .env > defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    deploy_mode: Literal["local", "cloud"] = "local"
    board_host: str = "http://192.168.0.90"
    board_id: str = "default"
    api_token: str = ""
    cloud_tick_secret: str = ""
    data_dir: str = ""
    timezone: str = "America/Chicago"
    poll_interval_seconds: int = Field(default=60, ge=5, le=86400)
    port: int = Field(default=8080, ge=1, le=65535)

    mqtt_broker: str = ""
    mqtt_port: int = Field(default=8883, ge=1, le=65535)
    mqtt_user: str = ""
    mqtt_pass: str = ""
    mqtt_tls: bool = True
    mqtt_topic_prefix: str = "splitflap"

    gcp_project: str = ""
    cors_origins: str = "*"
    enable_plugins: bool | None = None
    enable_web_ui: bool | None = None
    trust_ha_ingress: bool = True
    allow_self_update: bool | None = None
    github_repo: str = "rbd3453/splitflap-middleware"
    version: str = __version__

    @field_validator("board_host")
    @classmethod
    def _normalize_board_host(cls, value: str) -> str:
        return normalize_board_host(value) or "http://192.168.0.90"

    @model_validator(mode="after")
    def _resolve_data_dir(self) -> "Settings":
        if not self.data_dir:
            container_dir = _container_data_dir_ctx.get()
            if _is_writable_dir(container_dir):
                self.data_dir = str(container_dir)
            else:
                self.data_dir = "./data"
        if self.enable_plugins is None:
            self.enable_plugins = self.deploy_mode == "local"
        if self.enable_web_ui is None:
            self.enable_web_ui = self.deploy_mode == "local"
        if self.allow_self_update is None:
            self.allow_self_update = self.deploy_mode == "local"
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [item.strip() for item in self.cors_origins.split(",") if item.strip()]
        return origins or ["*"]

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            HaOptionsSettingsSource(settings_cls),
            dotenv_settings,
            file_secret_settings,
        )


def load_settings(
    *,
    options_path: Path | None = None,
    env_file: Path | str | None = ".env",
    container_data_dir: Path | None = None,
    **overrides: Any,
) -> Settings:
    """Load settings with optional test overrides for paths and .env location."""
    opt_token = _ha_options_path_ctx.set(
        options_path if options_path is not None else DEFAULT_HA_OPTIONS_PATH
    )
    dir_token = _container_data_dir_ctx.set(
        container_data_dir if container_data_dir is not None else DEFAULT_CONTAINER_DATA_DIR
    )
    try:
        return Settings(_env_file=env_file, **overrides)
    finally:
        _ha_options_path_ctx.reset(opt_token)
        _container_data_dir_ctx.reset(dir_token)
