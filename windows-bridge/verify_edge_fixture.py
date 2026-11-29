"""Run the paired extension in a disposable Chromium profile with synthetic, offline pages."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import base64
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import shutil
import ssl
import sys
from tempfile import TemporaryDirectory
import time
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "release/paimon-travel"))
import edge_channel

FEEDS = {
    "bili": ("https://www.bilibili.com/",
             '<a class="header-entry-avatar" href="https://space.bilibili.com/1">头像</a>',
             '<div class="feed-card"><h3>周末做面包</h3><a href="/video/BV1AB1234567/?q=demo">播放</a></div>',
             "https://www.bilibili.com/video/BV1AB1234567"),
    "zhihu": ("https://www.zhihu.com/",
              '<div class="AppHeader-profile"><span class="Avatar">头像</span></div>',
              '<article class="TopstoryItem"><h2>月相怎样变化？</h2><a href="/question/123456/answer/987654#feed">回答</a></article>',
              "https://www.zhihu.com/question/123456/answer/987654"),
    "rednote": ("https://www.xiaohongshu.com/explore",
                '<nav class="side-bar"><a href="/user/profile/fixture">我</a></nav>',
                '<section class="note-item"><b class="title">窗台上的薄荷</b><a href="/explore/0123456789abcdef01234567?xsec_token=fixture#x">笔记</a></section>',
                "https://www.xiaohongshu.com/explore/0123456789abcdef01234567"),
}


def main():
    seen, reports = [], []
    mode = "visible"
    with TemporaryDirectory(prefix="paimon-fixture-") as name, ExitStack() as stack:
        root = Path(name)
        (root / "private").mkdir()
        pair = secrets.token_hex(32)
        (root / "private/edge-channel.token").write_text(pair, encoding="ascii")
        server = edge_channel.start(root, port=0)
        stack.callback(server.server_close)
        stack.callback(server.shutdown)
        ext = root / "extension"
        shutil.copytree(HERE / "edge-extension", ext)
        (ext / "pairing.js").write_text('const PAIMON_PAIR = "' + pair + '";', encoding="ascii")
        # Only this disposable profile receives the fixture domains without an interactive prompt.
        manifest_file = ext / "manifest.json"
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        manifest["host_permissions"].extend(manifest.pop("optional_host_permissions"))
        manifest_file.write_text(json.dumps(manifest).replace(":48763", ":" + str(server.server_port)), encoding="utf-8")
        bg = ext / "background.js"
        bg.write_text(bg.read_text(encoding="utf-8").replace(":48763", ":" + str(server.server_port)), encoding="utf-8")
        class FeedPage(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                for site, (url, account, entry, _) in FEEDS.items():
                    if self.headers.get("Host") == urlsplit(url).hostname and self.path == urlsplit(url).path:
                        seen.append(site)
                        gate = '<div class="login-modal">请登录</div>' if mode == "gate" else ""
                        entries = entry if mode != "hidden" else '<div style="display:none">' + entry + '</div>'
                        markup = gate + ("" if mode == "signed_out" else account) + entries
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Cache-Control", "no-store")
                        self.end_headers()
                        self.wfile.write(markup.encode())
                        return
                self.send_error(404)

        # Pin an ephemeral TLS certificate to this fixture browser. DNS resolves only the fixture names.
        hosts = [urlsplit(v[0]).hostname for v in FEEDS.values()]
        tls_key = ec.generate_private_key(ec.SECP256R1())
        issuer = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Paimon fixture")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(issuer).issuer_name(issuer).public_key(tls_key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
                .not_valid_after(now + timedelta(minutes=10))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(s) for s in hosts]), critical=False)
                .sign(tls_key, hashes.SHA256()))
        (root / "fixture.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        (root / "fixture.key").write_bytes(tls_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                                 serialization.NoEncryption()))
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(root / "fixture.crt", root / "fixture.key")
        pages = ThreadingHTTPServer(("127.0.0.1", 0), FeedPage)
        pages.socket = tls.wrap_socket(pages.socket, server_side=True)
        Thread(target=pages.serve_forever, daemon=True).start()
        stack.callback(pages.server_close)
        stack.callback(pages.shutdown)
        digest = hashlib.sha256(tls_key.public_key().public_bytes(serialization.Encoding.DER,
                                                                  serialization.PublicFormat.SubjectPublicKeyInfo)).digest()
        rules = [f"MAP {host} 127.0.0.1:{pages.server_port}" for host in hosts] + ["EXCLUDE 127.0.0.1", "MAP * ~NOTFOUND"]
        driver = stack.enter_context(sync_playwright())
        browser = driver.chromium.launch_persistent_context(
            str(root / "profile"), channel="chromium", headless=True,
            args=["--disable-background-networking", "--no-proxy-server", "--disable-quic",
                  "--ignore-certificate-errors-spki-list=" + base64.b64encode(digest).decode(),
                  "--host-resolver-rules=" + ",".join(rules),
                  "--disable-extensions-except=" + str(ext), "--load-extension=" + str(ext)])
        stack.callback(browser.close)

        control = browser.pages[0]
        control.set_content('<textarea id="draft">还在编辑的草稿</textarea>')
        worker = browser.service_workers[0] if browser.service_workers else browser.wait_for_event("serviceworker")
        assert worker.url == edge_channel.ORIGIN + "/background.js", worker.url
        assert worker.evaluate("enabledSites()") == [], "new extension should start disabled"
        assert server.channel.ask("bili") is None
        # Simulate Windows idle / locked states without inspecting or changing the real desktop.
        worker.evaluate("chrome.idle.queryState = async () => 'idle'")
        worker.evaluate("chrome.storage.local.set({enabled:{bili:true}})")
        pool = stack.enter_context(ThreadPoolExecutor(1))

        def subscribed(site):
            with server.channel.changed:
                return server.channel.waiting and site in server.channel.sites

        def ask(site):
            until = time.monotonic() + 15
            while not subscribed(site) and time.monotonic() < until:
                control.wait_for_timeout(40)
            assert subscribed(site), ("authenticated extension long poll did not connect", mode, site)
            future = pool.submit(server.channel.ask, site)
            while not future.done():
                control.wait_for_timeout(50)
            return future.result()

        for site, (_, _, _, canonical) in FEEDS.items():
            if site == "zhihu":
                assert server.channel.ask("zhihu") is None
                worker.evaluate("chrome.storage.local.set({enabled:{bili:true,zhihu:true,rednote:true}})")
            cards = ask(site)
            assert cards and len(cards) == 1 and cards[0]["url"] == canonical and cards[0]["excerpt"] == "", (site, cards, seen)
            reports.append(site)
        for mode in ("gate", "signed_out", "hidden"):
            assert ask("rednote") is None, mode
        mode = "visible"
        # Headless Chromium has no physical window manager. Supply window states while creating real background tabs.
        worker.evaluate("""async () => {
            const [window] = await chrome.windows.getAll({windowTypes:["normal"]});
            const createTab = chrome.tabs.create.bind(chrome.tabs);
            globalThis.fixtureWindows = [{...window, state:"minimized"}];
            globalThis.fixtureCalls = [];
            chrome.windows.getAll = async filter =>
                filter.windowTypes.join() === "normal" && !filter.populate ? fixtureWindows : [];
            chrome.tabs.create = async props => {
                fixtureCalls.push(["tab", props.windowId === window.id, props.active]); return createTab(props);
            };
            chrome.windows.create = chrome.windows.update = async () => { fixtureCalls.push(["window"]); throw Error(); };
        }""")
        assert ask("bili") and worker.evaluate("fixtureCalls") == [["tab", True, False]]
        worker.evaluate("fixtureWindows.unshift({...fixtureWindows[0],id:-123,state:'minimized'}); fixtureWindows[1].state='normal'")
        assert ask("bili") and worker.evaluate("fixtureCalls.at(-1)") == ["tab", True, False]
        worker.evaluate("""() => {
            const inject = chrome.scripting.executeScript.bind(chrome.scripting);
            chrome.scripting.executeScript = async options => {
                const frames = await inject(options);
                if (frames[0]?.result?.length) {
                    chrome.idle.queryState = async () => "locked";
                    chrome.scripting.executeScript = inject;
                }
                return frames;
            };
        }""")
        assert ask("bili") is None and worker.evaluate("chrome.idle.queryState(120)") == "locked"
        worker.evaluate("chrome.idle.queryState = async () => 'idle'")
        before = len(seen)
        worker.evaluate("fixtureWindows = []")
        assert ask("bili") is None and len(seen) == before
        assert worker.evaluate("fixtureCalls.length") == 3
        worker.evaluate("fixtureWindows = [{id:-123,incognito:true,state:'normal'}]")
        assert ask("bili") is None and worker.evaluate("fixtureCalls.length") == 3
        worker.evaluate("fixtureWindows = [{id:-123,incognito:false,state:'minimized'}]")
        worker.evaluate("chrome.idle.queryState = async () => 'locked'")
        assert ask("rednote") is None and len(seen) == before and worker.evaluate("fixtureCalls.length") == 3
        assert control.locator("#draft").input_value() == "还在编辑的草稿"
        assert len(browser.pages) == 1
        worker.evaluate("chrome.storage.local.set({enabled:{}})")
        assert worker.evaluate("enabledSites()") == []
    print(json.dumps({"browser": "isolated Chromium", "fixture_sites": reports, "source": "paired loopback",
                      "per_site_default_off": True, "sanitized_urls": True, "idle_unlocked": True,
                      "locked": "skipped", "signed_out_or_gated_or_hidden": "empty",
                      "minimized_only": "existing window, inactive tab", "window_updates": 0,
                      "no_window_or_only_private": "skipped", "normal_window_preferred": True,
                      "lock_while_reading": "result discarded",
                      "existing_draft_retained": True, "profile": "disposable", "personal_network_requests": 0}))


if __name__ == "__main__":
    main()
