from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
from dataclasses import replace

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from fastapi.testclient import TestClient

from paimon_gateway.app import create_app
from paimon_gateway.independent.storage import (
    MAX_PRIVATE_EXPORT_PACKAGE_CHARS,
    PRIVATE_EXPORT_AAD,
)


class FakeIndependentProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def list_models(self) -> set[str]:
        return {"grok-4.5", "grok-4.3"}

    async def complete(self, *, model: str, messages: list[dict], max_tokens: int) -> str:
        self.calls += 1
        return "provider reply"

    async def close(self) -> None:
        return None


def _private_settings(settings):
    return replace(
        settings,
        private_data_key=base64.urlsafe_b64encode(b"l" * 32).decode("ascii"),
        private_provider_base_url="https://provider.test/v1",
        private_provider_api_key="server-only",
        private_allowed_models=("grok-4.5", "grok-4.3"),
        private_default_model="grok-4.5",
    )


def _pair(client: TestClient, pairing_code: str, name: str) -> tuple[dict[str, str], int]:
    response = client.post(
        "/api/pair",
        headers={"Origin": "http://testserver"},
        json={"code": pairing_code, "device_name": name},
    )
    response.raise_for_status()
    cookie = response.cookies["paimon_device"]
    return (
        {
            "Origin": "http://testserver",
            "Cookie": f"paimon_device={cookie}",
        },
        response.json()["device_id"],
    )


def _create_conversation(
    client: TestClient, headers: dict[str, str], title: str
) -> dict:
    response = client.post(
        "/api/private-conversations",
        headers=headers,
        json={"title": title},
    )
    response.raise_for_status()
    return response.json()


def test_rename_requires_owner_and_encrypts_title(settings, fake_hermes) -> None:
    resolved = _private_settings(settings)
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        owner_headers, _ = _pair(client, settings.pairing_code, "owner")
        other_headers, _ = _pair(client, settings.pairing_code, "other")
        conversation = _create_conversation(client, owner_headers, "旧标题")
        path = f"/api/private-conversations/{conversation['id']}"

        denied = client.patch(path, headers=other_headers, json={"title": "越权标题"})
        assert denied.status_code == 404

        renamed = client.patch(path, headers=owner_headers, json={"title": "新的私密标题"})
        assert renamed.status_code == 200
        assert renamed.json()["title"] == "新的私密标题"
        listed = client.get("/api/private-conversations", headers=owner_headers)
        assert listed.json()[0]["title"] == "新的私密标题"

        with sqlite3.connect(resolved.database_path) as connection:
            row = connection.execute(
                "SELECT title_cipher, typeof(title_cipher) FROM private_conversations WHERE id = ?",
                (conversation["id"],),
            ).fetchone()
        assert row is not None
        assert row[1] == "blob"
        assert "新的私密标题".encode() not in bytes(row[0])


def test_delete_message_requires_owner_and_physically_removes_it_from_refresh(
    settings, fake_hermes
) -> None:
    resolved = _private_settings(settings)
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        owner_headers, owner_id = _pair(client, settings.pairing_code, "owner")
        other_headers, _ = _pair(client, settings.pairing_code, "other")
        conversation = _create_conversation(client, owner_headers, "删除消息")
        message = app.state.paimon.private_store.append_message(
            device_id=owner_id,
            conversation_id=conversation["id"],
            role="user",
            text="刷新后必须消失",
        )
        path = (
            f"/api/private-conversations/{conversation['id']}/messages/{message.id}"
        )

        denied = client.delete(path, headers=other_headers)
        assert denied.status_code == 404
        deleted = client.delete(path, headers=owner_headers)
        assert deleted.status_code == 204
        assert app.state.paimon.independent.list_messages(owner_id, conversation["id"]) == []

        ticket = client.post("/api/ws-ticket", headers=owner_headers).json()["ticket"]
        with client.websocket_connect("/api/ws", headers=owner_headers) as websocket:
            websocket.send_json({"type": "auth.ticket", "payload": {"ticket": ticket}})
            websocket.receive_json()
            websocket.send_json(
                {
                    "type": "independent.session.open",
                    "request_id": "refresh-after-delete",
                    "payload": {"conversation_id": conversation["id"]},
                }
            )
            refreshed = websocket.receive_json()
        assert refreshed["payload"]["history"] == {"count": 0, "messages": []}

        with sqlite3.connect(resolved.database_path) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM private_messages WHERE id = ?", (message.id,)
            ).fetchone()[0]
        assert count == 0


