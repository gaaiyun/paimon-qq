from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx


class HermesAuthenticationError(RuntimeError):
    pass


class HermesDashboardAuth:
    def __init__(
        self,
        *,
        base_url: str,
        provider: str,
        username: str,
        password: str,
    ) -> None:
        self._provider = provider
        self._username = username
        self._password = password
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            follow_redirects=False,
            timeout=15.0,
        )

    async def login(self) -> None:
        response = await self._client.post(
            "/auth/password-login",
            json={
                "provider": self._provider,
                "username": self._username,
                "password": self._password,
                "next": "/",
            },
        )
        if response.status_code != 200:
            raise HermesAuthenticationError(
                f"Hermes dashboard login failed with HTTP {response.status_code}"
            )

    async def mint_ws_ticket(self) -> str:
        response = await self._client.post("/api/auth/ws-ticket")
        if response.status_code == 401:
            await self.login()
            response = await self._client.post("/api/auth/ws-ticket")
        if response.status_code != 200:
            raise HermesAuthenticationError(
                f"Hermes WS ticket failed with HTTP {response.status_code}"
            )
        body: dict[str, Any] = response.json()
        ticket = str(body.get("ticket") or "")
        if not ticket:
            raise HermesAuthenticationError("Hermes WS ticket response was empty")
        return ticket

    async def delete_session(self, session_id: str) -> bool:
        path = f"/api/sessions/{quote(session_id, safe='')}"
        response = await self._client.delete(path)
        if response.status_code == 401:
            await self.login()
            response = await self._client.delete(path)
        if response.status_code in {200, 204, 404}:
            return True
        raise RuntimeError(
            f"Hermes session deletion failed with HTTP {response.status_code}"
        )

    async def close(self) -> None:
        await self._client.aclose()
