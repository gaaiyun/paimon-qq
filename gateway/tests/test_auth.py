from __future__ import annotations

import time

import httpx

from paimon_gateway.auth.device_sessions import (
    TicketStore,
    origin_is_allowed,
    pairing_code_matches,
)
from paimon_gateway.hermes.auth import HermesDashboardAuth


def test_pairing_code_uses_exact_match() -> None:
    assert pairing_code_matches("correct-long-code", "correct-long-code")
    assert not pairing_code_matches("correct-long-code", "wrong")
    assert not pairing_code_matches("", "")


def test_ticket_is_single_use() -> None:
    store = TicketStore(ttl_seconds=30)
    value, _ = store.mint(device_id=7)
    first = store.consume(value)
    assert first is not None
    assert first.device_id == 7
    assert store.consume(value) is None


def test_revoking_device_discards_all_unconsumed_tickets() -> None:
    store = TicketStore(ttl_seconds=30)
    revoked_a, _ = store.mint(device_id=7)
    revoked_b, _ = store.mint(device_id=7)
    retained, _ = store.mint(device_id=8)

    assert store.revoke_device(7) == 2
    assert store.consume(revoked_a) is None
    assert store.consume(revoked_b) is None
    assert store.consume(retained) is not None


def test_expired_ticket_is_rejected(monkeypatch) -> None:
    now = 1_000
    monkeypatch.setattr(time, "time", lambda: now)
    store = TicketStore(ttl_seconds=1)
    value, _ = store.mint(device_id=3)
    monkeypatch.setattr(time, "time", lambda: now + 2)
    assert store.consume(value) is None


def test_origin_allows_native_same_origin_and_explicit_origin() -> None:
    assert origin_is_allowed(None, "example.test", ())
    assert origin_is_allowed("https://example.test", "example.test", ())
    assert origin_is_allowed(
        "https://companion.example",
        "proxy.internal",
        ("https://companion.example",),
    )
    assert not origin_is_allowed("https://evil.test", "example.test", ())


async def test_dashboard_auth_deletes_session_through_official_endpoint(
    monkeypatch,
) -> None:
    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            self.deleted_paths: list[str] = []

        async def delete(self, path: str):
            self.deleted_paths.append(path)
            return httpx.Response(204)

        async def aclose(self) -> None:
            pass

    client = FakeClient()
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kwargs: client)
    auth = HermesDashboardAuth(
        base_url="http://hermes.test",
        provider="basic",
        username="user",
        password="password",
    )

    assert await auth.delete_session("private/id") is True
    assert client.deleted_paths == ["/api/sessions/private%2Fid"]
