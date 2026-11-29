from __future__ import annotations

import asyncio

import pytest

from paimon_gateway.hermes.client import HermesRPCError
from paimon_gateway.hermes.session_hub import SessionHub
from paimon_gateway.storage import Storage


async def test_two_clients_share_one_canonical_session(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = SessionHub(
        client=fake_hermes,
        storage=storage,
        source="paimon",
        cwd="/opt/data",
        max_pending_prompts=8,
        turn_timeout_seconds=5,
    )
    client_a: list[dict] = []
    client_b: list[dict] = []

    async def sink_a(frame):
        client_a.append(frame)

    async def sink_b(frame):
        client_b.append(frame)

    hub.add_client(sink_a)
    hub.add_client(sink_b)
    await hub.start()
    try:
        ready = await hub.open_session()
        assert ready["payload"]["hermes_session_id"] == fake_hermes.durable_session_id
        creation = next(
            params for method, params in fake_hermes.calls if method == "session.create"
        )
        assert (creation["model"], creation["provider"]) == ("grok-4.7", "grok")
        accepted = await hub.submit_prompt(
            text="记住校验词 A7K9", request_id="req-1", device_id=1
        )
        assert accepted["type"] == "prompt.accepted"
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=5)

        complete_a = [f for f in client_a if f["type"] == "message.complete"]
        complete_b = [f for f in client_b if f["type"] == "message.complete"]
        assert complete_a[-1] == complete_b[-1]
        assert complete_a[-1]["session_id"] == fake_hermes.durable_session_id
        assert sum(method == "session.create" for method, _ in fake_hermes.calls) == 1
    finally:
        await hub.close()
        storage.close()


