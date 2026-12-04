from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx

from splitflap_middleware.models import ChannelDescriptor


@dataclass(slots=True)
class ProviderContext:
    rows: int
    cols: int
    timezone: str
    http_client: httpx.AsyncClient
    now: datetime


class RecipeProvider(ABC):
    """Contract for self-describing, data-driven display channels."""

    @property
    def name(self) -> str:
        return self.descriptor().type.strip().lower()

    @abstractmethod
    def descriptor(self) -> ChannelDescriptor: ...

    @abstractmethod
    def sample_preview(self, config: dict[str, Any], rows: int, cols: int) -> str: ...

    @abstractmethod
    async def fetch_text(self, config: dict[str, Any], rows: int, cols: int) -> str: ...

    async def render(self, config: dict[str, Any], ctx: ProviderContext) -> str:
        return await self.fetch_text(config, ctx.rows, ctx.cols)


class ProviderRegistry:
    """Registry holding built-in and dynamically loaded RecipeProvider instances."""

    def __init__(self, providers: dict[str, RecipeProvider] | None = None) -> None:
        self._providers: dict[str, RecipeProvider] = dict(providers or {})

    def register(self, provider: RecipeProvider) -> RecipeProvider:
        key = provider.descriptor().type.strip().lower()
        if not key:
            raise ValueError("Provider descriptor type must not be empty")
        self._providers[key] = provider
        return provider

    def get(self, channel_type: str) -> RecipeProvider:
        key = channel_type.strip().lower()
        if key not in self._providers:
            raise KeyError(f"Unknown recipe provider: {channel_type}")
        return self._providers[key]

    def has(self, channel_type: str) -> bool:
        return channel_type.strip().lower() in self._providers

    def list_types(self) -> list[str]:
        return sorted(self._providers.keys())

    def list_descriptors(self) -> list[ChannelDescriptor]:
        return [self._providers[k].descriptor() for k in self._providers]

    def clone(self) -> "ProviderRegistry":
        return ProviderRegistry(self._providers)


default_registry = ProviderRegistry()
PROVIDER_REGISTRY = default_registry._providers


def register_provider(provider: RecipeProvider) -> RecipeProvider:
    return default_registry.register(provider)


def get_provider(name: str) -> RecipeProvider:
    return default_registry.get(name)


def list_providers() -> list[str]:
    return default_registry.list_types()
