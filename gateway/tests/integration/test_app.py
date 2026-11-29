from __future__ import annotations

import asyncio
import base64
import mimetypes
import threading
from dataclasses import replace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from paimon_gateway.app import create_app
from paimon_gateway.independent.provider import OpenAICompatibleProvider
from paimon_gateway.voice_relay import VoiceResult


class FakeIndependentProvider:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def list_models(self) -> set[str]:
        return {"grok-4.5", "grok-4.3"}

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        self.calls.append({"model": model, "messages": messages, "max_tokens": max_tokens})
        return "设备隔离回复"

    async def close(self) -> None:
        return None


def test_webp_skin_is_served_as_an_image_without_an_os_mime_entry(
    settings, fake_hermes, tmp_path, monkeypatch,
):
    mimetypes.init()
    monkeypatch.delitem(mimetypes.types_map, ".webp", raising=False)
    assets = tmp_path / "web"
    assets.mkdir()
    (assets / "compass.webp").write_bytes(b"fixture")
    app = create_app(replace(settings, web_dist=assets), hermes_client=fake_hermes)
    with TestClient(app) as client:
        response = client.head("/compass.webp")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/webp"


@pytest.mark.parametrize("code", ["INSUFFICIENT_BALANCE", "OTHER_FORBIDDEN"])
def test_private_provider_forbidden_websocket_message(settings, fake_hermes, code):
    base_url = "https://provider.test/v1"
    provider = OpenAICompatibleProvider(
        base_url=base_url, api_key="fixture",
        client=httpx.AsyncClient(
            base_url=base_url, transport=httpx.MockTransport(
                lambda _: httpx.Response(403, json={"code": code, "message": "private details"})
            )
        ),
    )
    configured = replace(
        settings, private_data_key=base64.urlsafe_b64encode(b"t" * 32).decode(),
        private_provider_base_url=base_url, private_provider_api_key="fixture",
    )
    app = create_app(configured, hermes_client=fake_hermes, independent_provider=provider)
    headers = {"Origin": "http://testserver"}
    with TestClient(app) as client:
        pair = client.post("/api/pair", headers=headers, json={
            "code": settings.pairing_code, "device_name": "phone",
        })
        headers["Cookie"] = f"paimon_device={pair.cookies['paimon_device']}"
        conversation = client.post(
            "/api/private-conversations", headers=headers, json={"title": "Balance"}
        ).json()
        ticket = client.post("/api/ws-ticket", headers=headers).json()["ticket"]
        with client.websocket_connect("/api/ws", headers=headers) as ws:
            ws.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            assert ws.receive_json()["type"] == "session.ready"
            ws.send_json({
                "type": "independent.prompt.submit", "request_id": "balance",
                "payload": {"conversation_id": conversation["id"], "text": "hello"},
            })
            assert ws.receive_json()["type"] == "independent.message.start"
            error = ws.receive_json()
            assert error["type"] == "error"
            assert error["request_id"] == "balance"
            expected = (
                "模型供应商账户余额不足，请充值或切换到有余额的供应商。"
                if code == "INSUFFICIENT_BALANCE" else "Request failed: HTTPStatusError"
            )
            assert error["payload"]["message"] == expected
            assert "private details" not in str(error)


class InterruptibleIndependentProvider(FakeIndependentProvider):
    def __init__(self) -> None:
        super().__init__()
        self.cancelled = threading.Event()

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        self.calls.append({"model": model, "messages": messages, "max_tokens": max_tokens})
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return "不应完成"


class SlowIndependentProvider(FakeIndependentProvider):
    def __init__(self) -> None:
        super().__init__()
        self.cancelled = threading.Event()

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        self.calls.append({"model": model, "messages": messages, "max_tokens": max_tokens})
        try:
            await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return "不应在超时后完成"


