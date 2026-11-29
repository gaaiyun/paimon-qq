"""Exercise three ordinary QQ DMs in a disposable Hermes profile using real Grok and a local TTS socket."""
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import sys
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

CASES = {
    "joke": ("我刚才差点把饭盒当手机接了，哈哈哈哈，饭盒：喂，你哪位？", "png"),
    "comfort": ("今天真的好累啊，现在有点想听你的声音，陪我说两句好不好？", "silk"),
    "serious": ("说正事，先只打字。我在核对两张报名统计表，总人数差了一位，先查哪一步？", "text"),
    "qq_melon": ("派蒙，给个QQ自带的吃瓜表情包", "png"),
}
CASE = sys.argv[1]
QUESTION, EXPECTED = CASES[CASE]
EVENT = "qa-natural-grok-" + CASE
OWNER = "qa-single-owner"
result = {"case": CASE, "question": QUESTION, "expected": EXPECTED, "request_trace": [],
          "reported_models": [], "native": [], "synthesis": [], "blocked_connections": 0}
permitted_sockets = set()


def network_guard(event, args):
    if event != "socket.connect":
        return
    _, address = args
    if address == os.environ.get("PAIMON_QQ_VOICE_SOCKET"):
        return
    if isinstance(address, tuple) and address[:2] in permitted_sockets:
        return
    result["blocked_connections"] += 1
    raise PermissionError("Only the configured test provider and TTS socket may receive traffic")


