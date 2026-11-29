"""A paired local extension can return titles and links for one fixed feed request."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import re
import secrets
import socket
import threading
import time

import workstation

PORT = 48763
ORIGIN = "chrome-extension://hlllbeihegbpihnedhjmhegcpgeiphjd"


class FeedChannel:
    def __init__(self):
        self.changed = threading.Condition()
        self.sites = set()
        self.waiting = False
        self.subscriber = None
        self.pending = None
        self.result = None

    def poll(self, sites):
        if (not isinstance(sites, list) or not 1 <= len(sites) <= 3 or
                not all(isinstance(s, str) and s in workstation.public_feeds.SITES for s in sites)):
            raise ValueError("unknown feed")
        with self.changed:
            if not self.changed.wait_for(lambda: self.pending is None, timeout=6.3):
                return None
            subscriber = object()
            self.subscriber = subscriber
            self.waiting = True
            self.sites = set(sites)
            self.changed.notify_all()
            try:
                self.changed.wait_for(lambda: self.pending is not None or self.subscriber is not subscriber, timeout=12)
                return dict(self.pending) if self.pending and self.subscriber is subscriber else None
            finally:
                if self.subscriber is subscriber:
                    self.waiting = False
                    self.sites.clear()
                    self.subscriber = None

    def ask(self, site):
        with self.changed:
            if self.pending or not self.waiting or site not in self.sites:
                return None
            self.pending = {"id": secrets.token_hex(16), "site": site,
                            "expires": int(time.time() * 1000) + 6200}
            self.result = None
            try:
                self.changed.notify_all()
                self.changed.wait_for(lambda: self.result is not None, timeout=6.2)
                return self.result or None
            finally:
                self.pending = self.result = None
                self.changed.notify_all()

    def finish(self, data):
        with self.changed:
            if (not self.pending or set(data) != {"id", "cards"} or data["id"] != self.pending["id"]
                    or self.result is not None or int(time.time()*1000) >= self.pending["expires"]):
                return False
            cards = data["cards"]
            if cards != []:
                encoded = json.dumps({"via": "edge", "cards": cards}, ensure_ascii=False)
                cards = workstation.decode_cards(self.pending["site"], encoded)
            self.result = cards
            self.changed.notify_all()
            return True


class LocalFeedRequest(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(4)

    def reply(self, status, data):
        body = json.dumps(data, separators=(",", ":")).encode()
        self.send_response(status)
        if self.headers.get("Origin") == ORIGIN:
            self.send_header("Access-Control-Allow-Origin", ORIGIN)
            self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Paimon-Pair")
            self.send_header("Access-Control-Expose-Headers", "X-Paimon-Proof")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        if getattr(self, "nonce", None):
            proof = b"response\n" + self.nonce.encode() + b"\n" + body
            self.send_header("X-Paimon-Proof", hmac.digest(self.server.pair, proof, "sha256").hex())
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # A changed site selection cancels its previous browser poll.

    def local(self):
        return (self.client_address[0] == "127.0.0.1" and self.headers.get_all("Origin") == [ORIGIN]
                and self.headers.get_all("Host") == ["127.0.0.1:" + str(self.server.server_port)]
                and self.path in ("/v1/poll", "/v1/result"))

    def do_OPTIONS(self):
        self.reply(200 if self.local() and self.headers.get("Access-Control-Request-Method") == "POST" else 403, {})

    def do_POST(self):
        auth = re.fullmatch(r"(\d{10})\.([0-9a-f]{32})\.([0-9a-f]{64})", self.headers.get("X-Paimon-Pair", ""))
        if not self.local() or not auth or abs(int(time.time()) - int(auth[1])) > 15:
            return self.reply(403, {})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= 8192 or self.headers.get_content_type() != "application/json":
                raise ValueError("invalid body")
            raw = self.rfile.read(size)
            signed = ("request\n" + self.path + "\n" + auth[1] + "\n" + auth[2] + "\n").encode() + raw
            if not hmac.compare_digest(hmac.digest(self.server.pair, signed, "sha256").hex(), auth[3]):
                return self.reply(403, {})
            with self.server.channel.changed:
                now = time.monotonic()
                self.server.nonces = {n: issued for n, issued in self.server.nonces.items() if issued > now-35}
                if auth[2] in self.server.nonces or len(self.server.nonces) >= 256:
                    return self.reply(403, {})
                self.server.nonces[auth[2]] = now
            self.nonce = auth[2]
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("invalid message")
            if self.path == "/v1/poll" and set(data) == {"sites"}:
                return self.reply(200, {"job": self.server.channel.poll(data["sites"])})
            if self.path == "/v1/result" and self.server.channel.finish(data):
                return self.reply(200, {"ok": True})
            self.reply(409, {})
        except (ValueError, TypeError, KeyError):
            self.reply(400, {})


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def start(runtime, port=PORT):
    pair = (runtime / "private/edge-channel.token").read_text(encoding="ascii").strip()
    if not re.fullmatch("[a-f0-9]{64}", pair):
        raise ValueError("invalid pairing")
    server = LocalServer(("127.0.0.1", port), LocalFeedRequest)
    server.pair, server.channel, server.nonces = bytes.fromhex(pair), FeedChannel(), {}
    threading.Thread(target=server.serve_forever, name="paimon-edge-feed", daemon=True).start()
    return server
