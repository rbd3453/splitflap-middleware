from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from splitflap_middleware.models import BoardDevice


class BoardTransport(ABC):
    """Transport abstraction for LAN ESP32 HTTP vs Cloud MQTT."""

    @abstractmethod
    async def fetch_board_info(self) -> BoardDevice: ...

    @abstractmethod
    async def send_display(
        self,
        *,
        text: str,
        transient: bool = False,
        hold_seconds: int = 30,
        priority: int = 50,
    ) -> dict[str, Any]: ...

    @abstractmethod
    async def calibrate_action(self, body: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    async def get_discovered_rotors(self) -> Any: ...

    @abstractmethod
    async def identify_rotor(self, body: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    async def pair_rotor(self, body: dict[str, Any]) -> dict[str, Any]: ...

    @abstractmethod
    async def close(self) -> None: ...