@pytest.mark.parametrize("deleted_role", ["user", "assistant"])
def test_delete_completed_turn_message_keeps_request_id_fail_closed(
    settings, fake_hermes, deleted_role: str
) -> None:
    resolved = _private_settings(settings)
    provider = FakeIndependentProvider()
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=provider,
    )
    with TestClient(app, base_url="http://testserver") as client:
        headers, device_id = _pair(client, settings.pairing_code, "owner")
        conversation = _create_conversation(client, headers, "删除已完成回合")
        reply = asyncio.run(
            app.state.paimon.independent.submit_prompt(
                device_id=device_id,
                conversation_id=conversation["id"],
                text="只允许提交一次",
                request_id="completed-turn-delete",
            )
        )
        message_id = (
            reply.user_message_id if deleted_role == "user" else reply.message_id
        )

        deleted = client.delete(
            f"/api/private-conversations/{conversation['id']}/messages/{message_id}",
            headers=headers,
        )
        assert deleted.status_code == 204
        assert message_id not in {
            message.id
            for message in app.state.paimon.independent.list_messages(
                device_id, conversation["id"]
            )
        }

        with sqlite3.connect(resolved.database_path) as connection:
            ledger = connection.execute(
                """
                SELECT state, user_message_id, assistant_message_id
                FROM private_request_results
                WHERE device_id = ? AND request_id = ?
                """,
                (device_id, "completed-turn-delete"),
            ).fetchone()
        assert ledger is not None
        assert ledger[0] == "completed"
        assert ledger[1 if deleted_role == "user" else 2] is None

        if deleted_role == "assistant":
            with pytest.raises(ValueError, match="cannot be retried"):
                asyncio.run(
                    app.state.paimon.independent.submit_prompt(
                        device_id=device_id,
                        conversation_id=conversation["id"],
                        text="重复请求不得再次提交",
                        request_id="completed-turn-delete",
                    )
                )
        else:
            replay = asyncio.run(
                app.state.paimon.independent.submit_prompt(
                    device_id=device_id,
                    conversation_id=conversation["id"],
                    text="重复请求不得再次提交",
                    request_id="completed-turn-delete",
                )
            )
            assert replay.message_id == reply.message_id
        assert provider.calls == 1


def test_export_is_versioned_authenticated_ciphertext_without_plaintext(
    settings, fake_hermes
) -> None:
    resolved = _private_settings(settings)
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        owner_headers, owner_id = _pair(client, settings.pairing_code, "owner")
        other_headers, _ = _pair(client, settings.pairing_code, "other")
        conversation = _create_conversation(client, owner_headers, "绝不能明文导出")
        app.state.paimon.private_store.update_model(
            owner_id, conversation["id"], "grok-4.3"
        )
        message = app.state.paimon.private_store.append_message(
            device_id=owner_id,
            conversation_id=conversation["id"],
            role="user",
            text="导出密文中的秘密消息",
        )
        path = f"/api/private-conversations/{conversation['id']}/export"

        denied = client.post(path, headers=other_headers)
        assert denied.status_code == 404
        exported = client.post(path, headers=owner_headers)
        assert exported.status_code == 200
        assert set(exported.json()) == {"version", "package"}
        assert exported.json()["version"] == 1
        serialized = json.dumps(exported.json(), ensure_ascii=False)
        assert "绝不能明文导出" not in serialized
        assert "导出密文中的秘密消息" not in serialized
        assert "grok-4.3" not in serialized

        raw_package = base64.b64decode(
            exported.json()["package"].encode("ascii"),
            altchars=b"-_",
            validate=True,
        )
        for secret in (
            "绝不能明文导出",
            conversation["system_prompt"],
            "导出密文中的秘密消息",
        ):
            assert secret.encode("utf-8") not in raw_package

        plaintext = AESGCM(b"l" * 32).decrypt(
            raw_package[:12], raw_package[12:], PRIVATE_EXPORT_AAD
        )
        assert json.loads(plaintext) == {
            "version": 1,
            "conversation": {
                "title": "绝不能明文导出",
                "model": "grok-4.3",
                "system_prompt": conversation["system_prompt"],
            },
            "messages": [
                {
                    "role": "user",
                    "text": "导出密文中的秘密消息",
                    "created_at": message.created_at,
                }
            ],
        }


