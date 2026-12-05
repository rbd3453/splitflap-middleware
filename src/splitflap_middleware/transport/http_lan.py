from __future__ import annotations

import asyncio
from typing import Any

import httpx

from splitflap_middleware.formatter import DEFAULT_CHARACTER_SET
from splitflap_middleware.models import BoardDevice, BoardDimensions, BoardStatus, RotorInfo
from splitflap_middleware.transport.base import BoardTransport


class HttpLanTransport(BoardTransport):
    """HTTP LAN transport targeting Master ESP32-C3 firmware (v1.2.29 and v1.3.0)."""

    def __init__(
        self,
        board_host: str,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        cleaned = board_host.strip().rstrip("/")
        if cleaned and not cleaned.lower().startswith(("http://", "https://")):
            cleaned = f"http://{cleaned}"
        self.board_host = cleaned
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            base_url=self.board_host,
            timeout=httpx.Timeout(connect=3.0, read=6.0, write=6.0, pool=6.0),
        )
        # Serialize hardware calls to avoid exhausting the ESP32-C3's limited lwIP sockets.
        self._lock = asyncio.Lock()

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        async with self._lock:
            response = await self._client.request(method, path, **kwargs)
            return response

    async def _request_with_fallback(
        self,
        method: str,
        primary_path: str,
        fallback_path: str,
        **kwargs: Any,
    ) -> httpx.Response:
        response = await self._request(method, primary_path, **kwargs)
        if response.status_code == 404:
            response = await self._request(method, fallback_path, **kwargs)
        response.raise_for_status()
        return response

    def _parse_board_info(self, data: dict[str, Any]) -> BoardDevice:
        raw_rotors = data.get("rotors") or data.get("slaves") or []
        rotors = [RotorInfo.model_validate(item) for item in raw_rotors]

        if isinstance(data.get("dimensions"), dict):
            dims_raw = data["dimensions"]
            total = int(dims_raw.get("total_characters") or len(rotors) or 3)
            rows = int(dims_raw.get("rows") or 1)
            cols = int(dims_raw.get("cols") or total)
            dimensions = BoardDimensions(total_characters=total, rows=rows, cols=cols)
        else:
            total = int(data.get("total_rotors") or data.get("total_characters") or len(rotors) or 3)
            rows = int(data.get("rows") or 1)
            cols = int(data.get("cols") or (total // rows if rows else total) or 3)
            dimensions = BoardDimensions(total_characters=total, rows=rows, cols=cols)

        if isinstance(data.get("status"), dict):
            status = BoardStatus.model_validate(data["status"])
        else:
            status = BoardStatus(
                is_busy=bool(data.get("is_busy", False)),
                free_heap=data.get("free_heap"),
            )

        return BoardDevice(
            device_id=str(data.get("device_id") or data.get("id") or "default"),
            version=str(data.get("version") or "unknown"),
            reachable=True,
            current_text=str(data.get("current_text") or ""),
            character_set=str(data.get("character_set") or DEFAULT_CHARACTER_SET),
            dimensions=dimensions,
            status=status,
            rotors=rotors,
        )

    async def fetch_board_info(self) -> BoardDevice:
        response = await self._request_with_fallback("GET", "/api/info", "/api/fleet")
        return self._parse_board_info(response.json())

    async def send_display(
        self,
        *,
        text: str,
        transient: bool = False,
        hold_seconds: int = 30,
        priority: int = 50,
    ) -> dict[str, Any]:
        payload = {
            "text": text,
            "transient": transient,
            "hold_seconds": hold_seconds,
            "priority": priority,
        }
        response = await self._request("POST", "/api/display", json=payload)
        response.raise_for_status()
        if response.content:
            try:
                return dict(response.json())
            except ValueError:
                pass
        return {"status": "ok", "text": text}

    async def calibrate_action(self, body: dict[str, Any]) -> dict[str, Any]:
        response = await self._request("POST", "/api/calibrate/action", json=body)
        response.raise_for_status()
        return response.json() if response.content else {"status": "ok"}

    async def get_discovered_rotors(self) -> Any:
        response = await self._request_with_fallback(
            "GET", "/api/rotors/discovered", "/api/slaves/discovered"
        )
        return response.json()

    async def identify_rotor(self, body: dict[str, Any]) -> dict[str, Any]:
        response = await self._request_with_fallback(
            "POST", "/api/rotors/identify", "/api/slaves/identify", json=body
        )
        return response.json() if response.content else {"status": "ok"}

    async def pair_rotor(self, body: dict[str, Any]) -> dict[str, Any]:
        response = await self._request_with_fallback(
            "POST", "/api/rotors/pair", "/api/slaves/pair", json=body
        )
        return response.json() if response.content else {"status": "ok"}