async def test_sensitive_requests_are_denied_without_forwarding_secret(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = SessionHub(
        client=fake_hermes,
        storage=storage,
        source="paimon",
        cwd="/opt/data",
        max_pending_prompts=8,
        turn_timeout_seconds=5,
    )
    frames: list[dict] = []

    async def sink(frame):
        frames.append(frame)

    hub.add_client(sink)
    await hub.start()
    try:
        await hub.open_session()
        await fake_hermes.emit("secret.request", {"request_id": "secret-1"})
        await asyncio.sleep(0)
        assert frames[-1]["type"] == "security.blocked"
        secret_calls = [
            params
            for method, params in fake_hermes.calls
            if method == "secret.respond"
        ]
        assert secret_calls[-1]["value"] == ""
    finally:
        await hub.close()
        storage.close()


async def test_camera_image_is_attached_immediately_before_its_prompt(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = SessionHub(
        client=fake_hermes,
        storage=storage,
        source="paimon",
        cwd="/opt/data",
        max_pending_prompts=8,
        turn_timeout_seconds=5,
    )
    client_frames: list[dict] = []

    async def sink(frame):
        client_frames.append(frame)

    hub.add_client(sink)
    await hub.start()
    try:
        await hub.submit_prompt(
            text="看看镜头里有什么",
            request_id="vision-1",
            device_id=1,
            image_data_url="data:image/jpeg;base64,AA==",
            image_filename="paimon-camera.jpg",
        )
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=5)
        methods = [method for method, _ in fake_hermes.calls]
        attach_index = methods.index("image.attach_bytes")
        prompt_index = methods.index("prompt.submit")
        assert attach_index + 1 == prompt_index
        assert fake_hermes.calls[attach_index][1]["session_id"] == fake_hermes.live_session_id
        assert fake_hermes.calls[prompt_index][1]["session_id"] == fake_hermes.live_session_id
        detach_index = methods.index("image.detach")
        assert prompt_index < detach_index
        complete = next(frame for frame in client_frames if frame["type"] == "message.complete")
        assert complete["request_id"] == "vision-1"
    finally:
        await hub.close()
        storage.close()


async def test_failed_vision_prompt_detaches_image_before_next_turn(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    original_request = fake_hermes.request

    async def fail_prompt(method, params):
        if method == "prompt.submit":
            fake_hermes.calls.append((method, params))
            raise RuntimeError("model busy")
        return await original_request(method, params)

    fake_hermes.request = fail_prompt
    hub = SessionHub(
        client=fake_hermes,
        storage=storage,
        source="paimon",
        cwd="/opt/data",
        max_pending_prompts=8,
        turn_timeout_seconds=5,
    )
    await hub.start()
    try:
        with pytest.raises(RuntimeError, match="model busy"):
            await hub.submit_prompt(
                text="失败的视觉请求",
                request_id="vision-fail",
                device_id=1,
                image_data_url="data:image/jpeg;base64,AA==",
            )
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=5)
        methods = [method for method, _ in fake_hermes.calls]
        assert methods[-3:] == ["image.attach_bytes", "prompt.submit", "image.detach"]
    finally:
        await hub.close()
        storage.close()


async def test_missing_live_session_is_resumed_and_prompt_retried_once(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    original_request = fake_hermes.request
    failed_once = False

    async def stale_then_recover(method, params):
        nonlocal failed_once
        if method == "prompt.submit" and not failed_once:
            failed_once = True
            fake_hermes.calls.append((method, params))
            raise HermesRPCError(4001, "session not found")
        if method == "session.resume":
            fake_hermes.calls.append((method, params))
            fake_hermes.live_session_id = "live-recovered"
            return {"session_id": fake_hermes.live_session_id, "resumed": params["session_id"]}
        return await original_request(method, params)

    fake_hermes.request = stale_then_recover
    hub = SessionHub(
        client=fake_hermes,
        storage=storage,
        source="paimon",
        cwd="/opt/data",
        max_pending_prompts=8,
        turn_timeout_seconds=5,
    )
    await hub.start()
    try:
        accepted = await hub.submit_prompt(
            text="恢复后继续", request_id="recover-1", device_id=1
        )
        assert accepted["type"] == "prompt.accepted"
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=5)
        prompt_sessions = [
            params["session_id"]
            for method, params in fake_hermes.calls
            if method == "prompt.submit"
        ]
        assert prompt_sessions == ["live-1234", "live-recovered"]
    finally:
        await hub.close()
        storage.close()


async def test_missing_live_session_recovers_history_and_model_control(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    original_request = fake_hermes.request
    failures = {"session.history": True, "config.set": True}
    resume_count = 0

    async def stale_then_recover(method, params):
        nonlocal resume_count
        if failures.get(method):
            failures[method] = False
            fake_hermes.calls.append((method, params))
            raise HermesRPCError(4001, "session not found")
        if method == "session.resume":
            resume_count += 1
            fake_hermes.calls.append((method, params))
            fake_hermes.live_session_id = f"live-recovered-{resume_count}"
            return {
                "session_id": fake_hermes.live_session_id,
                "resumed": params["session_id"],
            }
        return await original_request(method, params)

    fake_hermes.request = stale_then_recover
    hub = SessionHub(
        client=fake_hermes,
        storage=storage,
        source="paimon",
        cwd="/opt/data",
        max_pending_prompts=8,
        turn_timeout_seconds=5,
    )
    await hub.start()
    try:
        ready = await hub.open_session()
        assert ready["type"] == "session.ready"
        assert ready["payload"]["history"]["count"] == 0

        changed = await hub.set_model("grok-4.5 --provider grok")
        assert changed["value"] == "grok-4.5 --provider grok"
        assert any(
            method == "config.set"
            and params["value"] == "grok-4.5 --provider grok --session"
            for method, params in fake_hermes.calls
        )

        history_sessions = [
            params["session_id"]
            for method, params in fake_hermes.calls
            if method == "session.history"
        ]
        model_sessions = [
            params["session_id"]
            for method, params in fake_hermes.calls
            if method == "config.set"
        ]
        assert history_sessions == ["live-1234", "live-recovered-1"]
        assert model_sessions == ["live-recovered-1", "live-recovered-2"]
    finally:
        await hub.close()
        storage.close()


async def test_model_inventory_is_instant_and_tracks_successful_selection(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = SessionHub(
        client=fake_hermes,
        storage=storage,
        source="paimon",
        cwd="/opt/data",
        max_pending_prompts=8,
        turn_timeout_seconds=5,
    )
    await hub.start()
    try:
        initial = await hub.model_options()
        assert initial["model"] == "grok-4.7"
        assert initial["provider"] == "grok"
        assert initial["providers"] == [
            {
                "slug": "grok",
                "name": "Grok",
                "authenticated": True,
                    "models": [
                        "grok-4.7",
                        "grok-4.5",
                        "grok-4.3",
                        "grok-build-0.1",
                        "grok-composer-2.5-fast",
                ],
            },
            {
                "slug": "gpt",
                "name": "GPT",
                "authenticated": True,
                "models": ["gpt-5.5", "gpt-5.6", "gpt-5.6-sol"],
            },
        ]
        assert not any(method == "model.options" for method, _ in fake_hermes.calls)

        await hub.set_model("grok-4.3 --provider grok")
        updated = await hub.model_options()
        assert updated["model"] == "grok-4.3"
        assert updated["provider"] == "grok"
        assert updated["source"] == "gateway-cache"
    finally:
        await hub.close()
        storage.close()


def make_hub(storage, fake_hermes, *, timeout=5) -> SessionHub:
    return SessionHub(
        client=fake_hermes,
        storage=storage,
        source="paimon",
        cwd="/opt/data",
        max_pending_prompts=8,
        turn_timeout_seconds=timeout,
    )


@pytest.mark.parametrize("scope", ["canonical", "private"])
async def test_resumed_grok_selection_upgrades_only_its_own_session(
    tmp_path, fake_hermes, scope
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    storage.set_setting(SessionHub.SETTING_KEY, "stored-canonical")
    storage.set_setting(SessionHub.PRIVATE_SETTING_KEY, "stored-private")
    storage.set_setting(SessionHub.ACTIVE_SCOPE_SETTING_KEY, scope)
    active_key, other_key = SessionHub.MODEL_SETTING_KEY, SessionHub.PRIVATE_MODEL_SETTING_KEY
    if scope == "private":
        active_key, other_key = other_key, active_key
    storage.set_setting(active_key, "grok-4.6 --provider grok")
    storage.set_setting(other_key, "gpt-5.6-sol --provider gpt")
    hub = make_hub(storage, fake_hermes)
    await hub.start()
    try:
        await hub.open_session()
        assert (await hub.model_options())["selection"] == "grok-4.7 --provider grok"
        await hub.submit_prompt(text="hello", device_id=3, request_id="after-upgrade")
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=5)
        calls = [method for method, _ in fake_hermes.calls]
        config_index = calls.index("config.set")
        assert calls.index("session.resume") < config_index < calls.index("prompt.submit")
        _, params = fake_hermes.calls[config_index]
        assert params["session_id"] == fake_hermes.live_session_id
        assert params["value"] == "grok-4.7 --provider grok --session"
        assert storage.get_setting(active_key) == "grok-4.7 --provider grok"
        assert storage.get_setting(other_key) == "gpt-5.6-sol --provider gpt"
    finally:
        await hub.close()
        storage.close()


async def test_duplicate_request_id_is_accepted_without_a_second_prompt(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    frames: list[dict] = []

    async def sink(frame):
        frames.append(frame)

    hub.add_client(sink)
    await hub.start()
    try:
        first, retry = await asyncio.gather(
            hub.submit_prompt(text="只处理一次", request_id="same-1", device_id=1),
            hub.submit_prompt(text="只处理一次", request_id="same-1", device_id=1),
        )
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=1)
        later_retry = await hub.submit_prompt(
            text="只处理一次", request_id="same-1", device_id=1
        )

        assert first == retry == later_retry
        assert sum(method == "prompt.submit" for method, _ in fake_hermes.calls) == 1
        assert sum(frame["type"] == "prompt.queued" for frame in frames) == 1
        assert sum(frame["type"] == "prompt.accepted" for frame in frames) == 1
    finally:
        await hub.close()
        storage.close()


async def test_duplicate_complete_is_not_broadcast_and_identical_deltas_are_kept(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    frames: list[dict] = []
    original_request = fake_hermes.request
    turn_started = asyncio.Event()

    async def keep_turn_active(method, params):
        if method == "prompt.submit":
            fake_hermes.calls.append((method, params))
            turn_started.set()
            return {"status": "streaming"}
        return await original_request(method, params)

    async def sink(frame):
        frames.append(frame)

    fake_hermes.request = keep_turn_active
    hub.add_client(sink)
    await hub.start()
    try:
        submit = asyncio.create_task(
            hub.submit_prompt(text="等待手工事件", request_id="events-1", device_id=1)
        )
        await asyncio.wait_for(turn_started.wait(), timeout=1)
        await submit

        repeated_delta = {"text": "正常重复"}
        complete = {"text": "最终回答", "status": "complete"}
        await fake_hermes.emit("message.delta", repeated_delta)
        await fake_hermes.emit("message.delta", repeated_delta)
        await fake_hermes.emit("message.complete", complete)
        await fake_hermes.emit("message.complete", complete)
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=1)

        assert sum(frame["type"] == "message.delta" for frame in frames) == 2
        assert sum(frame["type"] == "message.complete" for frame in frames) == 1
    finally:
        await hub.close()
        storage.close()


async def test_timeout_finishes_client_turn_and_next_prompt_can_run(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes, timeout=0.01)
    frames: list[dict] = []
    original_request = fake_hermes.request
    prompt_count = 0

    async def hang_first_prompt(method, params):
        nonlocal prompt_count
        if method == "prompt.submit":
            prompt_count += 1
            if prompt_count == 1:
                fake_hermes.calls.append((method, params))
                return {"status": "streaming"}
        if method == "session.interrupt":
            fake_hermes.calls.append((method, params))
            return {"status": "interrupted"}
        return await original_request(method, params)

    async def sink(frame):
        frames.append(frame)

    fake_hermes.request = hang_first_prompt
    hub.add_client(sink)
    await hub.start()
    try:
        await hub.submit_prompt(text="会超时", request_id="timeout-1", device_id=1)
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=1)

        timeout_frames = [
            frame for frame in frames if frame.get("request_id") == "timeout-1"
        ]
        assert any(frame["type"] == "error" for frame in timeout_frames)
        terminal = next(
            frame for frame in timeout_frames if frame["type"] == "message.complete"
        )
        assert terminal["payload"] == {"text": "", "status": "timeout"}
        assert hub._turn_done is None
        assert hub._active_request_id is None

        await hub.submit_prompt(text="下一轮正常", request_id="after-timeout", device_id=1)
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=1)
        assert any(
            frame["type"] == "message.complete"
            and frame.get("request_id") == "after-timeout"
            for frame in frames
        )
    finally:
        await hub.close()
        storage.close()


@pytest.mark.parametrize(
    ("repeated_text", "repeat_count"),
    [
        ("这是一个足够长且连续三次完全相同的异常输出消息块。", 3),
        ("这是中等长度的重复消息块", 5),
        ("好的。", 6),
    ],
)
async def test_repetition_threshold_depends_on_message_block_length(
    tmp_path, fake_hermes, repeated_text, repeat_count
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    frames: list[dict] = []
    original_request = fake_hermes.request

    async def keep_turn_active(method, params):
        if method == "prompt.submit":
            fake_hermes.calls.append((method, params))
            return {"status": "streaming"}
        return await original_request(method, params)

    async def sink(frame):
        frames.append(frame)

    fake_hermes.request = keep_turn_active
    hub.add_client(sink)
    await hub.start()
    try:
        await hub.submit_prompt(text="检测复读", request_id="repeat-1", device_id=1)
        repeated = {"text": repeated_text}
        for _ in range(repeat_count - 1):
            await fake_hermes.emit("message.delta", repeated)
        assert not any(
            frame["type"] == "error" and "连续复读" in frame["payload"]["message"]
            for frame in frames
        )
        await fake_hermes.emit("message.delta", repeated)
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=1)

        assert sum(frame["type"] == "message.delta" for frame in frames) == repeat_count - 1
        assert any(
            frame["type"] == "error" and "连续复读" in frame["payload"]["message"]
            for frame in frames
        )
        assert sum(method == "session.interrupt" for method, _ in fake_hermes.calls) == 1
    finally:
        await hub.close()
        storage.close()


async def test_private_create_preserves_canonical_and_broadcasts_default_model(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    client_a: list[dict] = []
    client_b: list[dict] = []

    async def sink_a(frame):
        client_a.append(frame)

    async def sink_b(frame):
        client_b.append(frame)

    hub.add_client(sink_a)
    hub.add_client(sink_b)
    await hub.start()
    try:
        canonical = await hub.open_session()
        canonical_id = canonical["session_id"]

        created = await hub.open_private_session()

        assert hub.durable_session_id == canonical_id
        assert hub.active_scope == "private"
        assert created["type"] == "session.ready"
        assert created["session_id"] != canonical_id
        assert created["payload"]["session_scope"] == "private"
        assert created["payload"]["fresh"] is True
        assert created["payload"]["model"] == "gpt-5.6-sol --provider gpt"
        assert client_a[-1] == client_b[-1] == created
        private_create = [
            params for method, params in fake_hermes.calls if method == "session.create"
        ][-1]
        assert private_create["source"] == "paimon"
        assert private_create["cwd"] == "/opt/data"
        assert private_create["close_on_disconnect"] is False
        assert private_create["model"] == "gpt-5.6-sol"
        assert private_create["provider"] == "gpt"
        assert not any(
            method == "config.set"
            and params.get("session_id", "").startswith("live-private-")
            for method, params in fake_hermes.calls
        )
    finally:
        await hub.close()
        storage.close()


async def test_private_create_uses_the_stored_private_model_selection(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    selection = "glm-5.2 --provider ark-glm"
    storage.set_setting(SessionHub.PRIVATE_MODEL_SETTING_KEY, selection)
    hub = make_hub(storage, fake_hermes)
    await hub.start()
    try:
        await hub.open_session()

        created = await hub.open_private_session()

        private_create = [
            params for method, params in fake_hermes.calls if method == "session.create"
        ][-1]
        assert private_create["model"] == "glm-5.2"
        assert private_create["provider"] == "ark-glm"
        assert created["payload"]["model"] == selection
        assert storage.get_setting(SessionHub.PRIVATE_MODEL_SETTING_KEY) == selection
    finally:
        await hub.close()
        storage.close()


async def test_canonical_model_selection_does_not_change_private_default(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    storage.set_setting(
        SessionHub.MODEL_SETTING_KEY,
        "glm-5.2 --provider ark-glm",
    )
    hub = make_hub(storage, fake_hermes)
    await hub.start()
    try:
        await hub.open_session()

        created = await hub.open_private_session()

        private_create = [
            params for method, params in fake_hermes.calls if method == "session.create"
        ][-1]
        assert private_create["model"] == "gpt-5.6-sol"
        assert private_create["provider"] == "gpt"
        assert created["payload"]["model"] == SessionHub.DEFAULT_MODEL_SELECTION
    finally:
        await hub.close()
        storage.close()


async def test_private_scope_is_restored_after_gateway_reconnect(
    tmp_path, fake_hermes
) -> None:
    database = tmp_path / "state.sqlite"
    storage = Storage(database)
    hub = make_hub(storage, fake_hermes)
    await hub.start()
    await hub.open_session()
    created = await hub.open_private_session()
    private_id = created["session_id"]
    canonical_id = hub.durable_session_id
    await hub.close()
    storage.close()

    reconnect_storage = Storage(database)
    reconnect = make_hub(reconnect_storage, fake_hermes)
    await reconnect.start()
    try:
        ready = await reconnect.open_session()
        assert reconnect.active_scope == "private"
        assert reconnect.durable_session_id == canonical_id
        assert ready["session_id"] == private_id
        assert ready["payload"]["session_scope"] == "private"
        assert ready["payload"]["fresh"] is False
        assert any(
            method == "session.resume" and params["session_id"] == private_id
            for method, params in fake_hermes.calls
        )
    finally:
        await reconnect.close()
        reconnect_storage.close()


async def test_missing_persisted_private_session_falls_back_to_canonical(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    storage.set_setting(SessionHub.SETTING_KEY, "stored-canonical")
    storage.set_setting(SessionHub.PRIVATE_SETTING_KEY, "stored-private-missing")
    storage.set_setting(SessionHub.PRIVATE_MODEL_SETTING_KEY, "grok-4.5 --provider grok")
    storage.set_setting(SessionHub.ACTIVE_SCOPE_SETTING_KEY, "private")
    original_request = fake_hermes.request

    async def missing_private_then_resume_canonical(method, params):
        if method == "session.resume" and params["session_id"] == "stored-private-missing":
            fake_hermes.calls.append((method, params))
            raise HermesRPCError(4001, "session not found")
        if method == "session.resume" and params["session_id"] == "stored-canonical":
            fake_hermes.calls.append((method, params))
            fake_hermes.live_session_id = "live-canonical"
            return {"session_id": "live-canonical", "resumed": "stored-canonical"}
        return await original_request(method, params)

    fake_hermes.request = missing_private_then_resume_canonical
    hub = make_hub(storage, fake_hermes)
    await hub.start()
    try:
        ready = await hub.open_session()

        assert ready["type"] == "session.ready"
        assert ready["payload"]["session_scope"] == "canonical"
        assert ready["payload"]["reason"] == "private.missing"
        assert hub.active_scope == "canonical"
        assert storage.get_setting(SessionHub.PRIVATE_SETTING_KEY) is None
        assert storage.get_setting(SessionHub.PRIVATE_MODEL_SETTING_KEY) is None
        assert storage.get_setting(SessionHub.ACTIVE_SCOPE_SETTING_KEY) == "canonical"
    finally:
        await hub.close()
        storage.close()


async def test_switch_to_canonical_broadcasts_and_ignores_old_private_events(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    frames: list[dict] = []

    async def sink(frame):
        frames.append(frame)

    hub.add_client(sink)
    await hub.start()
    try:
        canonical = await hub.open_session()
        await hub.open_private_session()
        private_live_id = fake_hermes.live_session_id

        changed = await hub.open_canonical_session()
        assert changed["session_id"] == canonical["session_id"]
        assert changed["payload"]["session_scope"] == "canonical"
        assert hub.active_scope == "canonical"

        before = len(frames)
        await fake_hermes.emit_for_session(
            private_live_id, "message.complete", {"status": "complete"}
        )
        assert len(frames) == before
    finally:
        await hub.close()
        storage.close()


async def test_delete_only_current_private_uses_official_delete_and_returns_canonical(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    await hub.start()
    try:
        canonical = await hub.open_session()
        created = await hub.open_private_session()
        private_id = created["session_id"]

        deleted = await hub.delete_private_session()
        assert deleted["session_id"] == canonical["session_id"]
        assert deleted["payload"]["session_scope"] == "canonical"
        assert deleted["payload"]["reason"] == "private.deleted"
        assert deleted["payload"]["deleted_remotely"] is True
        assert fake_hermes.deleted_session_ids == [private_id]
        assert hub.active_scope == "canonical"

        with pytest.raises(ValueError, match="current private"):
            await hub.delete_private_session()
    finally:
        await hub.close()
        storage.close()


async def test_concurrent_private_create_is_idempotent(tmp_path, fake_hermes) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    frames: list[dict] = []
    original_request = fake_hermes.request
    private_create_started = asyncio.Event()
    release_private_create = asyncio.Event()

    async def pause_private_create(method, params):
        if method == "session.create" and fake_hermes._session_sequence == 1:
            private_create_started.set()
            await release_private_create.wait()
        return await original_request(method, params)

    async def sink(frame):
        frames.append(frame)

    fake_hermes.request = pause_private_create
    hub.add_client(sink)
    await hub.start()
    try:
        await hub.open_session()
        first = asyncio.create_task(hub.open_private_session(request_id="private-a"))
        await asyncio.wait_for(private_create_started.wait(), timeout=1)

        retry = asyncio.create_task(hub.open_private_session(request_id="private-b"))

        release_private_create.set()
        first_result, retry_result = await asyncio.gather(first, retry)
        assert first_result == retry_result
        assert sum(method == "session.create" for method, _ in fake_hermes.calls) == 2
        ready_request_ids = {
            frame.get("request_id")
            for frame in frames
            if frame["type"] == "session.ready"
        }
        assert {"private-a", "private-b"} <= ready_request_ids
    finally:
        await hub.close()
        storage.close()


async def test_scope_change_interrupts_active_turn_and_succeeds(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    original_request = fake_hermes.request
    turn_started = asyncio.Event()

    async def keep_turn_active(method, params):
        if method == "prompt.submit":
            fake_hermes.calls.append((method, params))
            turn_started.set()
            return {"status": "streaming"}
        return await original_request(method, params)

    fake_hermes.request = keep_turn_active
    await hub.start()
    try:
        submit = asyncio.create_task(
            hub.submit_prompt(text="synthetic", request_id="active-1", device_id=1)
        )
        await asyncio.wait_for(turn_started.wait(), timeout=1)

        private = await hub.open_private_session()
        await submit
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=1)
        assert private["payload"]["session_scope"] == "private"
        assert any(
            method == "session.interrupt"
            for method, _params in fake_hermes.calls
        )
    finally:
        await hub.close()
        storage.close()


async def test_scope_change_recovers_when_prompt_submit_never_returns(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    hub.SCOPE_QUEUE_DRAIN_TIMEOUT_SECONDS = 0.01
    hub.PROMPT_WORKER_CANCEL_TIMEOUT_SECONDS = 0.01
    frames: list[dict] = []
    original_request = fake_hermes.request
    turn_started = asyncio.Event()
    never_returns = asyncio.Event()
    prompt_count = 0

    async def hang_prompt_submit(method, params):
        nonlocal prompt_count
        if method == "prompt.submit" and prompt_count == 0:
            prompt_count += 1
            fake_hermes.calls.append((method, params))
            turn_started.set()
            while not never_returns.is_set():
                try:
                    await never_returns.wait()
                except asyncio.CancelledError:
                    continue
        return await original_request(method, params)

    async def sink(frame):
        frames.append(frame)

    fake_hermes.request = hang_prompt_submit
    hub.add_client(sink)
    await hub.start()
    submit = asyncio.create_task(
        hub.submit_prompt(text="永不返回", request_id="stuck-1", device_id=1)
    )
    stuck_worker = hub._prompt_worker
    try:
        await asyncio.wait_for(turn_started.wait(), timeout=1)

        private = await asyncio.wait_for(hub.open_private_session(), timeout=1)

        assert private["payload"]["session_scope"] == "private"
        assert hub._prompt_worker is not None and not hub._prompt_worker.done()
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=1)
        await hub.submit_prompt(
            text="恢复后的请求", request_id="after-stuck", device_id=1
        )
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=1)
        assert any(
            frame.get("request_id") == "stuck-1"
            and (
                frame["type"] == "error"
                or (
                    frame["type"] == "message.complete"
                    and frame["payload"].get("status") == "scope_changed"
                )
            )
            for frame in frames
        )
        result = await asyncio.gather(submit, return_exceptions=True)
        assert isinstance(result[0], RuntimeError)
        assert any(
            frame["type"] == "message.complete"
            and frame.get("request_id") == "after-stuck"
            for frame in frames
        )
    finally:
        never_returns.set()
        if stuck_worker is not None:
            await asyncio.gather(stuck_worker, return_exceptions=True)
        if not submit.done():
            submit.cancel()
            await asyncio.gather(submit, return_exceptions=True)
        await hub.close()
        storage.close()


async def test_concurrent_canonical_open_is_idempotent(tmp_path, fake_hermes) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    original_request = fake_hermes.request
    history_started = asyncio.Event()
    release_history = asyncio.Event()
    pause_canonical_history = False

    async def pause_history(method, params):
        if method == "session.history" and pause_canonical_history:
            history_started.set()
            await release_history.wait()
        return await original_request(method, params)

    fake_hermes.request = pause_history
    await hub.start()
    try:
        await hub.open_session()
        await hub.open_private_session()
        pause_canonical_history = True
        first = asyncio.create_task(hub.open_canonical_session())
        await asyncio.wait_for(history_started.wait(), timeout=1)
        retry = asyncio.create_task(hub.open_canonical_session())

        release_history.set()
        first_result, retry_result = await asyncio.gather(first, retry)
        assert first_result == retry_result
        assert first_result["payload"]["session_scope"] == "canonical"
    finally:
        await hub.close()
        storage.close()


async def test_concurrent_private_delete_is_idempotent(tmp_path, fake_hermes) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    original_delete = fake_hermes.delete_session
    delete_started = asyncio.Event()
    release_delete = asyncio.Event()

    async def pause_delete(session_id):
        delete_started.set()
        await release_delete.wait()
        return await original_delete(session_id)

    fake_hermes.delete_session = pause_delete
    await hub.start()
    try:
        await hub.open_session()
        await hub.open_private_session()
        first = asyncio.create_task(hub.delete_private_session())
        await asyncio.wait_for(delete_started.wait(), timeout=1)
        retry = asyncio.create_task(hub.delete_private_session())

        release_delete.set()
        first_result, retry_result = await asyncio.gather(first, retry)
        assert first_result == retry_result
        assert first_result["payload"]["session_scope"] == "canonical"
        assert len(fake_hermes.deleted_session_ids) == 1
    finally:
        await hub.close()
        storage.close()


async def test_explicit_fresh_private_open_replaces_the_short_term_session(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    await hub.start()
    try:
        first = await hub.open_private_session()
        first_id = first["session_id"]
        second = await hub.open_private_session()

        assert second["payload"]["fresh"] is True
        assert second["session_id"] != first_id
        assert any(
            method == "session.close" and params["session_id"] == "live-1234"
            for method, params in fake_hermes.calls
        )
    finally:
        await hub.close()
        storage.close()


async def test_failed_remote_private_delete_is_marked_and_isolated(
    tmp_path, fake_hermes
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)

    async def fail_delete(_session_id: str) -> bool:
        raise RuntimeError("delete unavailable")

    fake_hermes.delete_session = fail_delete
    await hub.start()
    try:
        await hub.open_session()
        await hub.open_private_session()
        deleted = await hub.delete_private_session()

        assert deleted["payload"]["deleted_remotely"] is False
        assert deleted["payload"]["session_scope"] == "canonical"
        assert storage.get_setting(SessionHub.PRIVATE_SETTING_KEY) is None
        assert hub.active_scope == "canonical"
    finally:
        await hub.close()
        storage.close()


async def test_history_adds_stable_distinct_message_ids(tmp_path, fake_hermes) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    fake_hermes.history_messages = [
        {"role": "assistant", "content": "重复文本"},
        {"role": "assistant", "content": "重复文本"},
    ]
    hub = make_hub(storage, fake_hermes)
    await hub.start()
    try:
        await hub.open_session()
        first = await hub.history()
        second = await hub.history()
        ids = [message["id"] for message in first["messages"]]
        assert ids == [message["id"] for message in second["messages"]]
        assert len(set(ids)) == 2
        assert all("重复文本" not in message_id for message_id in ids)
    finally:
        await hub.close()
        storage.close()


@pytest.mark.parametrize("normal_text", ["。", "……", "——", "-", "```", "{}"])
async def test_punctuation_and_markdown_structure_do_not_trigger_repetition_guard(
    tmp_path, fake_hermes, normal_text
) -> None:
    storage = Storage(tmp_path / "state.sqlite")
    hub = make_hub(storage, fake_hermes)
    frames: list[dict] = []
    original_request = fake_hermes.request

    async def keep_turn_active(method, params):
        if method == "prompt.submit":
            fake_hermes.calls.append((method, params))
            return {"status": "streaming"}
        return await original_request(method, params)

    async def sink(frame):
        frames.append(frame)

    fake_hermes.request = keep_turn_active
    hub.add_client(sink)
    await hub.start()
    try:
        await hub.submit_prompt(text="正常结构输出", request_id="structure-1", device_id=1)
        for _ in range(10):
            await fake_hermes.emit("message.delta", {"text": normal_text})
        await fake_hermes.emit(
            "message.complete", {"text": normal_text * 10, "status": "complete"}
        )
        await asyncio.wait_for(hub._prompt_queue.join(), timeout=1)

        assert not any(
            frame["type"] == "error" and "连续复读" in frame["payload"]["message"]
            for frame in frames
        )
        assert sum(method == "session.interrupt" for method, _ in fake_hermes.calls) == 0
    finally:
        await hub.close()
        storage.close()
