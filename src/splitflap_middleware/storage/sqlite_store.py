from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from splitflap_middleware.models import (
    AppRecipe,
    BoardDevice,
    LayoutConfig,
    RuntimeState,
    ScheduledMessage,
)
from splitflap_middleware.storage.base import StateStore


class SqliteStateStore(StateStore):
    """Stdlib sqlite3 StateStore writing to {DATA_DIR}/splitflap.db."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.db_path = self.data_dir / "splitflap.db"
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("SqliteStateStore is not initialized")
        return self._conn

    async def initialize(self) -> None:
        with self._lock:
            if self._conn is not None:
                return
            self.data_dir.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS recipes (
                    id TEXT PRIMARY KEY,
                    data TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS schedules (
                    id TEXT PRIMARY KEY,
                    data TEXT NOT NULL
                );
                """
            )
            conn.commit()
            self._conn = conn

    async def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def _get_kv(self, key: str) -> str | None:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute("SELECT value FROM kv_state WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row is not None else None

    def _set_kv(self, key: str, value: str) -> None:
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                "INSERT INTO kv_state (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            conn.commit()

    async def get_layout(self) -> LayoutConfig | None:
        raw = self._get_kv("layout")
        return LayoutConfig.model_validate_json(raw) if raw else None

    async def save_layout(self, layout: LayoutConfig) -> None:
        self._set_kv("layout", layout.model_dump_json())

    async def get_board_cache(self) -> BoardDevice | None:
        raw = self._get_kv("board_cache")
        return BoardDevice.model_validate_json(raw) if raw else None

    async def save_board_cache(self, board: BoardDevice) -> None:
        self._set_kv("board_cache", board.model_dump_json())

    async def list_recipes(self) -> list[AppRecipe]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute("SELECT data FROM recipes ORDER BY id").fetchall()
            return [AppRecipe.model_validate_json(r["data"]) for r in rows]

    async def get_recipe(self, recipe_id: str) -> AppRecipe | None:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute("SELECT data FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
            return AppRecipe.model_validate_json(row["data"]) if row is not None else None

    async def upsert_recipe(self, recipe: AppRecipe) -> AppRecipe:
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                "INSERT INTO recipes (id, data) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET data = excluded.data",
                (recipe.id, recipe.model_dump_json()),
            )
            conn.commit()
            return recipe

    async def delete_recipe(self, recipe_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM recipes WHERE id = ?", (recipe_id,))
            conn.commit()
            return cur.rowcount > 0

    async def list_schedules(self) -> list[ScheduledMessage]:
        with self._lock:
            conn = self._require_conn()
            rows = conn.execute("SELECT data FROM schedules ORDER BY id").fetchall()
            return [ScheduledMessage.model_validate_json(r["data"]) for r in rows]

    async def get_schedule(self, schedule_id: str) -> ScheduledMessage | None:
        with self._lock:
            conn = self._require_conn()
            row = conn.execute(
                "SELECT data FROM schedules WHERE id = ?", (schedule_id,)
            ).fetchone()
            return ScheduledMessage.model_validate_json(row["data"]) if row is not None else None

    async def upsert_schedule(self, schedule: ScheduledMessage) -> ScheduledMessage:
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                "INSERT INTO schedules (id, data) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET data = excluded.data",
                (schedule.id, schedule.model_dump_json()),
            )
            conn.commit()
            return schedule

    async def delete_schedule(self, schedule_id: str) -> bool:
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
            conn.commit()
            return cur.rowcount > 0

    async def get_runtime_state(self) -> RuntimeState:
        raw = self._get_kv("runtime_state")
        return RuntimeState.model_validate_json(raw) if raw else RuntimeState()

    async def save_runtime_state(self, state: RuntimeState) -> None:
        self._set_kv("runtime_state", state.model_dump_json())
