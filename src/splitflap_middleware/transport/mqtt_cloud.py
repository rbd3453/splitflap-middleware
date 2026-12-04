from __future__ import annotations

import asyncio
import json
from typing import Any

from splitflap_middleware.models import BoardDevice
from splitflap_middleware.storage.base import StateStore
from splitflap_middleware.transport.base import BoardTransport


class MqttCloudTransport(BoardTransport):
    """MQTT publish transport for Cloud Run mode (lazy-imports paho-mqtt)."""

    def __init__(
        self,
        *,
        board_id: str,
        store: StateStore,
        broker: str,
        port: int = 8883,
        username: str = "",
        password: str = "",
        tls: bool = True,
        topic_prefix: str = "splitflap",
    ) -> None:
        self.board_id = board_id
        self.store = store
        self.broker = broker
        self.port = port
        self.username = username
        self.password = password
        self.tls = tls
        self.topic_prefix = topic_prefix.strip("/")

    def _publish_sync(self, topic: str, payload: dict[str, Any]) -> None:
        import paho.mqtt.client as mqtt  # lazy import for cloud mode only

        if not self.broker:
            raise RuntimeError("MQTT_BROKER is not configured")

        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        if self.username:
            client.username_pw_set(self.username, self.password or None)
        if self.tls:
            client.tls_set()

        client.connect(self.broker, self.port, keepalive=15)
        client.loop_start()
        try:
            info = client.publish(topic, json.dumps(payload), qos=1)
            info.wait_for_publish(timeout=5.0)
        finally:
            client.loop_stop()
            client.disconnect()

    async def fetch_board_info(self) -> BoardDevice:
        cached = await self.store.get_board_cache()
        if cached is not None:
            return cached.model_copy(update={"reachable": False})
        return BoardDevice(device_id=self.board_id, version="cloud-cached", reachable=False)

    async def send_display(
        self,
        *,
        text: str,
        transient: bool = False,
        hold_seconds: int = 30,
        priority: int = 50,
    ) -> dict[str, Any]:
        topic = f"{self.topic_prefix}/{self.board_id}/display"
        payload = {
            "text": text,
            "transient": transient,
            "hold_seconds": hold_seconds,
            "priority": priority,
        }
        await asyncio.to_thread(self._publish_sync, topic, payload)
        return {"status": "published", "topic": topic, **payload}

    async def calibrate_action(self, body: dict[str, Any]) -> dict[str, Any]:
        topic = f"{self.topic_prefix}/{self.board_id}/calibrate"
        await asyncio.to_thread(self._publish_sync, topic, body)
        return {"status": "published", "topic": topic}

    async def get_discovered_rotors(self) -> Any:
        raise NotImplementedError("Rotor discovery is only available in local LAN mode")

    async def identify_rotor(self, body: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("Rotor identification is only available in local LAN mode")

    async def pair_rotor(self, body: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("Rotor pairing is only available in local LAN mode")

    async def close(self) -> None:
        return None
