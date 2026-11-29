"""Exercise the worker's real SQLite lifecycle with a network-free QQ fixture."""

from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch


sys.path.insert(0, str(Path(__file__).resolve().parent / "release" / "paimon-travel"))
import companion_needs as needs
import nudge_worker as worker


class WorkerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "paimon-travel"
        self.clock = datetime(2026, 11, 3, 11, tzinfo=timezone(timedelta(hours=8)))
        self.enterContext(patch.dict("os.environ", HERMES_HOME=str(self.root), QQ_ALLOWED_USERS="test-owner"))
        self.enterContext(patch.object(needs, "_timestamp", side_effect=lambda now: (now or self.clock).timestamp()))
        self.send = AsyncMock(return_value=SimpleNamespace(success=True, raw_response={"id": "official-test-id"}))
        self.adapter = SimpleNamespace(_allow_from=["test-owner"], _is_dm_intake_allowed=lambda owner: owner == "test-owner",
                                       _send_c2c_text=self.send)
        self.client = MagicMock()
        cfg = SimpleNamespace(platforms={"qqbot": object()})
        self.enterContext(patch.dict(sys.modules, {
            "dotenv": SimpleNamespace(load_dotenv=lambda path: False),
            "gateway.config": SimpleNamespace(Platform=SimpleNamespace(QQBOT="qqbot"), load_gateway_config=lambda: cfg),
            "gateway.platforms.qqbot.adapter": SimpleNamespace(QQAdapter=lambda cfg: self.adapter),
            "httpx": SimpleNamespace(AsyncClient=self.client),
        }))
        self.gateway()

    def gateway(self, *, state="connected", busy=0):
        (self.root / "gateway_state.json").write_text(json.dumps({
            "platforms": {"qqbot": {"state": state}}, "active_agents": busy,
        }), encoding="utf8")

    def seed(self, text="派蒙，你今天真的有点烦人。"):
        needs.observe_turn(self.folder, "test-owner", "m1", text, now=self.clock - timedelta(minutes=25))

    async def run_worker(self, check_only=False):
        with redirect_stdout(StringIO()) as output:
            await worker.main(check_only=check_only)
        return output.getvalue().strip()

    def outcomes(self):
        with closing(sqlite3.connect(self.folder / needs._STORE)) as db:
            return db.execute("SELECT token,outcome FROM nudges").fetchall()

    async def test_accepted_hunger_uses_official_text_and_consumes_receipt(self):
        self.seed("咱们赶了半天路，午饭还没吃呢。")
        self.assertEqual(await self.run_worker(), "QQ companion hungry accepted")
        self.send.assert_awaited_once_with("test-owner", needs._NUDGE["hungry"][0], reply_to=None)
        self.client.assert_called_once_with(timeout=25, follow_redirects=False, trust_env=False)
        [(token, outcome)] = self.outcomes()
        self.assertRegex(token, "^[a-f0-9]{32}$")
        self.assertEqual(outcome, "sent")
        self.assertEqual(await self.run_worker(), "")
        self.assertEqual(self.send.await_count, 1)

    async def test_official_refusal(self):
        self.seed()
        self.send.side_effect = RuntimeError("QQ Bot API error [403]: mock denial")
        self.assertEqual(await self.run_worker(), "QQ companion seek declined")
        self.assertEqual(self.outcomes()[0][1], "failed")
        self.assertEqual(await self.run_worker(), "")
        self.assertEqual(self.send.await_count, 1)

    async def test_bad_receipts_are_unconfirmed_and_never_retried(self):
        cases = [SimpleNamespace(success=True, message_id="synthetic-only", raw_response={}),
                 SimpleNamespace(success=True, raw_response={"id": " "}),
                 SimpleNamespace(success=False, raw_response={"id": "not-accepted"}),
                 TimeoutError("response lost"), RuntimeError("QQ Bot API error [503]")]
        for index, result in enumerate(cases):
            with self.subTest(index=index):
                # Start each scenario with its own isolated store.
                with tempfile.TemporaryDirectory(dir=self.root) as root, patch.dict("os.environ", HERMES_HOME=root):
                    (Path(root) / "gateway_state.json").write_bytes((self.root / "gateway_state.json").read_bytes())
                    self.folder = Path(root) / "paimon-travel"
                    self.seed()
                    self.send.reset_mock()
                    self.send.side_effect = result if isinstance(result, Exception) else None
                    self.send.return_value = result
                    self.assertEqual(await self.run_worker(), "QQ companion seek unconfirmed")
                    self.assertEqual(self.outcomes()[0][1], "uncertain")
                    self.assertEqual(await self.run_worker(), "")
                    self.assertEqual(self.send.await_count, 1)

    async def test_user_silence_and_care_prevent_worker_contact(self):
        self.seed()
        needs.observe_turn(self.folder, "test-owner", "m2", "先别主动找我", now=self.clock - timedelta(minutes=8))
        self.assertEqual(await self.run_worker(), "")
        needs.observe_turn(self.folder, "test-owner", "m3", "可以再来找我啦", now=self.clock - timedelta(minutes=7))
        needs.observe_turn(self.folder, "test-owner", "m4", "刚才话说重了，抱抱你", now=self.clock - timedelta(minutes=6))
        self.assertEqual(await self.run_worker(), "")
        self.assertEqual(self.outcomes(), [])
        self.client.assert_not_called()
        self.send.assert_not_awaited()

    async def test_binding_gateway_and_readiness(self):
        self.seed()
        self.assertIn("ready", await self.run_worker(check_only=True))
        for kwargs in ({"state": "disconnected"}, {"busy": 1}):
            self.gateway(**kwargs)
            self.assertEqual(await self.run_worker(), "")
            with self.assertRaises(RuntimeError):
                await self.run_worker(check_only=True)
        self.gateway()
        self.adapter._allow_from = ["someone-else"]
        with self.assertRaises(RuntimeError):
            await self.run_worker()
        self.assertEqual(self.outcomes(), [])
        self.client.assert_not_called()
        self.send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
