"""Optional live check. Invoke with --send-to-bound-owner to send one voice and sticker."""
import asyncio
import importlib.util
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
from hashlib import sha256


async def run():
    sys.path.insert(0, "/opt/hermes")
    from dotenv import load_dotenv
    load_dotenv("/opt/data/.env")
    from gateway.config import Platform, load_gateway_config
    from gateway.platforms.qqbot.adapter import QQAdapter
    from hermes_cli.plugins import discover_plugins, get_plugin_command_handler
    import httpx

    logging.disable(logging.CRITICAL)
    discover_plugins()
    handler = get_plugin_command_handler("paimon-travel")
    assert handler and Path("/opt/data/plugins/paimon-travel/plugin.yaml").is_file()
    module = next(v for v in list(sys.modules.values()) if str(getattr(v, "__file__", "")).endswith("/paimon-travel/companion_media.py"))
    owner = os.environ["QQ_ALLOWED_USERS"]
    adapter = QQAdapter(load_gateway_config().platforms[Platform.QQBOT])
    assert adapter._allow_from == [owner] and adapter._is_dm_intake_allowed(owner)
    trace = []

    async def observe(response):
        req = response.request
        path = req.url.path
        if req.url.host not in ("api.sgroup.qq.com", "bot.q.qq.com", "bots.qq.com"):
            if req.method == "PUT":
                trace.append({"stage":"file-data", "http":response.status_code})
            return
        if req.method != "POST" or not path.startswith("/v2/users/" + owner + "/"):
            return
        await response.aread()
        try:
            raw = response.json()
        except ValueError:
            raw = {}
        body = json.loads(req.content)
        final = path.endswith("/messages")
        trace.append({"stage": "message" if final else path.rsplit("/", 1)[-1],
                      "http":response.status_code, "error_code":raw.get("code"),
                      "msg_type":body.get("msg_type"), "file_type":body.get("file_type"),
                      "receipt":bool(raw.get("id")) if final else bool(raw.get("file_info")),
                      "reason": str(raw.get("message") or "")[:140].replace(owner,"[owner]") if response.status_code >= 400 else None})
    replies = {}
    async with httpx.AsyncClient(timeout=35, follow_redirects=False, trust_env=False,
                                 event_hooks={"response":[observe]}) as client:
        adapter._http_client = client
        for kind, value in (("preset","greeting"), ("sticker","snack")):
            trace.clear()
            mid = "paimon-private-acceptance-" + kind
            result = await module.deliver(adapter, owner, mid, kind, value)
            with sqlite3.connect("/opt/data/paimon-media/deliveries.sqlite3") as db:
                status, receipt = db.execute("SELECT status,receipt FROM deliveries WHERE owner=? AND event=?",
                   (sha256(owner.encode()).hexdigest(), sha256(mid.encode()).hexdigest())).fetchone()
            confirmed = status == "sent" and isinstance(receipt, str) and bool(receipt)
            replies[kind] = confirmed
            print(json.dumps({"item":kind,"asset":value,"status":result,"server_ack":confirmed,
                              "trace":trace}, ensure_ascii=True), flush=True)
    if not all(replies.values()):
        sys.exit(2)


if __name__ == "__main__":
    if sys.argv[1:] != ["--send-to-bound-owner"]:
        sys.exit(__doc__)
    asyncio.run(run())