def test_pair_ticket_and_websocket_share_session(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        pair = client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "测试手机"},
        )
        assert pair.status_code == 200
        assert pair.json()["paired"] is True

        ticket_response = client.post(
            "/api/ws-ticket", headers={"Origin": "http://testserver"}
        )
        assert ticket_response.status_code == 200
        ticket = ticket_response.json()["ticket"]

        with client.websocket_connect(
            "/api/ws", headers={"Origin": "http://testserver"}
        ) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            ready = websocket.receive_json()
            assert ready["type"] == "session.ready"
            assert ready["payload"]["hermes_session_id"] == fake_hermes.durable_session_id

            websocket.send_json(
                {
                    "type": "prompt.submit",
                    "request_id": "phone-1",
                    "payload": {"text": "你好"},
                }
            )
            observed = []
            while True:
                frame = websocket.receive_json()
                observed.append(frame["type"])
                if frame["type"] == "message.complete":
                    assert frame["payload"]["text"] == "收到：你好"
                    break
            assert "prompt.accepted" in observed
            assert "message.delta" in observed


def test_ticket_cannot_be_reused(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "测试手机"},
        )
        ticket = client.post(
            "/api/ws-ticket", headers={"Origin": "http://testserver"}
        ).json()["ticket"]
        with client.websocket_connect(
            "/api/ws", headers={"Origin": "http://testserver"}
        ) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            pass
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect(
                "/api/ws", headers={"Origin": "http://testserver"}
            ) as websocket,
        ):
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            websocket.receive_json()


def test_camera_frame_reaches_same_hermes_session(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "视觉测试"},
        )
        ticket = client.post(
            "/api/ws-ticket", headers={"Origin": "http://testserver"}
        ).json()["ticket"]
        with client.websocket_connect(
            "/api/ws", headers={"Origin": "http://testserver"}
        ) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            websocket.receive_json()
            websocket.send_json(
                {
                    "type": "vision.submit",
                    "request_id": "camera-1",
                    "payload": {
                        "text": "描述你看到的内容",
                        "image_data_url": "data:image/jpeg;base64,AA==",
                        "filename": "paimon-camera.jpg",
                    },
                }
            )
            while websocket.receive_json()["type"] != "message.complete":
                pass

        attach = next(
            params for method, params in fake_hermes.calls if method == "image.attach_bytes"
        )
        prompt = next(
            params
            for method, params in fake_hermes.calls
            if method == "prompt.submit" and params["text"] == "描述你看到的内容"
        )
        assert attach["session_id"] == prompt["session_id"] == fake_hermes.live_session_id


def test_document_reaches_same_hermes_session(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "文件测试"},
        )
        ticket = client.post(
            "/api/ws-ticket", headers={"Origin": "http://testserver"}
        ).json()["ticket"]
        with client.websocket_connect(
            "/api/ws", headers={"Origin": "http://testserver"}
        ) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            websocket.receive_json()
            websocket.send_json(
                {
                    "type": "file.submit",
                    "request_id": "file-1",
                    "payload": {
                        "text": "总结附件",
                        "file_data_url": "data:text/plain;base64,5rWL6K+V",
                        "filename": "notes.txt",
                    },
                }
            )
            while websocket.receive_json()["type"] != "message.complete":
                pass

    attachment = next(
        params for method, params in fake_hermes.calls if method == "file.attach"
    )
    prompt = next(
        params
        for method, params in fake_hermes.calls
        if method == "prompt.submit" and params["text"].startswith("总结附件")
    )
    assert attachment["session_id"] == prompt["session_id"] == fake_hermes.live_session_id
    assert attachment["name"] == "notes.txt"


def test_tts_rejects_voice_profile_outside_server_allowlist(settings, fake_hermes) -> None:
    restricted_settings = replace(
        settings,
        allowed_voice_profiles=("paimon",),
        noiz_cloud_first_profiles=(),
    )
    app = create_app(restricted_settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "语音测试"},
        )

        response = client.post(
            "/api/tts",
            headers={"Origin": "http://testserver"},
            json={"text": "未知角色", "voice_profile": "untrusted"},
        )

    assert response.status_code == 400
    assert "untrusted" in response.json()["detail"]


