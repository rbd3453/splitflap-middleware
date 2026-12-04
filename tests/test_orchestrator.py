from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from splitflap_middleware.config import load_settings
from splitflap_middleware.models import (
    AppRecipe,
    BoardDevice,
    DisplayPayload,
    ScheduledMessage,
)
from splitflap_middleware.orchestrator import Orchestrator
from splitflap_middleware.storage.sqlite_store import SqliteStateStore
from splitflap_middleware.transport.base import BoardTransport


class FakeTransport(BoardTransport):
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def fetch_board_info(self) -> BoardDevice:
        return BoardDevice(device_id="test", version="1.2.29", reachable=True)

    async def send_display(
        self,
        *,
        text: str,
        transient: bool = False,
        hold_seconds: int = 30,
        priority: int = 50,
    ) -> dict[str, Any]:
        entry = {
            "text": text,
            "transient": transient,
            "hold_seconds": hold_seconds,
            "priority": priority,
        }
        self.sent.append(entry)
        return entry

    async def calibrate_action(self, body: dict[str, Any]) -> dict[str, Any]:
        return {"status": "ok"}

    async def get_discovered_rotors(self) -> Any:
        return []

    async def identify_rotor(self, body: dict[str, Any]) -> dict[str, Any]:
        return {"status": "ok"}

    async def pair_rotor(self, body: dict[str, Any]) -> dict[str, Any]:
        return {"status": "ok"}

    async def close(self) -> None:
        return None


def _make_orchestrator(
    tmp_path: Path, transport: FakeTransport, store: SqliteStateStore
) -> Orchestrator:
    settings = load_settings(
        options_path=tmp_path / "missing.json",
        env_file=tmp_path / "missing.env",
        container_data_dir=tmp_path,
        timezone="UTC",
    )
    return Orchestrator(
        settings=settings,
        store=store,
        transport=transport,
        http_client=httpx.AsyncClient(),
    )


@pytest.mark.asyncio
async def test_stateless_orchestrator_cron_dedup_priority_and_transient_revert(
    tmp_path: Path,
) -> None:
    transport = FakeTransport()
    store1 = SqliteStateStore(tmp_path)
    await store1.initialize()

    await store1.upsert_recipe(
        AppRecipe(
            id="quote",
            name="Quotes",
            provider="quotes",
            enabled=True,
            priority=20,
            refresh_interval_minutes=10,
            config={"index": 0},
        )
    )
    await store1.upsert_schedule(
        ScheduledMessage(
            id="noon",
            name="Noon Alert",
            text="EAT",
            cron="30 12 * * *",
            enabled=True,
            priority=80,
            transient=True,
            hold_seconds=60,
        )
    )
    await store1.close()

    # Cold start 1: 12:25 UTC -> recipe runs ("NOW")
    store2 = SqliteStateStore(tmp_path)
    await store2.initialize()
    orch2 = _make_orchestrator(tmp_path, transport, store2)
    t0 = datetime(2026, 6, 1, 12, 25, 0, tzinfo=timezone.utc)
    res1 = await orch2.tick(now=t0)
    assert res1.dispatched_text == "NOW"
    assert len(transport.sent) == 1
    await orch2.http_client.aclose()
    await store2.close()

    # Cold start 2: 12:26 UTC -> recipe interval (10m) has not elapsed, nothing dispatched
    store3 = SqliteStateStore(tmp_path)
    await store3.initialize()
    orch3 = _make_orchestrator(tmp_path, transport, store3)
    res2 = await orch3.tick(now=t0 + timedelta(minutes=1))
    assert res2.dispatched_text is None
    assert len(transport.sent) == 1
    await orch3.http_client.aclose()
    await store3.close()

    # Cold start 3: 12:30:05 UTC -> cron fires ("EAT", transient 60s), overrides base ("NOW")
    store4 = SqliteStateStore(tmp_path)
    await store4.initialize()
    orch4 = _make_orchestrator(tmp_path, transport, store4)
    t_cron = datetime(2026, 6, 1, 12, 30, 5, tzinfo=timezone.utc)
    res3 = await orch4.tick(now=t_cron)
    assert res3.dispatched_text == "EAT"
    assert len(transport.sent) == 2

    # Same minute tick (12:30:40 UTC) -> cron must NOT double-fire in the same minute
    res4 = await orch4.tick(now=datetime(2026, 6, 1, 12, 30, 40, tzinfo=timezone.utc))
    assert res4.dispatched_text is None
    assert len(transport.sent) == 2
    await orch4.http_client.aclose()
    await store4.close()

    # Cold start 4: 12:31:10 UTC -> transient hold expired, auto-reverts to "NOW"
    store5 = SqliteStateStore(tmp_path)
    await store5.initialize()
    orch5 = _make_orchestrator(tmp_path, transport, store5)
    res5 = await orch5.tick(now=datetime(2026, 6, 1, 12, 31, 10, tzinfo=timezone.utc))
    assert res5.reverted is True
    assert res5.dispatched_text == "NOW"
    assert len(transport.sent) == 3

    # Manual transient display blocks lower-priority recipe while active
    await orch5.dispatch_display(
        DisplayPayload(text="HI!", transient=True, hold_seconds=120, priority=60),
        now=datetime(2026, 6, 1, 12, 35, 0, tzinfo=timezone.utc),
    )
    assert len(transport.sent) == 4
    res6 = await orch5.tick(now=datetime(2026, 6, 1, 12, 36, 0, tzinfo=timezone.utc))
    assert res6.dispatched_text is None
    assert res6.skipped_reason == "active_transient"
    assert len(transport.sent) == 4

    # Deduplication check when pushing identical non-forced text
    dedup = await orch5.dispatch_display(
        DisplayPayload(text="HI!", force=False),
        now=datetime(2026, 6, 1, 12, 36, 5, tzinfo=timezone.utc),
    )
    assert dedup.dispatched is False
    assert dedup.reason == "deduplicated"
    assert len(transport.sent) == 4

    await orch5.http_client.aclose()
    await store5.close()


@pytest.mark.asyncio
async def test_tick_isolates_failing_recipe_so_healthy_recipes_run(
    tmp_path: Path,
    respx_mock: Any,
) -> None:
    respx_mock.get("https://geocoding-api.open-meteo.com/v1/search").mock(
        return_value=httpx.Response(200, json={"results": []})
    )

    transport = FakeTransport()
    store = SqliteStateStore(tmp_path)
    await store.initialize()

    # High-priority weather recipe with unresolvable location
    await store.upsert_recipe(
        AppRecipe(
            id="bad_weather",
            name="Broken Weather",
            type="weather",
            enabled=True,
            priority=90,
            refresh_interval_minutes=15,
            config={"location": "ZZZ_NOWHERE_999"},
        )
    )
    # Lower-priority healthy recipe should still execute
    await store.upsert_recipe(
        AppRecipe(
            id="good_quote",
            name="Healthy Quote",
            type="quotes",
            enabled=True,
            priority=20,
            refresh_interval_minutes=15,
            config={"index": 0},
        )
    )

    orch = _make_orchestrator(tmp_path, transport, store)
    summary = await orch.tick(now=datetime(2026, 6, 1, 14, 0, 0, tzinfo=timezone.utc))

    assert summary.dispatched_text == "NOW"
    assert len(summary.errors) == 1
    assert "bad_weather" in summary.errors[0]
    assert len(transport.sent) == 1

    await orch.http_client.aclose()
    await store.close()
