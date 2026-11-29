"""Check this QQ profile's outstanding companion needs, without a second WebSocket."""

import asyncio
import json
import logging
import os
from pathlib import Path
import re
import sys
from types import ModuleType


def media_tools():
    # The timer runs this file directly and must not register a second gateway.
    from importlib import import_module
    name = "_paimon_timer"
    if name not in sys.modules:
        package = ModuleType(name)
        package.__path__ = [str(Path(__file__).resolve().parent)]
        sys.modules[name] = package
    return import_module(name + ".companion_tools"), import_module(name + ".companion_media")


async def main(check_only=False):
    from dotenv import load_dotenv

    root = Path(os.environ.get("HERMES_HOME", "/opt/data"))
    load_dotenv(root / ".env")
    owner = os.environ.get("QQ_ALLOWED_USERS", "").strip()
    if not owner or "*" in owner or "," in owner:
        raise RuntimeError("QQ companion requires a bound private chat")
    state = json.loads((root / "gateway_state.json").read_text(encoding="utf8"))
    qq_state = state.get("platforms", {}).get("qqbot", {}).get("state")
    if qq_state != "connected" or state.get("active_agents"):
        if check_only:
            raise RuntimeError("QQ gateway is offline or handling another conversation")
        return
    from companion_needs import allows_activity, claim_nudge, confirm_nudge
    from daily_life import claim_reminder, finish_reminder, latest_activity, update_activity

    if not check_only and not (root / "paimon-travel").is_dir():
        return
    from gateway.config import Platform, load_gateway_config
    from gateway.platforms.qqbot.adapter import QQAdapter

    adapter = QQAdapter(load_gateway_config().platforms[Platform.QQBOT])
    if adapter._allow_from != [owner] or not adapter._is_dm_intake_allowed(owner):
        raise RuntimeError("QQ companion destination does not match the adapter allowlist")
    if check_only:
        print("QQ companion ready; binding and official private adapter verified")
        return
    folder = root / "paimon-travel"
    has_media = callable(getattr(adapter, "_upload_local_file", None))
    pending = claim_reminder(folder, owner)
    if not pending:
        activity = ""
        if has_media and allows_activity(folder, owner):
            await asyncio.to_thread(update_activity, folder, owner)
            activity = latest_activity(folder, owner)
        pending = claim_nudge(folder, owner, allow_proactive=True, activity=activity)
    if not pending:
        return
    import httpx

    accepted = None
    try:
        async with httpx.AsyncClient(timeout=25, follow_redirects=False, trust_env=False) as client:
            adapter._http_client = client
            mode = "plain_text"
            if has_media and pending["kind"] != "reminder":
                tools, media = media_tools()
                mode = await asyncio.to_thread(tools.delivery_for, pending["kind"], pending["text"])
            if mode == "say_aloud":
                status = await media.deliver(adapter, owner, pending["token"], "speech", pending["text"], automatic=True)
                if status in {"sent", "duplicate"}:
                    accepted = True
                    return
                if status in {"uncertain", "busy"}:
                    return
            result = await adapter._send_c2c_text(owner, pending["text"], reply_to=None)
            raw_id = (result.raw_response or {}).get("id")
            if result.success is True and isinstance(raw_id, str) and raw_id.strip():
                accepted = True
                if mode == "picture_with_note":
                    sticker = {"hungry": "snack", "seek": "comfort", "activity": "cheer"}[pending["kind"]]
                    await media.deliver(adapter, owner, pending["token"], "sticker", sticker, automatic=True)
    except Exception as err:
        if accepted is None and re.search(r"QQ Bot API error \[4\d\d\]", str(err)):
            accepted = False
    finally:
        if pending["kind"] == "reminder":
            finish_reminder(folder, owner, pending["token"], accepted)
        else:
            confirm_nudge(folder, owner, pending["token"], delivered=accepted)
        print("QQ companion {} {}".format(pending["kind"],
              {True: "accepted", False: "declined", None: "unconfirmed"}[accepted]), flush=True)


if __name__ == "__main__":
    sys.path.insert(0, "/opt/hermes")
    logging.disable(logging.CRITICAL)
    asyncio.run(main(sys.argv[1:] == ["--check"]))