def test_tts_forwards_explicit_voice_preference(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "语音选路测试"},
        )
        synthesize = AsyncMock(
            return_value=VoiceResult(audio=b"voice", content_type="audio/wav")
        )
        client.app.state.paimon.voice.synthesize = synthesize

        response = client.post(
            "/api/tts",
            headers={"Origin": "http://testserver"},
            json={
                "text": "优先使用配对电脑",
                "voice_profile": "chiaki",
                "prefer_local": True,
            },
        )

    assert response.status_code == 200
    synthesize.assert_awaited_once_with(
        "优先使用配对电脑",
        voice_profile="chiaki",
        prefer_local=True,
    )


def test_model_switch_is_scoped_to_the_canonical_session(settings, fake_hermes) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "模型测试"},
        )
        ticket = client.post(
            "/api/ws-ticket", headers={"Origin": "http://testserver"}
        ).json()["ticket"]
        with client.websocket_connect(
            "/api/ws", headers={"Origin": "http://testserver"}
        ) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            websocket.receive_json()
            websocket.send_json(
                {"type": "model.options", "request_id": "models-1", "payload": {}}
            )
            options = websocket.receive_json()
            assert options["type"] == "model.options"
            assert options["payload"]["provider"] == "grok"
            assert options["payload"]["model"] == "grok-4.7"

            websocket.send_json(
                {
                    "type": "model.set",
                    "request_id": "model-1",
                    "payload": {"value": "grok-4.5 --provider grok"},
                }
            )
            changed = websocket.receive_json()
            assert changed["type"] == "model.changed"
            assert changed["session_id"] == fake_hermes.durable_session_id

    config_call = next(
        params for method, params in fake_hermes.calls if method == "config.set"
    )
    assert config_call["session_id"] == fake_hermes.live_session_id
    assert config_call["key"] == "model"


def test_two_clients_observe_private_and_canonical_scope_protocol(
    settings, fake_hermes
) -> None:
    app = create_app(settings, hermes_client=fake_hermes)
    with TestClient(app, base_url="http://testserver") as client:
        client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "会话协议测试"},
        )
        ticket_a = client.post(
            "/api/ws-ticket", headers={"Origin": "http://testserver"}
        ).json()["ticket"]
        ticket_b = client.post(
            "/api/ws-ticket", headers={"Origin": "http://testserver"}
        ).json()["ticket"]

        with (
            client.websocket_connect(
                "/api/ws", headers={"Origin": "http://testserver"}
            ) as websocket_a,
            client.websocket_connect(
                "/api/ws", headers={"Origin": "http://testserver"}
            ) as websocket_b,
        ):
            websocket_a.send_json({"type": "auth.ticket", "payload": {"ticket": ticket_a}})
            websocket_b.send_json({"type": "auth.ticket", "payload": {"ticket": ticket_b}})
            canonical_a = websocket_a.receive_json()
            canonical_b = websocket_b.receive_json()
            assert canonical_a["session_id"] == canonical_b["session_id"]
            assert canonical_a["payload"]["session_scope"] == "canonical"

            websocket_a.send_json(
                {
                    "type": "session.private.open",
                    "request_id": "private-new-1",
                    "payload": {"fresh": True},
                }
            )
            private_a = websocket_a.receive_json()
            assert private_a["type"] == "session.ready"
            assert private_a["request_id"] == "private-new-1"
            private_b = websocket_b.receive_json()
            assert private_a == private_b
            assert private_a["payload"]["session_scope"] == "private"
            assert private_a["payload"]["fresh"] is True
            private_id = private_a["session_id"]

            websocket_b.send_json(
                {
                    "type": "session.canonical.open",
                    "request_id": "canonical-1",
                    "payload": {},
                }
            )
            restored_b = websocket_b.receive_json()
            assert restored_b["type"] == "session.ready"
            assert restored_b["request_id"] == "canonical-1"
            restored_a = websocket_a.receive_json()
            assert restored_a == restored_b
            assert restored_a["session_id"] == canonical_a["session_id"]
            assert restored_a["payload"]["session_scope"] == "canonical"

            websocket_a.send_json(
                {"type": "session.private.open", "payload": {"fresh": False}}
            )
            resumed_a = websocket_a.receive_json()
            assert resumed_a["type"] == "session.ready"
            resumed_b = websocket_b.receive_json()
            assert resumed_a == resumed_b
            assert resumed_a["session_id"] == private_id
            assert resumed_a["payload"]["fresh"] is False

            websocket_b.send_json(
                {
                    "type": "session.private.delete",
                    "request_id": "private-delete-1",
                    "payload": {},
                }
            )
            deleted_b = websocket_b.receive_json()
            assert deleted_b["type"] == "session.ready"
            assert deleted_b["request_id"] == "private-delete-1"
            deleted_a = websocket_a.receive_json()
            assert deleted_a == deleted_b
            assert deleted_a["payload"]["session_scope"] == "canonical"
            assert deleted_a["payload"]["deleted_remotely"] is True

            websocket_a.send_json(
                {"type": "session.private.open", "payload": {"fresh": "false"}}
            )
            error = websocket_a.receive_json()
            assert error["type"] == "error"
            assert error["payload"]["message"] == "fresh must be a boolean"


