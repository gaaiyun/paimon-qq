from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass

from fastapi import WebSocket


@dataclass(frozen=True, slots=True)
class DeviceConnection:
    websocket: WebSocket
    on_revoke: Callable[[], None]


class DeviceConnectionRegistry:
    """Tracks live sockets so device revocation can terminate them immediately."""

    def __init__(self) -> None:
        self._connections: dict[int, set[DeviceConnection]] = {}
        self._lock = asyncio.Lock()

    async def register(
        self, device_id: int, websocket: WebSocket, on_revoke: Callable[[], None]
    ) -> None:
        async with self._lock:
            self._connections.setdefault(device_id, set()).add(
                DeviceConnection(websocket, on_revoke)
            )

    async def unregister(self, device_id: int, websocket: WebSocket) -> None:
        async with self._lock:
            connections = self._connections.get(device_id)
            if not connections:
                return
            connections.difference_update(
                {
                    connection
                    for connection in connections
                    if connection.websocket is websocket
                }
            )
            if not connections:
                self._connections.pop(device_id, None)

    async def revoke(self, device_id: int) -> None:
        async with self._lock:
            connections = list(self._connections.pop(device_id, set()))
        for connection in connections:
            with suppress(Exception):
                connection.on_revoke()
            with suppress(Exception):
                await connection.websocket.close(code=4401)

    def count(self, device_id: int) -> int:
        return len(self._connections.get(device_id, ()))
