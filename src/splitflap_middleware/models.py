from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import (
    AliasGenerator,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from pydantic.alias_generators import to_camel

from splitflap_middleware.formatter import DEFAULT_CHARACTER_SET


class ApiModel(BaseModel):
    """Base model accepting both snake_case and camelCase inputs, outputting snake_case."""

    model_config = ConfigDict(
        populate_by_name=True,
        alias_generator=AliasGenerator(validation_alias=to_camel),
        extra="ignore",
    )


class BoardDimensions(ApiModel):
    total_characters: int = Field(default=3, ge=1)
    rows: int = Field(default=1, ge=1)
    cols: int = Field(default=3, ge=1)


class BoardStatus(ApiModel):
    is_busy: bool = False
    free_heap: int | None = None


class RotorInfo(ApiModel):
    index: int = 0
    role: str = "slave"
    status: str = "ready"
    current_char: str = " "
    home_char: str = " "
    step_offset: int = 0
    mac: str | None = None


class BoardDevice(ApiModel):
    device_id: str = "default"
    version: str = "unknown"
    reachable: bool = True
    current_text: str = ""
    character_set: str = DEFAULT_CHARACTER_SET
    dimensions: BoardDimensions = Field(default_factory=BoardDimensions)
    status: BoardStatus = Field(default_factory=BoardStatus)
    rotors: list[RotorInfo] = Field(default_factory=list)


class LayoutConfig(ApiModel):
    rows: int = Field(ge=1, le=64)
    cols: int = Field(ge=1, le=128)


class DisplayPayload(ApiModel):
    text: str = ""
    rows: int | None = Field(default=None, ge=1)
    cols: int | None = Field(default=None, ge=1)
    layout: LayoutConfig | None = None
    transient: bool = False
    hold_seconds: int = Field(default=30, ge=0, le=86400)
    priority: int = Field(default=50, ge=0, le=1000)
    force: bool = True


class DisplayResult(ApiModel):
    dispatched: bool
    formatted_text: str
    rows: int
    cols: int
    transient: bool = False
    reason: str = "ok"


class CalibrateActionRequest(ApiModel):
    action: str
    rotor_index: int | None = None
    steps: int | None = None
    character: str | None = None


class RotorIdentifyRequest(ApiModel):
    mac: str | None = None
    index: int | None = None


class RotorPairRequest(ApiModel):
    mac: str
    index: int | None = None


FieldType = Literal["text", "number", "select", "toggle", "secret"]


class FieldOption(ApiModel):
    label: str
    value: str


class ConfigFieldSchema(ApiModel):
    key: str
    label: str
    type: FieldType
    required: bool = False
    default: str | int | float | bool | None = None
    placeholder: str | None = None
    helper_text: str | None = None
    options: list[FieldOption] | None = None
    min_value: float | None = None
    max_value: float | None = None


class ChannelDescriptor(ApiModel):
    type: str
    name: str
    description: str
    icon: str
    category: str = "general"
    default_refresh_minutes: int = Field(default=15, ge=1, le=1440)
    default_transient: bool = False
    default_hold_seconds: int = Field(default=0, ge=0, le=86400)
    requires_auth: bool = False
    auth_url: str | None = None
    fields: list[ConfigFieldSchema] = Field(default_factory=list)


class CatalogResponse(ApiModel):
    schema_version: int = 1
    channels: list[ChannelDescriptor] = Field(default_factory=list)


class PreviewRequest(ApiModel):
    config: dict[str, Any] = Field(default_factory=dict)
    rows: int = Field(default=1, ge=1)
    cols: int = Field(default=3, ge=1)
    character_set: str | None = None
    live: bool = False

    @model_validator(mode="after")
    def _validate_board_size(self) -> "PreviewRequest":
        if self.rows * self.cols > 256:
            raise ValueError("rows * cols must be <= 256")
        return self


class PreviewResponse(ApiModel):
    type: str
    text: str
    grid: list[str]
    rows: int
    cols: int
    used_live_data: bool


class AppRecipe(ApiModel):
    id: str = ""
    name: str = ""
    type: str
    enabled: bool = True
    priority: int = Field(default=20, ge=0, le=1000)
    refresh_interval_minutes: int = Field(default=15, ge=1, le=1440)
    transient: bool = False
    hold_seconds: int = Field(default=0, ge=0, le=86400)
    config: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize_provider_alias(cls, data: Any) -> Any:
        if isinstance(data, dict) and "type" not in data and "provider" in data:
            copied = dict(data)
            copied["type"] = copied["provider"]
            return copied
        return data

    @field_validator("type")
    @classmethod
    def _normalize_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Recipe type must not be empty")
        return normalized

    @property
    def provider(self) -> str:
        return self.type


class ScheduledMessage(ApiModel):
    id: str = ""
    name: str = ""
    text: str
    cron: str
    enabled: bool = True
    priority: int = Field(default=80, ge=0, le=1000)
    transient: bool = False
    hold_seconds: int = Field(default=60, ge=0, le=86400)

    @model_validator(mode="before")
    @classmethod
    def _normalize_cron_aliases(cls, data: Any) -> Any:
        if isinstance(data, dict) and "cron" not in data:
            for alt_key in ("cron_expression", "cronExpression"):
                if alt_key in data:
                    copied = dict(data)
                    copied["cron"] = copied[alt_key]
                    return copied
        return data


class RuntimeState(ApiModel):
    last_displayed_text: str = ""
    base_text: str = ""
    revert_at: datetime | None = None
    active_priority: int = 0
    recipe_last_run: dict[str, str] = Field(default_factory=dict)
    schedule_last_fired: dict[str, str] = Field(default_factory=dict)


class HealthResponse(ApiModel):
    status: Literal["ok"] = "ok"
    mode: Literal["local", "cloud"]
    board_reachable: bool
    version: str


class TickSummary(ApiModel):
    evaluated_schedules: int = 0
    evaluated_recipes: int = 0
    dispatched_text: str | None = None
    reverted: bool = False
    skipped_reason: str | None = None
    errors: list[str] = Field(default_factory=list)


class UpdateStatusResponse(ApiModel):
    current_version: str
    current_commit: str | None = None
    latest_version: str | None = None
    latest_commit: str | None = None
    commits_behind: int = 0
    latest_summary: str | None = None
    release_url: str | None = None
    update_available: bool = False
    can_self_update: bool = False
    install_method: str = "git"
    working_tree_dirty: bool = False
    checked_at: str
    error: str | None = None


class UpdateApplyResponse(ApiModel):
    status: str
    previous_commit: str | None = None
    new_commit: str | None = None
    pip_updated: bool = False
    message: str