def test_independent_conversations_are_device_isolated_and_skip_hermes(
    settings, fake_hermes
) -> None:
    private_settings = replace(
        settings,
        private_data_key=base64.urlsafe_b64encode(b"p" * 32).decode("ascii"),
        private_provider_base_url="https://provider.test/v1",
        private_provider_api_key="server-only",
        private_allowed_models=("grok-4.5", "grok-4.3"),
        private_default_model="grok-4.5",
    )
    provider = FakeIndependentProvider()
    app = create_app(
        private_settings,
        hermes_client=fake_hermes,
        independent_provider=provider,
    )
    with TestClient(app, base_url="http://testserver") as client:
        phone_pair = client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "phone"},
        )
        phone_pair.raise_for_status()
        phone_cookie = phone_pair.cookies.get("paimon_device")
        desktop_pair = client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "desktop"},
        )
        desktop_pair.raise_for_status()
        desktop_cookie = desktop_pair.cookies.get("paimon_device")
        phone_headers = {
            "Origin": "http://testserver",
            "Cookie": f"paimon_device={phone_cookie}",
        }
        desktop_headers = {
            "Origin": "http://testserver",
            "Cookie": f"paimon_device={desktop_cookie}",
        }

        created = client.post(
            "/api/private-conversations",
            headers=phone_headers,
            json={"title": "仅手机可见"},
        )
        assert created.status_code == 201
        conversation_id = created.json()["id"]
        assert client.get(
            "/api/private-conversations", headers=desktop_headers
        ).json() == []

        phone_ticket = client.post(
            "/api/ws-ticket", headers=phone_headers
        ).json()["ticket"]
        desktop_ticket = client.post(
            "/api/ws-ticket", headers=desktop_headers
        ).json()["ticket"]
        with (
            client.websocket_connect(
                "/api/ws", headers=phone_headers
            ) as phone_ws,
            client.websocket_connect(
                "/api/ws", headers=desktop_headers
            ) as desktop_ws,
        ):
            phone_ws.send_json({"type": "auth.ticket", "payload": {"ticket": phone_ticket}})
            desktop_ws.send_json({"type": "auth.ticket", "payload": {"ticket": desktop_ticket}})
            phone_ws.receive_json()
            desktop_ws.receive_json()
            hermes_prompt_count = sum(
                method == "prompt.submit" for method, _ in fake_hermes.calls
            )

            phone_ws.send_json(
                {
                    "type": "independent.session.open",
                    "request_id": "open-private",
                    "payload": {"conversation_id": conversation_id},
                }
            )
            ready = phone_ws.receive_json()
            assert ready["type"] == "independent.session.ready"
            assert ready["payload"]["conversation_id"] == conversation_id

            desktop_ws.send_json(
                {
                    "type": "independent.session.open",
                    "request_id": "cross-device",
                    "payload": {"conversation_id": conversation_id},
                }
            )
            denied = desktop_ws.receive_json()
            assert denied["type"] == "error"
            assert "does not exist" in denied["payload"]["message"]

            phone_ws.send_json(
                {
                    "type": "independent.prompt.submit",
                    "request_id": "private-message",
                    "payload": {
                        "conversation_id": conversation_id,
                        "text": "不进入 Hermes",
                        "persona_id": "chiaki",
                    },
                }
            )
            assert phone_ws.receive_json()["type"] == "independent.message.start"
            complete = phone_ws.receive_json()
            assert complete["type"] == "independent.message.complete"
            assert complete["payload"]["text"] == "设备隔离回复"
            assert complete["payload"]["user_id"]
            assert complete["payload"]["id"]
            assert "本轮以和泉千晶的身份回应" in provider.calls[-1]["messages"][0]["content"]
            assert (
                sum(method == "prompt.submit" for method, _ in fake_hermes.calls)
                == hermes_prompt_count
            )

            private_image = "data:image/jpeg;base64,PRIVATE_FRAME_BYTES"
            phone_ws.send_json(
                {
                    "type": "independent.vision.submit",
                    "request_id": "private-vision",
                    "payload": {
                        "conversation_id": conversation_id,
                        "text": "看看这个画面",
                        "image_data_url": private_image,
                        "persona_id": "rin-hsr",
                    },
                }
            )
            assert phone_ws.receive_json()["type"] == "independent.message.start"
            vision_complete = phone_ws.receive_json()
            assert vision_complete["type"] == "independent.message.complete"
            system = provider.calls[-1]["messages"][0]["content"]
            assert "本轮以远坂凛的身份回应" in system
            assert "和泉千晶" not in system
            content = provider.calls[-1]["messages"][-1]["content"]
            assert content == [
                {"type": "text", "text": "看看这个画面"},
                {"type": "image_url", "image_url": {"url": private_image}},
            ]
            phone_ws.send_json({
                "type": "independent.file.submit", "request_id": "private-document",
                "payload": {
                    "conversation_id": conversation_id,
                    "text": "看看附件", "persona_id": "big-fish",
                    "filename": "note.txt", "file_data_url": "data:text/plain;base64,aGVsbG8=",
                },
            })
            assert phone_ws.receive_json()["type"] == "independent.message.start"
            assert phone_ws.receive_json()["type"] == "independent.message.complete"
            messages = provider.calls[-1]["messages"]
            assert "本轮以大肥鱼的身份回应" in messages[0]["content"]
            assert "远坂凛" not in messages[0]["content"]
            assert "hello" in messages[-1]["content"]
            assert (
                sum(method == "prompt.submit" for method, _ in fake_hermes.calls)
                == hermes_prompt_count
            )

        deleted = client.delete(
            f"/api/private-conversations/{conversation_id}",
            headers=phone_headers,
        )
        assert deleted.status_code == 204
        assert client.get(
            "/api/private-conversations", headers=phone_headers
        ).json() == []
