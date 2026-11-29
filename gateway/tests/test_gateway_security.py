from __future__ import annotations

import base64
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from paimon_gateway.app import create_app

ORIGIN = {"Origin": "http://testserver"}


def _pair_and_mint_ticket(client: TestClient, pairing_code: str) -> str:
    response = client.post(
        "/api/pair",
        headers=ORIGIN,
        json={"code": pairing_code, "device_name": "安全测试设备"},
    )
    response.raise_for_status()
    ticket = client.post("/api/ws-ticket", headers=ORIGIN)
    ticket.raise_for_status()
    return ticket.json()["ticket"]


def _pair(client: TestClient, pairing_code: str, name: str) -> tuple[int, str]:
    response = client.post(
        "/api/pair",
        headers=ORIGIN,
        json={"code": pairing_code, "device_name": name},
    )
    response.raise_for_status()
    return response.json()["device_id"], response.cookies["paimon_device"]


def _device_headers(cookie: str) -> dict[str, str]:
    return {**ORIGIN, "Cookie": f"paimon_device={cookie}"}


def test_websocket_authenticates_with_ticket_in_first_frame(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        ticket = _pair_and_mint_ticket(client, settings.pairing_code)

        with client.websocket_connect("/api/ws", headers=ORIGIN) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            ready = websocket.receive_json()

        assert ready["type"] == "session.ready"


def test_websocket_first_frame_ticket_is_single_use(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        ticket = _pair_and_mint_ticket(client, settings.pairing_code)
        with client.websocket_connect("/api/ws", headers=ORIGIN) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            assert websocket.receive_json()["type"] == "session.ready"

        with client.websocket_connect("/api/ws", headers=ORIGIN) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            with pytest.raises(WebSocketDisconnect) as closed:
                websocket.receive_json()
        assert closed.value.code == 4401


def test_websocket_rejects_business_frame_before_authentication(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        with client.websocket_connect("/api/ws", headers=ORIGIN) as websocket:
            websocket.send_json({"type": "session.open", "payload": {}})
            with pytest.raises(WebSocketDisconnect) as closed:
                websocket.receive_json()
        assert closed.value.code == 4401


def test_websocket_authentication_times_out(settings, fake_hermes) -> None:
    timeout_settings = replace(settings, ws_auth_timeout_seconds=0.01)
    app = create_app(timeout_settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        with (
            client.websocket_connect("/api/ws", headers=ORIGIN) as websocket,
            pytest.raises(WebSocketDisconnect) as closed,
        ):
            websocket.receive_json()
        assert closed.value.code == 4401


def test_websocket_rejects_ticket_in_query_string(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        ticket = _pair_and_mint_ticket(client, settings.pairing_code)
        with (
            pytest.raises(WebSocketDisconnect) as closed,
            client.websocket_connect(f"/api/ws?ticket={ticket}", headers=ORIGIN),
        ):
            pass
        assert closed.value.code == 4401


def test_websocket_auth_timeout_cannot_exceed_five_seconds(settings) -> None:
    with pytest.raises(ValueError, match="at most 5"):
        replace(settings, ws_auth_timeout_seconds=5.01).validate()


def test_pairing_failures_are_rate_limited_by_peer_ip(settings, fake_hermes) -> None:
    limited = replace(
        settings,
        pairing_max_failures=2,
        pairing_window_seconds=600,
        pairing_cooldown_seconds=900,
    )
    app = create_app(limited, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        for spoofed_ip in ("198.51.100.1", "198.51.100.2"):
            response = client.post(
                "/api/pair",
                headers={**ORIGIN, "X-Forwarded-For": spoofed_ip},
                json={"code": "wrong", "device_name": "攻击者"},
            )
            assert response.status_code == 401

        blocked = client.post(
            "/api/pair",
            headers={**ORIGIN, "X-Forwarded-For": "198.51.100.3"},
            json={"code": settings.pairing_code, "device_name": "仍是同一对端"},
        )

    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0


def test_trusted_proxy_forwarding_separates_pairing_clients(settings, fake_hermes) -> None:
    proxied = replace(
        settings,
        trusted_proxies=("testclient",),
        pairing_max_failures=1,
        pairing_window_seconds=600,
        pairing_cooldown_seconds=900,
    )
    app = create_app(proxied, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        failed = client.post(
            "/api/pair",
            headers={**ORIGIN, "Forwarded": 'for="198.51.100.10";proto=https'},
            json={"code": "wrong", "device_name": "设备 A"},
        )
        paired = client.post(
            "/api/pair",
            headers={**ORIGIN, "X-Forwarded-For": "198.51.100.11"},
            json={"code": settings.pairing_code, "device_name": "设备 B"},
        )

    assert failed.status_code == 401
    assert paired.status_code == 200


def test_successful_pairing_clears_failure_history(settings, fake_hermes) -> None:
    limited = replace(
        settings,
        pairing_max_failures=2,
        pairing_window_seconds=600,
        pairing_cooldown_seconds=900,
    )
    app = create_app(limited, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        assert client.post(
            "/api/pair",
            headers=ORIGIN,
            json={"code": "wrong", "device_name": "设备"},
        ).status_code == 401
        assert client.post(
            "/api/pair",
            headers=ORIGIN,
            json={"code": settings.pairing_code, "device_name": "设备"},
        ).status_code == 200
        assert client.post(
            "/api/pair",
            headers=ORIGIN,
            json={"code": "wrong-again", "device_name": "设备"},
        ).status_code == 401
        not_blocked = client.post(
            "/api/pair",
            headers=ORIGIN,
            json={"code": settings.pairing_code, "device_name": "设备"},
        )

    assert not_blocked.status_code == 200


def test_devices_api_lists_paired_devices_and_revokes_tickets(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        current_id, current_cookie = _pair(client, settings.pairing_code, "当前设备")
        other_id, other_cookie = _pair(client, settings.pairing_code, "待撤销设备")
        current_headers = _device_headers(current_cookie)
        other_headers = _device_headers(other_cookie)
        ticket = client.post("/api/ws-ticket", headers=other_headers).json()["ticket"]

        listed = client.get("/api/devices", headers=current_headers)
        revoked = client.delete(f"/api/devices/{other_id}", headers=current_headers)

        assert listed.status_code == 200
        assert listed.json() == [
            {
                "id": current_id,
                "name": "当前设备",
                "created_at": listed.json()[0]["created_at"],
                "last_seen_at": listed.json()[0]["last_seen_at"],
                "is_current": True,
            },
            {
                "id": other_id,
                "name": "待撤销设备",
                "created_at": listed.json()[1]["created_at"],
                "last_seen_at": listed.json()[1]["last_seen_at"],
                "is_current": False,
            },
        ]
        assert revoked.status_code == 204
        assert client.get("/api/session", headers=other_headers).status_code == 401
        assert app.state.paimon.tickets.consume(ticket) is None
        assert [item["id"] for item in client.get(
            "/api/devices", headers=current_headers
        ).json()] == [current_id]


def test_revoking_current_device_clears_cookie(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        device_id, cookie = _pair(client, settings.pairing_code, "当前设备")
        response = client.delete(
            f"/api/devices/{device_id}", headers=_device_headers(cookie)
        )

    assert response.status_code == 204
    assert "paimon_device" in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]


def test_authenticated_device_can_rotate_pairing_code_once(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        _, cookie = _pair(client, settings.pairing_code, "管理设备")
        response = client.post(
            "/api/pairing-code/rotate",
            headers=_device_headers(cookie),
        )
        rotated_code = response.json()["pairing_code"]

        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "no-store"
        assert len(rotated_code) >= 24
        assert client.post(
            "/api/pair",
            headers=ORIGIN,
            json={"code": settings.pairing_code, "device_name": "旧码设备"},
        ).status_code == 401
        assert client.post(
            "/api/pair",
            headers=ORIGIN,
            json={"code": rotated_code, "device_name": "新码设备"},
        ).status_code == 200


def test_pairing_code_rotation_requires_a_paired_device(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        response = client.post("/api/pairing-code/rotate", headers=ORIGIN)

    assert response.status_code == 401


class _PrivateProvider:
    async def list_models(self) -> set[str]:
        return {"grok-4.5"}

    async def complete(self, **_kwargs) -> str:
        return "unused"

    async def close(self) -> None:
        pass


def test_delete_device_can_atomically_delete_private_data(settings, fake_hermes) -> None:
    private_settings = replace(
        settings,
        private_data_key=base64.urlsafe_b64encode(b"s" * 32).decode("ascii"),
        private_provider_base_url="https://provider.test/v1",
        private_provider_api_key="secret",
    )
    app = create_app(
        private_settings,
        hermes_client=fake_hermes,
        independent_provider=_PrivateProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        owner_id, owner_cookie = _pair(client, settings.pairing_code, "所有者")
        target_id, _ = _pair(client, settings.pairing_code, "私密设备")
        app.state.paimon.private_store.create_conversation(
            device_id=target_id,
            title="必须删除",
            model="grok-4.5",
            system_prompt="私密",
        )

        response = client.delete(
            f"/api/devices/{target_id}?delete_private_data=true",
            headers=_device_headers(owner_cookie),
        )

        assert response.status_code == 204
        assert app.state.paimon.private_store.list_conversations(target_id) == []
        assert [item["id"] for item in client.get(
            "/api/devices", headers=_device_headers(owner_cookie)
        ).json()] == [owner_id]


def test_revoked_active_websocket_cannot_dispatch_next_frame(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        owner_id, owner_cookie = _pair(client, settings.pairing_code, "管理设备")
        target_id, target_cookie = _pair(client, settings.pairing_code, "在线设备")
        target_headers = _device_headers(target_cookie)
        ticket = client.post("/api/ws-ticket", headers=target_headers).json()["ticket"]
        with client.websocket_connect("/api/ws", headers=target_headers) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            assert websocket.receive_json()["type"] == "session.ready"
            response = client.delete(
                f"/api/devices/{target_id}", headers=_device_headers(owner_cookie)
            )
            assert response.status_code == 204
            assert app.state.paimon.connections.count(target_id) == 0

            with pytest.raises(WebSocketDisconnect) as closed:
                websocket.receive_json()

        assert closed.value.code == 4401
        assert owner_id != target_id


def test_http_responses_include_security_headers_without_hsts(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        response = client.get("/health")

    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert "style-src 'self' 'unsafe-inline'" in response.headers[
        "Content-Security-Policy"
    ]
    assert "script-src 'self' 'wasm-unsafe-eval'" in response.headers[
        "Content-Security-Policy"
    ]
    assert "img-src 'self' data: blob:" in response.headers["Content-Security-Policy"]
    assert "media-src 'self' data: blob:" in response.headers["Content-Security-Policy"]
    assert "worker-src 'self' blob:" in response.headers["Content-Security-Policy"]
    assert "connect-src 'self' https: wss:" in response.headers[
        "Content-Security-Policy"
    ]
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Permissions-Policy"] == (
        "camera=(self), microphone=(self), geolocation=()"
    )
    assert "Strict-Transport-Security" not in response.headers


@pytest.mark.parametrize("method", ["PATCH", "DELETE"])
def test_cors_preflight_allows_mutating_device_methods(
    settings, fake_hermes, method: str
) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        response = client.options(
            "/api/devices/1",
            headers={
                "Origin": "http://testserver",
                "Access-Control-Request-Method": method,
            },
        )

    assert response.status_code == 200
    assert method in response.headers["Access-Control-Allow-Methods"]
