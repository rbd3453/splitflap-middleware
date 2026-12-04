from __future__ import annotations

import asyncio
from typing import Any

from splitflap_middleware.models import (
    AppRecipe,
    BoardDevice,
    LayoutConfig,
    RuntimeState,
    ScheduledMessage,
)
from splitflap_middleware.storage.base import StateStore


class FirestoreStateStore(StateStore):
    """Google Cloud Firestore Native StateStore (lazy-imported only in cloud mode)."""

    def __init__(self, board_id: str, project: str = "") -> None:
        self.board_id = board_id
        self.project = project
        self._client: Any = None

    async def initialize(self) -> None:
        if self._client is not None:
            return
        from google.cloud import firestore  # lazy import for cloud mode only

        kwargs = {"project": self.project} if self.project else {}
        self._client = firestore.Client(**kwargs)

    async def close(self) -> None:
        if self._client is not None and hasattr(self._client, "close"):
            await asyncio.to_thread(self._client.close)
        self._client = None

    def _board_doc(self) -> Any:
        if self._client is None:
            raise RuntimeError("FirestoreStateStore is not initialized")
        return self._client.collection("boards").document(self.board_id)

    async def _get_board_field(self, key: str) -> Any:
        def _read() -> Any:
            snap = self._board_doc().get()
            if not snap.exists:
                return None
            return (snap.to_dict() or {}).get(key)

        return await asyncio.to_thread(_read)

    async def _set_board_field(self, key: str, value: dict[str, Any]) -> None:
        await asyncio.to_thread(lambda: self._board_doc().set({key: value}, merge=True))

    async def get_layout(self) -> LayoutConfig | None:
        data = await self._get_board_field("layout")
        return LayoutConfig.model_validate(data) if data else None

    async def save_layout(self, layout: LayoutConfig) -> None:
        await self._set_board_field("layout", layout.model_dump(mode="json"))

    async def get_board_cache(self) -> BoardDevice | None:
        data = await self._get_board_field("board_cache")
        return BoardDevice.model_validate(data) if data else None

    async def save_board_cache(self, board: BoardDevice) -> None:
        await self._set_board_field("board_cache", board.model_dump(mode="json"))

    async def list_recipes(self) -> list[AppRecipe]:
        def _read() -> list[AppRecipe]:
            docs = self._board_doc().collection("recipes").stream()
            return [AppRecipe.model_validate(doc.to_dict()) for doc in docs if doc.exists]

        return await asyncio.to_thread(_read)

    async def get_recipe(self, recipe_id: str) -> AppRecipe | None:
        def _read() -> AppRecipe | None:
            snap = self._board_doc().collection("recipes").document(recipe_id).get()
            return AppRecipe.model_validate(snap.to_dict()) if snap.exists else None

        return await asyncio.to_thread(_read)

    async def upsert_recipe(self, recipe: AppRecipe) -> AppRecipe:
        await asyncio.to_thread(
            lambda: self._board_doc()
            .collection("recipes")
            .document(recipe.id)
            .set(recipe.model_dump(mode="json"))
        )
        return recipe

    async def delete_recipe(self, recipe_id: str) -> bool:
        def _delete() -> bool:
            ref = self._board_doc().collection("recipes").document(recipe_id)
            existed = ref.get().exists
            if existed:
                ref.delete()
            return bool(existed)

        return await asyncio.to_thread(_delete)

    async def list_schedules(self) -> list[ScheduledMessage]:
        def _read() -> list[ScheduledMessage]:
            docs = self._board_doc().collection("schedules").stream()
            return [ScheduledMessage.model_validate(doc.to_dict()) for doc in docs if doc.exists]

        return await asyncio.to_thread(_read)

    async def get_schedule(self, schedule_id: str) -> ScheduledMessage | None:
        def _read() -> ScheduledMessage | None:
            snap = self._board_doc().collection("schedules").document(schedule_id).get()
            return ScheduledMessage.model_validate(snap.to_dict()) if snap.exists else None

        return await asyncio.to_thread(_read)

    async def upsert_schedule(self, schedule: ScheduledMessage) -> ScheduledMessage:
        await asyncio.to_thread(
            lambda: self._board_doc()
            .collection("schedules")
            .document(schedule.id)
            .set(schedule.model_dump(mode="json"))
        )
        return schedule

    async def delete_schedule(self, schedule_id: str) -> bool:
        def _delete() -> bool:
            ref = self._board_doc().collection("schedules").document(schedule_id)
            existed = ref.get().exists
            if existed:
                ref.delete()
            return bool(existed)

        return await asyncio.to_thread(_delete)

    async def get_runtime_state(self) -> RuntimeState:
        data = await self._get_board_field("runtime_state")
        return RuntimeState.model_validate(data) if data else RuntimeState()

    async def save_runtime_state(self, state: RuntimeState) -> None:
        await self._set_board_field("runtime_state", state.model_dump(mode="json"))