def test_independent_turn_can_be_interrupted_without_blocking_session_controls(
    settings, fake_hermes
) -> None:
    private_settings = replace(
        settings,
        private_data_key=base64.urlsafe_b64encode(b"i" * 32).decode("ascii"),
        private_provider_base_url="https://provider.test/v1",
        private_provider_api_key="server-only",
        private_allowed_models=("grok-4.5",),
        private_default_model="grok-4.5",
    )
    provider = InterruptibleIndependentProvider()
    app = create_app(
        private_settings,
        hermes_client=fake_hermes,
        independent_provider=provider,
    )
    with TestClient(app, base_url="http://testserver") as client:
        pair = client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "phone"},
        )
        pair.raise_for_status()
        cookie = pair.cookies.get("paimon_device")
        headers = {
            "Origin": "http://testserver",
            "Cookie": f"paimon_device={cookie}",
        }
        conversation = client.post(
            "/api/private-conversations",
            headers=headers,
            json={"title": "可中断会话"},
        ).json()
        ticket = client.post("/api/ws-ticket", headers=headers).json()["ticket"]

        with client.websocket_connect("/api/ws", headers=headers) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            websocket.receive_json()
            websocket.send_json(
                {
                    "type": "independent.prompt.submit",
                    "request_id": "stuck-private-turn",
                    "payload": {
                        "conversation_id": conversation["id"],
                        "text": "永不返回",
                    },
                }
            )
            assert websocket.receive_json()["type"] == "independent.message.start"

            websocket.send_json(
                {
                    "type": "independent.turn.interrupt",
                    "request_id": "interrupt-private-turn",
                    "payload": {"conversation_id": conversation["id"]},
                }
            )
            aborted = websocket.receive_json()
            assert aborted["type"] == "independent.turn.aborted"
            assert aborted["request_id"] == "interrupt-private-turn"
            assert aborted["payload"]["aborted"] == 1
            assert aborted["payload"]["target_request_ids"] == ["stuck-private-turn"]
            assert aborted["payload"]["user_message_ids"]["stuck-private-turn"]
            assert provider.cancelled.wait(timeout=1)

            websocket.send_json(
                {
                    "type": "independent.model.options",
                    "request_id": "after-interrupt",
                    "payload": {"conversation_id": conversation["id"]},
                }
            )
            assert websocket.receive_json()["type"] == "independent.model.options"


