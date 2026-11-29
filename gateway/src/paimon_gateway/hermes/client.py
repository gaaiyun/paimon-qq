from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

import websockets

from .auth import HermesDashboardAuth

logger = logging.getLogger(__name__)

EventHandler = Callable[[dict[str, Any]], Awaitable[None]]


class HermesRPCError(RuntimeError):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class HermesRPCClient:
    def __init__(
        self,
        *,
        ws_base_url: str,
        auth: HermesDashboardAuth,
        request_timeout: float = 150.0,
    ) -> None:
        self._ws_base_url = ws_base_url.rstrip("/")
        self._auth = auth
        self._request_timeout = request_timeout
        self._socket: Any = None
        self._read_task: asyncio.Task[None] | None = None
        self._connect_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._next_id = 1
        self._event_handler: EventHandler | None = None
        self._closed = False

    @property
    def connected(self) -> bool:
        return self._socket is not None and not self._closed

    def set_event_handler(self, handler: EventHandler) -> None:
        self._event_handler = handler

    async def start(self) -> None:
        self._closed = False
        await self._ensure_connected()

    async def request(self, method: str, params: dict[str, Any]) -> Any:
        await self._ensure_connected()
        loop = asyncio.get_running_loop()
        request_id = self._next_id
        self._next_id += 1
        future: asyncio.Future[Any] = loop.create_future()
        self._pending[request_id] = future
        frame = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        }
        try:
            async with self._write_lock:
                await self._socket.send(json.dumps(frame, ensure_ascii=False))
            return await asyncio.wait_for(future, timeout=self._request_timeout)
        except Exception:
            self._pending.pop(request_id, None)
            raise

    async def delete_session(self, session_id: str) -> bool:
        return await self._auth.delete_session(session_id)

    async def close(self) -> None:
        self._closed = True
        socket, self._socket = self._socket, None
        if socket is not None:
            await socket.close()
        if self._read_task is not None:
            self._read_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._read_task
            self._read_task = None
        self._fail_pending(ConnectionError("Hermes connection closed"))
        await self._auth.close()

    async def _ensure_connected(self) -> None:
        if self._socket is not None:
            return
        async with self._connect_lock:
            if self._socket is not None:
                return
            if self._closed:
                raise ConnectionError("Hermes client is closed")
            await self._auth.login()
            ticket = await self._auth.mint_ws_ticket()
            url = f"{self._ws_base_url}/api/ws?ticket={quote(ticket)}"
            socket = await websockets.connect(
                url,
                open_timeout=15,
                close_timeout=5,
                ping_interval=20,
                ping_timeout=20,
                max_size=8 * 1024 * 1024,
            )
            self._socket = socket
            first = json.loads(await asyncio.wait_for(socket.recv(), timeout=15))
            if first.get("method") != "event" or (
                first.get("params") or {}
            ).get("type") != "gateway.ready":
                await socket.close()
                self._socket = None
                raise ConnectionError("Hermes did not send gateway.ready")
            if self._event_handler is not None:
                await self._event_handler(first)
            self._read_task = asyncio.create_task(
                self._read_loop(socket), name="hermes-rpc-reader"
            )

    async def _read_loop(self, socket: Any) -> None:
        try:
            async for raw in socket:
                try:
                    frame = json.loads(raw)
                except (TypeError, json.JSONDecodeError):
                    logger.warning("Ignoring malformed Hermes frame")
                    continue
                response_id = frame.get("id")
                if response_id is not None:
                    future = self._pending.pop(response_id, None)
                    if future is None or future.done():
                        continue
                    error = frame.get("error")
                    if isinstance(error, dict):
                        future.set_exception(
                            HermesRPCError(
                                int(error.get("code") or -32603),
                                str(error.get("message") or "Hermes RPC error"),
                            )
                        )
                    else:
                        future.set_result(frame.get("result"))
                    continue
                if frame.get("method") == "event" and self._event_handler is not None:
                    await self._event_handler(frame)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Hermes websocket disconnected: %s", type(exc).__name__)
        finally:
            if self._socket is socket:
                self._socket = None
            self._fail_pending(ConnectionError("Hermes websocket disconnected"))

    def _fail_pending(self, exc: Exception) -> None:
        pending = list(self._pending.values())
        self._pending.clear()
        for future in pending:
            if not future.done():
                future.set_exception(exc)