async def run():
    assert os.environ["HERMES_HOME"] == "/qa" and os.environ["QQ_ALLOWED_USERS"] == OWNER
    sys.addaudithook(network_guard)
    sys.path.insert(0, "/opt/hermes")
    from gateway.config import Platform, load_gateway_config
    from gateway.platforms.base import SendResult
    from gateway.platforms.qqbot.adapter import QQAdapter
    from gateway.run import GatewayRunner
    from hermes_cli.plugins import discover_plugins, get_plugin_command_handler
    from hermes_cli.runtime_provider import resolve_runtime_provider
    import httpx

    endpoint = urlsplit(resolve_runtime_provider()["base_url"])
    assert endpoint.scheme == "https" and endpoint.hostname
    port = endpoint.port or 443
    permitted_sockets.update((row[4][0], port) for row in socket.getaddrinfo(endpoint.hostname, port))
    discover_plugins()
    assert get_plugin_command_handler("paimon-travel")
    root = Path("/qa/plugins/paimon-travel")
    media = next(m for n, m in sys.modules.copy().items() if n.endswith(".companion_media")
                 and Path(m.__file__).resolve().parent == root)
    chat = sys.modules[media.__package__ + ".chat_media"]
    config = load_gateway_config()
    adapter = QQAdapter(config.platforms[Platform.QQBOT])
    runner = GatewayRunner(config)
    assert runner.session_store.sessions_dir.resolve() == Path("/qa/sessions")
    assert adapter._allow_from == [OWNER]
    runner.adapters[Platform.QQBOT] = adapter
    adapter.set_message_handler(runner._handle_message)
    texts, chunks = [], []
    model_names = set()
    send_http = httpx.Client.send
    iter_bytes = httpx.Response.iter_bytes
    real_speech = media.render_voice
    real_deliver = media.deliver

    async def traced_deliver(adapter, owner, event, kind, value, **kwargs):
        result["delivery_kind"] = kind
        status = await real_deliver(adapter, owner, event, kind, value, **kwargs)
        result["delivery_status"] = status
        return status

    async def text_reply(chat_id, content, *args, **kwargs):
        assert chat_id == OWNER and "[[PAIMON_" not in content
        texts.append(content)
        return SendResult(success=True, message_id="qa-intercepted-text")

    async def speech(body, **kwargs):
        result["synthesis_started"] = True
        try:
            data = await real_speech(body, **kwargs)
        except Exception as exc:
            result["synthesis_error"] = [type(exc).__name__, type(exc.__cause__).__name__,
                                         getattr(exc.__cause__, "errno", None)]
            raise
        assert data.startswith(b"\x02#!SILK_V3") and len(data) > 64
        result["synthesis"].append({"chars": len(body), "preset": kwargs.get("preset"),
                                   "text_sha256": sha256(body.encode()).hexdigest(),
                                   "silk_bytes": len(data), "silk_sha256": sha256(data).hexdigest()})
        return data

    async def upload(mode, target, filename, kind, name):
        assert (mode, target) == ("c2c", OWNER)
        blob = Path(filename).read_bytes()
        kind_name = {1: "png", 3: "silk"}[kind]
        assert blob.startswith({"png": b"\x89PNG\r\n\x1a\n", "silk": b"\x02#!SILK_V3"}[kind_name])
        result["native"].append({"kind": kind_name, "bytes": len(blob), "file": name, "asset": Path(filename).stem if kind == 1 else None,
                                 "sha256": sha256(blob).hexdigest()})
        return name, {"file_info": "qa-only-token"}

    async def transport(method, path, body):
        assert method == "POST" and path == f"/v2/users/{OWNER}/messages" and body["msg_id"] == EVENT
        assert body["msg_type"] == 7 and body["media"] == {"file_info": "qa-only-token"}
        result["native"][-1]["intercepted_msg_type"] = 7
        return {"id": "qa-only-receipt"}

    def sample(data):
        try:
            obj = json.loads(data)
            model = obj.get("model") or (obj.get("response") or {}).get("model")
            if model:
                model_names.add(model)
            for choice in obj.get("choices", []):
                part = (choice.get("delta") or choice.get("message") or {}).get("content")
                if isinstance(part, str):
                    chunks.append(part)
        except (TypeError, ValueError, AttributeError):
            pass

    def request(client, req, *args, **kwargs):
        assert (req.url.host == endpoint.hostname and req.method == "POST"
                and req.url.path.endswith(("/chat/completions", "/responses")))
        model = json.loads(req.content)["model"]
        assert model == "grok-4.7"
        answer = send_http(client, req, *args, **kwargs)
        result["request_trace"].append([model, answer.status_code])
        answer.extensions["qa_model"] = True
        if answer.is_stream_consumed:
            sample(answer.content)
        return answer

    def streamed(response, *args, **kwargs):
        partial = b""
        for chunk in iter_bytes(response, *args, **kwargs):
            if response.extensions.get("qa_model"):
                rows = (partial + chunk).split(b"\n")
                partial = rows.pop()
                for row in rows:
                    if row.startswith(b"data:"):
                        sample(row[5:].strip())
            yield chunk

    async def deny_async(*args, **kwargs):
        raise AssertionError("Unexpected async HTTP")

    result["stage"] = "ordinary_dm"
    with (patch.object(adapter, "send", text_reply), patch.object(adapter, "send_typing", AsyncMock()),
          patch.object(runner.async_session_store, "has_any_sessions", AsyncMock(return_value=True)),
          patch.object(adapter, "_api_request", transport), patch.object(adapter, "_upload_local_file", upload),
          patch.object(media, "deliver", traced_deliver),
          patch.object(media, "render_voice", speech), patch.object(httpx.Client, "send", request),
          patch.object(httpx.AsyncClient, "send", deny_async), patch.object(httpx.Response, "iter_bytes", streamed)):
        await adapter._on_message("C2C_MESSAGE_CREATE",
                                  {"id": EVENT, "content": QUESTION, "author": {"user_openid": OWNER}})
        while adapter._background_tasks:
            await asyncio.gather(*tuple(adapter._background_tasks), return_exceptions=True)
        await asyncio.sleep(0.35)
        while chat._background:
            await asyncio.gather(*tuple(chat._background), return_exceptions=True)
    raw_model_text = "".join(chunks)
    result["turns"] = [dict(voice=t.voice, enabled=t.media_enabled, automatic=t.automatic_choice,
                            handoff=t.handoff, generation=t.generation is not None, finished=t.finished,
                            candidates=[k for k,_ in t.candidates]) for t in chat._turns.values()]
    result.update(reported_models=sorted(model_names), tencent_http_calls=0, replies=texts,
                  model_marker=re.findall(r"\[\[PAIMON_(TEXT|VOICE|STICKER)(?=[:\]])", raw_model_text),
                  observed=[x["kind"] for x in result["native"]] or ["text"], stage="validate")
    if CASE == "qq_melon":
        assert not result["request_trace"] or (model_names == {"grok-4.7"} and all(c[1] == 200 for c in result["request_trace"]))
        assert result["native"][0]["asset"] == "q_271"
        assert result["native"][0]["sha256"] == "7ee534eb86bc625cdb9d180901e3f6e8a699032c294010cccbab71d405ce319b"
    else:
        assert model_names == {"grok-4.7"} and result["request_trace"] and all(c[1] == 200 for c in result["request_trace"])
        assert len(texts) >= 1 and texts[-1].strip() and len(chat._turns) == 1
        assert "个人资料" not in texts[-1] and "/help" not in texts[-1]
        if CASE == "serious":
            assert re.search(r"表|统计|人数|报名|重复|口径", texts[-1])
        turn = next(iter(chat._turns.values()))
        assert turn.finished and turn.session_id
    if CASE == "joke":
        assert result["observed"] in (["png"], ["text"]) and re.search(r"饭盒|电话|接听", texts[-1])
    else:
        assert result["observed"] == [EXPECTED]
    if result["native"]:
        assert result["native"][0]["intercepted_msg_type"] == 7
    if EXPECTED == "silk":
        assert len(result["synthesis"]) == 1 and not result["synthesis"][0]["preset"]
        assert sha256(texts[-1].strip().encode()).hexdigest() == result["synthesis"][0]["text_sha256"]
    result["verified"] = True


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(run(), 210))
    except Exception as exc:
        import traceback
        result.update(verified=False, error=type(exc).__name__,
                      location=[(Path(s.filename).name,s.lineno) for s in traceback.extract_tb(exc.__traceback__)[-5:]])
    print("QA_RESULT " + json.dumps(result, ensure_ascii=True), flush=True)
    sys.exit(0 if result.get("verified") else 1)