def test_compacted_conversation_keeps_its_summary_after_encrypted_transfer(
    settings, fake_hermes
) -> None:
    app = create_app(
        _private_settings(settings), hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        source_headers, source_id = _pair(client, settings.pairing_code, "source")
        target_headers, target_id = _pair(client, settings.pairing_code, "target")
        source = _create_conversation(client, source_headers, "聊天搬家")["id"]
        store = app.state.paimon.private_store
        detail = "我给小猫起名叫小橘。"
        first = store.append_message(
            device_id=source_id, conversation_id=source, role="user", text=detail,
        )
        store.replace_context_with_summary(
            device_id=source_id, conversation_id=source,
            summary_text=detail, covered_message_ids=[first.id],
        )
        exported = client.post(
            f"/api/private-conversations/{source}/export", headers=source_headers
        )
        exported.raise_for_status()
        assert detail.encode() not in base64.urlsafe_b64decode(exported.json()["package"])
        imported = client.post(
            "/api/private-conversations/import", headers=target_headers, json=exported.json(),
        )
        imported.raise_for_status()
        restored = imported.json()["id"]
        assert store.get_context_summary(target_id, restored).text == detail
        assert store.get_context_summary(source_id, restored) is None
        assert store.list_messages(target_id, restored) == []
        deleted = client.delete(f"/api/private-conversations/{restored}", headers=target_headers)
        assert deleted.status_code == 204
        assert store.get_context_summary(target_id, restored) is None


def test_import_restores_to_current_device_with_new_ids(settings, fake_hermes) -> None:
    resolved = _private_settings(settings)
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        source_headers, source_id = _pair(client, settings.pairing_code, "source")
        target_headers, target_id = _pair(client, settings.pairing_code, "target")
        source = _create_conversation(client, source_headers, "跨设备恢复")
        app.state.paimon.private_store.update_model(source_id, source["id"], "grok-4.3")
        source_messages = [
            app.state.paimon.private_store.append_message(
                device_id=source_id,
                conversation_id=source["id"],
                role=role,
                text=text,
            )
            for role, text in (("user", "原始问题"), ("assistant", "原始回答"))
        ]
        exported = client.post(
            f"/api/private-conversations/{source['id']}/export",
            headers=source_headers,
        ).json()

        imported_response = client.post(
            "/api/private-conversations/import",
            headers=target_headers,
            json=exported,
        )
        assert imported_response.status_code == 201
        imported = imported_response.json()
        assert imported["id"] != source["id"]
        assert imported["title"] == "跨设备恢复"
        assert imported["model"] == "grok-4.3"
        assert app.state.paimon.independent.get_conversation(target_id, source["id"]) is None
        assert app.state.paimon.independent.get_conversation(source_id, imported["id"]) is None

        restored_messages = app.state.paimon.independent.list_messages(
            target_id, imported["id"]
        )
        assert [message.id for message in restored_messages] != [
            message.id for message in source_messages
        ]
        assert [(message.role, message.text) for message in restored_messages] == [
            ("user", "原始问题"),
            ("assistant", "原始回答"),
        ]


def test_near_limit_successful_export_is_accepted_by_import_api(
    settings, fake_hermes
) -> None:
    resolved = _private_settings(settings)
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        source_headers, source_id = _pair(client, settings.pairing_code, "source")
        target_headers, target_id = _pair(client, settings.pairing_code, "target")
        source = _create_conversation(client, source_headers, "近上限导出")
        large_message = "近上限秘密-" + ("x" * 1_470_000)
        app.state.paimon.private_store.append_message(
            device_id=source_id,
            conversation_id=source["id"],
            role="user",
            text=large_message,
        )

        exported = client.post(
            f"/api/private-conversations/{source['id']}/export",
            headers=source_headers,
        )
        assert exported.status_code == 200
        export_package = exported.json()["package"]
        assert len(export_package) > MAX_PRIVATE_EXPORT_PACKAGE_CHARS * 0.97
        assert len(export_package) <= MAX_PRIVATE_EXPORT_PACKAGE_CHARS

        imported = client.post(
            "/api/private-conversations/import",
            headers=target_headers,
            json=exported.json(),
        )
        assert imported.status_code == 201
        restored = app.state.paimon.independent.list_messages(
            target_id, imported.json()["id"]
        )
        assert [(message.role, message.text) for message in restored] == [
            ("user", large_message)
        ]


def test_export_rejects_package_over_import_limit(settings, fake_hermes) -> None:
    resolved = _private_settings(settings)
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        headers, device_id = _pair(client, settings.pairing_code, "owner")
        conversation = _create_conversation(client, headers, "超限导出")
        app.state.paimon.private_store.append_message(
            device_id=device_id,
            conversation_id=conversation["id"],
            role="user",
            text="x" * 1_510_000,
        )

        exported = client.post(
            f"/api/private-conversations/{conversation['id']}/export",
            headers=headers,
        )
        assert exported.status_code == 413
        assert exported.json() == {
            "detail": (
                "Private conversation export exceeds the "
                f"{MAX_PRIVATE_EXPORT_PACKAGE_CHARS}-character package limit"
            )
        }


def test_tampered_import_fails_closed_without_partial_conversation(
    settings, fake_hermes
) -> None:
    resolved = _private_settings(settings)
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        owner_headers, owner_id = _pair(client, settings.pairing_code, "owner")
        conversation = _create_conversation(client, owner_headers, "防篡改")
        exported = client.post(
            f"/api/private-conversations/{conversation['id']}/export",
            headers=owner_headers,
        ).json()
        original_count = len(app.state.paimon.independent.list_conversations(owner_id))
        tampered = list(exported["package"])
        tampered[20] = "A" if tampered[20] != "A" else "B"
        exported["package"] = "".join(tampered)

        imported = client.post(
            "/api/private-conversations/import",
            headers=owner_headers,
            json=exported,
        )
        assert imported.status_code == 400
        assert len(app.state.paimon.independent.list_conversations(owner_id)) == original_count


def test_import_message_insert_failure_rolls_back_conversation_and_messages(
    settings, fake_hermes
) -> None:
    resolved = _private_settings(settings)
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(
        app,
        base_url="http://testserver",
        raise_server_exceptions=False,
    ) as client:
        source_headers, source_id = _pair(client, settings.pairing_code, "source")
        target_headers, target_id = _pair(client, settings.pairing_code, "target")
        source = _create_conversation(client, source_headers, "事务回滚")
        app.state.paimon.private_store.append_message(
            device_id=source_id,
            conversation_id=source["id"],
            role="user",
            text="消息插入必须失败",
        )
        exported = client.post(
            f"/api/private-conversations/{source['id']}/export",
            headers=source_headers,
        ).json()

        with sqlite3.connect(resolved.database_path) as connection:
            before_counts = connection.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM private_conversations),
                    (SELECT COUNT(*) FROM private_messages)
                """
            ).fetchone()
            connection.execute(
                """
                CREATE TRIGGER fail_import_message
                BEFORE INSERT ON private_messages
                BEGIN
                    SELECT RAISE(ABORT, 'simulated message insert failure');
                END
                """
            )

        failed = client.post(
            "/api/private-conversations/import",
            headers=target_headers,
            json=exported,
        )
        assert failed.status_code == 500

        with sqlite3.connect(resolved.database_path) as connection:
            after_counts = connection.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM private_conversations),
                    (SELECT COUNT(*) FROM private_messages)
                """
            ).fetchone()
        assert after_counts == before_counts
        assert app.state.paimon.independent.list_conversations(target_id) == []


def test_lifecycle_request_sizes_are_bounded_by_pydantic(settings, fake_hermes) -> None:
    resolved = _private_settings(settings)
    app = create_app(
        resolved,
        hermes_client=fake_hermes,
        independent_provider=FakeIndependentProvider(),
    )
    with TestClient(app, base_url="http://testserver") as client:
        headers, _ = _pair(client, settings.pairing_code, "owner")
        conversation = _create_conversation(client, headers, "大小限制")

        oversized_title = client.patch(
            f"/api/private-conversations/{conversation['id']}",
            headers=headers,
            json={"title": "x" * 121},
        )
        assert oversized_title.status_code == 422
        oversized_package = client.post(
            "/api/private-conversations/import",
            headers=headers,
            json={
                "version": 1,
                "package": "x" * (MAX_PRIVATE_EXPORT_PACKAGE_CHARS + 1),
            },
        )
        assert oversized_package.status_code == 422
