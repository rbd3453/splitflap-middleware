from __future__ import annotations

from abc import ABC, abstractmethod

from splitflap_middleware.models import (
    AppRecipe,
    BoardDevice,
    LayoutConfig,
    RuntimeState,
    ScheduledMessage,
)


class StateStore(ABC):
    """Persistence contract shared between SQLite (local) and Firestore (cloud)."""

    @abstractmethod
    async def initialize(self) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def get_layout(self) -> LayoutConfig | None: ...

    @abstractmethod
    async def save_layout(self, layout: LayoutConfig) -> None: ...

    @abstractmethod
    async def get_board_cache(self) -> BoardDevice | None: ...

    @abstractmethod
    async def save_board_cache(self, board: BoardDevice) -> None: ...

    @abstractmethod
    async def list_recipes(self) -> list[AppRecipe]: ...

    @abstractmethod
    async def get_recipe(self, recipe_id: str) -> AppRecipe | None: ...

    @abstractmethod
    async def upsert_recipe(self, recipe: AppRecipe) -> AppRecipe: ...

    @abstractmethod
    async def delete_recipe(self, recipe_id: str) -> bool: ...

    @abstractmethod
    async def list_schedules(self) -> list[ScheduledMessage]: ...

    @abstractmethod
    async def get_schedule(self, schedule_id: str) -> ScheduledMessage | None: ...

    @abstractmethod
    async def upsert_schedule(self, schedule: ScheduledMessage) -> ScheduledMessage: ...

    @abstractmethod
    async def delete_schedule(self, schedule_id: str) -> bool: ...

    @abstractmethod
    async def get_runtime_state(self) -> RuntimeState: ...

    @abstractmethod
    async def save_runtime_state(self, state: RuntimeState) -> None: ...
