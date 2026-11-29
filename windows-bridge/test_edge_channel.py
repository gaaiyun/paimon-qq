from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import hmac
import http.client
import json
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release/paimon-travel"))
import edge_channel
import windows_worker
import workstation


class EdgeChannelTests(unittest.TestCase):
    def test_authentication_freshness_source_and_fallback(self):
        with TemporaryDirectory() as folder, ThreadPoolExecutor(max_workers=2) as pool:
            root = Path(folder)
            (root / "private").mkdir()
            (root / "state").mkdir()
            key = secrets.token_bytes(32)
            (root / "private/edge-channel.token").write_text(key.hex(), encoding="ascii")
            server = edge_channel.start(root, port=0)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            port = server.server_port

            def call(path, data, *, origin=edge_channel.ORIGIN, host=None, nonce=None, stamp=None):
                nonce = nonce or secrets.token_hex(16)
                stamp = str(int(time.time()) if stamp is None else stamp)
                raw = json.dumps(data, separators=(",", ":")).encode()
                signed = ("request\n"+path+"\n"+stamp+"\n"+nonce+"\n").encode()+raw
                tag = hmac.digest(key, signed, "sha256").hex()
                headers = {"Content-Type":"application/json", "Origin":origin, "Host":host or "127.0.0.1:"+str(port),
                           "X-Paimon-Pair":".".join((stamp, nonce, tag))}
                with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=15)) as conn:
                    conn.request("POST", path, raw, headers)
                    response = conn.getresponse()
                    body = response.read()
                    if response.status == 200:
                        proof = hmac.digest(key, b"response\n"+nonce.encode()+b"\n"+body, "sha256").hex()
                        self.assertEqual(response.getheader("X-Paimon-Proof"), proof)
                    return response.status, json.loads(body)

            self.assertIsNone(server.channel.ask("bili"))
            for opts in ({"origin":"https://example.org"}, {"host":"example.org:"+str(port)}, {"stamp":0}):
                self.assertEqual(call("/v1/poll", {"sites":["bili"]}, **opts)[0], 403)
            n = secrets.token_hex(16)
            self.assertEqual(call("/v1/poll", {"sites":["private"]}, nonce=n)[0], 400)
            self.assertEqual(call("/v1/poll", {"sites":["private"]}, nonce=n)[0], 403)
            pending = pool.submit(call, "/v1/poll", {"sites":["zhihu"]})
            for _ in range(100):
                with server.channel.changed:
                    if server.channel.waiting:
                        break
                time.sleep(.01)
            job = {"id":"a"*24, "kind":"public_cards", "payload":"zhihu"}
            with patch.object(windows_worker, "_edge_server", server), patch.object(workstation.public_feeds, "fetch") as anonymous:
                lookup = pool.submit(windows_worker.handle, root, job)
                status, response = pending.result(3)
                ticket = response["job"]["id"]
                self.assertEqual((status, response["job"]["site"]), (200,"zhihu"))
                card = {"title":"一个公开的问题", "url":"https://www.zhihu.com/question/123456/answer/654321", "excerpt":""}
                self.assertEqual(call("/v1/result", {"id":"bad", "cards":[card]})[0], 409)
                self.assertEqual(call("/v1/result", {"id":ticket, "cards":[dict(card, url=card["url"]+"?xsec_token=example")]})[0], 400)
                self.assertEqual(call("/v1/result", {"id":ticket, "cards":[card]})[0], 200)
                state, frame = lookup.result(3)
                self.assertEqual(state, "done")
                self.assertEqual(workstation.card_receipt("zhihu", frame), ([card],"edge"))
                self.assertEqual(windows_worker.handle(root, job), (state,frame))
                anonymous.assert_not_called()
            self.assertEqual(call("/v1/result", {"id":ticket, "cards":[card]})[0], 409)
            with self.assertRaises(ValueError):
                workstation.decode_cards("zhihu", json.dumps([card]))
            with self.assertRaises(ValueError):
                workstation.decode_cards("rednote", frame)
            manifest = json.loads((Path(__file__).parent/"edge-extension/manifest.json").read_text(encoding="utf-8"))
            from base64 import b64decode
            digest = hashlib.sha256(b64decode(manifest["key"])).hexdigest()[:32]
            self.assertEqual(edge_channel.ORIGIN, "chrome-extension://"+"".join(chr(97+int(d,16)) for d in digest))