def test_independent_turn_timeout_cancels_upstream_and_releases_controls(
    settings, fake_hermes
) -> None:
    private_settings = replace(
        settings,
        private_data_key=base64.urlsafe_b64encode(b"t" * 32).decode("ascii"),
        private_provider_base_url="https://provider.test/v1",
        private_provider_api_key="server-only",
        private_allowed_models=("grok-4.5",),
        private_default_model="grok-4.5",
        turn_timeout_seconds=0.05,
    )
    provider = SlowIndependentProvider()
    app = create_app(
        private_settings,
        hermes_client=fake_hermes,
        independent_provider=provider,
    )
    with TestClient(app, base_url="http://testserver") as client:
        pair = client.post(
            "/api/pair",
            headers={"Origin": "http://testserver"},
            json={"code": settings.pairing_code, "device_name": "phone"},
        )
        pair.raise_for_status()
        headers = {
            "Origin": "http://testserver",
            "Cookie": f"paimon_device={pair.cookies.get('paimon_device')}",
        }
        conversation = client.post(
            "/api/private-conversations",
            headers=headers,
            json={"title": "超时回收"},
        ).json()
        ticket = client.post("/api/ws-ticket", headers=headers).json()["ticket"]
        with client.websocket_connect("/api/ws", headers=headers) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            websocket.receive_json()
            websocket.send_json(
                {
                    "type": "independent.prompt.submit",
                    "request_id": "timed-out-turn",
                    "payload": {
                        "conversation_id": conversation["id"],
                        "text": "等待超时",
                    },
                }
            )
            assert websocket.receive_json()["type"] == "independent.message.start"
            error = websocket.receive_json()
            assert error["type"] == "error"
            assert error["request_id"] == "timed-out-turn"
            assert error["payload"]["message"] == "私密会话请求超时，本回合已取消"
            assert error["payload"]["user_id"]
            assert provider.cancelled.wait(timeout=1)

            websocket.send_json(
                {
                    "type": "independent.model.options",
                    "request_id": "after-timeout",
                    "payload": {"conversation_id": conversation["id"]},
                }
            )
            assert websocket.receive_json()["type"] == "independent.model.options"
