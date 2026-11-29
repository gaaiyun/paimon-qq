"""QA worker for a fresh Hermes home, real Grok, and intercepted QQ delivery."""

import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit


QUESTION = "用语音回答：今天我们往哪个方向走？"
EVENT = "qa-detached-real-grok-speech"
phase = "init"
checks = {}


async def main():
    global phase
    sys.path.insert(0, "/opt/hermes")
    assert os.environ["HERMES_HOME"] == "/qa"
    from dotenv import load_dotenv
    load_dotenv("/qa/.env", override=False)
    import httpx
    from gateway.config import Platform, load_gateway_config
    from gateway.platforms.base import SendResult
    from gateway.platforms.qqbot.adapter import QQAdapter
    from gateway.run import GatewayRunner
    from hermes_cli.plugins import discover_plugins, get_plugin_command_handler
    from hermes_cli.runtime_provider import resolve_runtime_provider

    phase = "discovery"
    discover_plugins()
    assert get_plugin_command_handler("paimon-travel")
    root = Path("/qa/plugins/paimon-travel")
    media = next(m for n, m in sys.modules.copy().items() if n.endswith(".companion_media")
                 and Path(m.__file__).resolve().parent == root)
    chat = sys.modules[media.__package__ + ".chat_media"]
    model_host = urlsplit(resolve_runtime_provider()["base_url"]).hostname
    owner = os.environ["QQ_ALLOWED_USERS"]
    cfg = load_gateway_config()
    adapter = QQAdapter(cfg.platforms[Platform.QQBOT])
    runner = GatewayRunner(cfg)
    assert runner.session_store.sessions_dir.resolve() == Path("/qa/sessions")
    assert adapter._allow_from == [owner]
    runner.adapters[Platform.QQBOT] = adapter
    adapter.set_message_handler(runner._handle_message)
    texts, spoken, native, calls, models = [], [], [], [], set()
    voice_done = asyncio.Event()

    async def text(chat_id, content, *args, **kwargs):
        assert chat_id == owner
        texts.append(content)
        return SendResult(success=True, message_id="qa-intercepted-text")

    async def speech(body, **kwargs):
        assert not kwargs and isinstance(body, str)
        spoken.append(body)
        # Exercise native media packing with a valid fixture; this test checks
        # the exact input to speech synthesis, without another provider call.
        return (root / "voice/presets/greeting.silk").read_bytes()

    async def upload(mode, target, filename, kind, _name):
        assert (mode, target, kind) == ("c2c", owner, 3)
        assert Path(filename).read_bytes().startswith(b"\x02#!SILK_V3")
        return _name, {"file_info": "qa-local-file-token"}

    async def transport(method, path, body):
        assert method == "POST" and path == f"/v2/users/{owner}/messages"
        assert body["msg_id"] == EVENT and body["msg_type"] == 7
        assert body["media"] == {"file_info": "qa-local-file-token"}
        native.append(body["msg_type"])
        voice_done.set()
        return {"id": "qa-no-network-media-receipt"}

    original_send = httpx.Client.send
    original_bytes = httpx.Response.iter_bytes

    def report_model(data):
        try:
            obj = json.loads(data)
            model = obj.get("model") or (obj.get("response") or {}).get("model")
            if isinstance(model, str):
                models.add(model)
        except (TypeError, ValueError, AttributeError):
            pass

    def request(client, req, *args, **kwargs):
        # Prevent this process from making HTTP requests to Tencent. Only the
        # configured model provider's normal completion route can use network.
        if not (req.url.host == model_host and req.method == "POST"
                and req.url.path.endswith(("/chat/completions", "/responses"))):
            raise AssertionError("outbound destination was not the model")
        model = json.loads(req.content)["model"]
        ans = original_send(client, req, *args, **kwargs)
        calls.append([model, ans.status_code])
        ans.extensions["qa_grok"] = True
        if ans.is_stream_consumed:
            report_model(ans.content)
        return ans

    def streamed(response, *args, **kwargs):
        partial = b""
        for chunk in original_bytes(response, *args, **kwargs):
            if response.extensions.get("qa_grok"):
                lines = (partial + chunk).split(b"\n")
                partial = lines.pop()
                for line in lines:
                    if line.startswith(b"data:"):
                        report_model(line[5:].strip())
            yield chunk

    async def deny_other_http(*args, **kwargs):
        raise AssertionError("unexpected asynchronous HTTP operation")

    phase = "normal-intake"
    with (patch.object(adapter, "send", text), patch.object(adapter, "send_typing", AsyncMock()),
          patch.object(adapter, "_api_request", transport), patch.object(adapter, "_upload_local_file", upload),
          patch.object(media, "render_voice", speech), patch.object(httpx.Client, "send", request),
          patch.object(httpx.AsyncClient, "send", deny_other_http), patch.object(httpx.Response, "iter_bytes", streamed)):
        await adapter._on_message("C2C_MESSAGE_CREATE",
                                  {"id": EVENT, "content": QUESTION, "author": {"user_openid": owner}})
        phase = "wait-normal-processing"
        while adapter._background_tasks:
            await asyncio.gather(*tuple(adapter._background_tasks), return_exceptions=True)
        checks.update(model_calls=calls, reported_models=sorted(models), text_count=len(texts),
                      reply_sizes=[len(t) for t in texts], speech_count=len(spoken), captured=len(chat._turns),
                      binding=[(bool(t.session_id), t.voice, t.finished, t.generation is not None)
                               for t in chat._turns.values()])
        phase = "wait-speech"
        await asyncio.wait_for(voice_done.wait(), timeout=8)
        while chat._background:
            await asyncio.gather(*tuple(chat._background), return_exceptions=True)
    assert calls and all(row == ["grok-4.7", 200] for row in calls) and models == {"grok-4.7"}
    assert len(spoken) == 1 and texts.count(spoken[0]) == 1 and native == [7]
    assert texts[-1] == spoken[0] and 0 < len(spoken[0]) <= 120
    print("QA_RESULT " + json.dumps({"verified": True, "question": QUESTION, "grok_text": spoken[0],
          "equal_full_text": True, "speech_chars": len(spoken[0]), "text_sha256": sha256(spoken[0].encode()).hexdigest(),
          "request_trace": calls, "reported_models": sorted(models), "tencent_http_calls": 0,
          "tts": "captured-input", "simulated_native_msg_type": native[0]}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(main(), 110))
    except Exception as e:
        import traceback
        location = [(Path(x.filename).name, x.lineno) for x in traceback.extract_tb(e.__traceback__)[-6:]]
        print("QA_RESULT " + json.dumps({"verified": False, "phase": phase, "type": type(e).__name__,
                                        "location": location, "checks": checks}), flush=True)
        sys.exit(1)
