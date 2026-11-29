from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent / "release" / "paimon-travel"))
import companion_needs as needs


class CompanionNeedsTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", QQ_ALLOWED_USERS="traveler"))
        self.now = datetime(2026, 11, 1, 9, tzinfo=timezone(timedelta(hours=8)))

    def observe(self, text, minute=0, event=None, **kwargs):
        return needs.observe_turn(self.folder, "traveler", event or f"turn-{minute}", text,
                                  now=self.now + timedelta(minutes=minute), **kwargs)

    def claim(self, minute, allowed=True):
        return needs.claim_nudge(self.folder, "traveler", allow_proactive=allowed,
                                 now=self.now + timedelta(minutes=minute))

    def test_owner_binding_and_first_contact(self):
        self.assertIsNone(self.claim(60))
        for binding in ("", "*", "traveler,other", "other"):
            with self.subTest(binding=binding), patch.dict("os.environ", QQ_ALLOWED_USERS=binding):
                self.assertEqual(self.observe("你这个废物"), "")
                self.assertIsNone(self.claim(60))
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertIn("还不饿", self.observe("派蒙，你饿了吗？"))
        self.assertIsNone(self.claim(300))

    def test_literal_scolding_and_care(self):
        for text in ("派蒙，你真是个废物！", "派蒙，闭嘴。", "派蒙，你今天真的有点烦人。"):
            with self.subTest(text=text):
                self.assertEqual(needs._intent(text), "hurt")
        for text in ("我同事说，你真是个废物。", "怎么回答「你真是个废物」？", "派蒙，帮我处理垃圾",
                     "派蒙，你不是废物", "我真是没用", "派蒙，别说自己是废物", "你这个小笨蛋～",
                     "派蒙是应急食品，哈哈", "开玩笑的，派蒙你笨死了", "如果你说闭嘴会怎样"):
            with self.subTest(text=text):
                self.assertNotEqual(needs._intent(text), "hurt")
        self.assertIn("有点重", self.observe("你真是个废物！"))
        self.assertEqual(self.observe("我同事说，抱抱你", 1), "")
        self.assertIn("舒服多了", self.observe("刚才话说重了，抱抱你。", 2))
        self.assertIsNone(self.claim(10))
        self.assertIn("和平时一样", self.observe("派蒙，心情怎么样？", 12))

    def test_ordinary_feeding_and_game_boundary(self):
        for text in ("请你吃块饼干", "派蒙，给你一颗日落果。", "我给你带了块蛋糕", "这个苹果给你吃",
                     "派蒙，分你一点摩拉肉", "我递给你一串三彩团子", "给你一份我做的炸萝卜丸子",
                     "分你一根鸡腿", "来，吃块薄饼"):
            with self.subTest(text=text):
                self.assertEqual(needs._intent(text), "fed")
        for text in ("我吃了块饼干", "我吃个苹果", "我不给你苹果", "给朋友送苹果", "她说：给你一份点心！",
                     "不给你吃", "给你吃饼干？", "下次请你吃个苹果", "我没吃午饭", "给你一个任务", "我自己吃鸡腿"):
            with self.subTest(text=text):
                self.assertNotIn(needs._intent(text), ("fed", "missed"))
        self.observe("咱们赶了半天路，午饭还没吃呢。")
        self.assertIn("有点饿", self.observe("派蒙，饿不饿？", 1))
        self.assertIn("吃饱了", self.observe("派蒙，给你一块饼干！", 2))
        self.assertIn("还不饿", self.observe("派蒙，饿了吗", 3))
        self.assertEqual(self.observe("喂派蒙薄荷果冻", 4), "")
        self.assertIn("吃饱了", self.observe("喂派蒙薄荷果冻", 4, game_snack=True))

    def test_hunger_by_time_or_activity(self):
        self.observe("今天从哪里出发")
        self.observe("我们聊聊地图", 5)
        self.assertIsNone(self.claim(280))
        self.assertEqual(self.claim(300)["kind"], "hungry")
        self.observe("请你吃块饼干", 301)
        for minute in range(302, 311):
            self.observe("好呀", minute)
        self.assertIn("还不饿", self.observe("派蒙，饿不饿", 312))
        self.assertIn("有点饿", self.observe("派蒙，饿不饿", 347))

    def test_traditional_followup_and_confirmed_nudge_rotation(self):
        for text, expected in (("給你一塊餅乾", "fed"), ("先別主動找我", "muted"), ("我陪著你", "recovered"),
                               ("剛才為什麼來找我？", "last_contact?"), ("她說：給你一塊餅乾", "")):
            self.assertEqual(needs._intent(text), expected)
        notes = []
        for day, delivered in enumerate((False, True, True)):
            start = day * 1440
            self.observe("派蒙，你今天真的有點煩人", start)
            claim = self.claim(start + 7)
            notes.append(claim["text"])
            needs.confirm_nudge(self.folder, "traveler", claim["token"], delivered=delivered,
                                now=self.now + timedelta(minutes=start + 8))
            self.observe("我陪著你", start + 10)
        self.assertEqual(notes[0], notes[1])
        self.assertNotEqual(notes[1], notes[2])

    def test_journey_evidence_and_minimum_gaps(self):
        self.assertEqual(self.observe("我自己没吃午饭。"), "")
        self.assertIsNone(self.claim(20))
        self.assertIn("同行", self.observe("咱们赶了半天路，午饭还没吃呢。", 25))
        self.assertIsNone(self.claim(44))
        self.assertEqual(self.claim(45)["kind"], "hungry")

    def test_status_questions_and_passive_chat(self):
        self.observe("派蒙，你今天真的有点烦人。")
        self.assertEqual(self.observe("帮我算一下，17 乘 12", 5), "")
        self.assertIn("坐一会儿", self.observe("派蒙，在吗？", 7))
        self.assertIsNone(self.claim(20))
        self.assertIn("还有一点扎心", self.observe("派蒙，聊聊", 25))
        self.assertIn("和平时一样", self.observe("心情怎么样", 121))

    def test_hurt_expires_without_contact(self):
        self.observe("派蒙，你真烦人。")
        self.assertIsNone(self.claim(121))

    def test_followup_uses_the_confirmed_contact_and_its_resolution(self):
        original = self.folder
        for kind, message, care, initial, settled in (
            ("hungry", "咱们赶了半天路，午饭还没吃呢。", "分你一点摩拉肉", "肚子饿", "已经分了吃的"),
            ("seek", "派蒙，你今天真的有点烦人。", "刚才话说重了，抱抱你。", "想一起坐坐", "已经缓过来"),
        ):
            for status in (True, False, None):
                with self.subTest(kind=kind, status=status), tempfile.TemporaryDirectory(dir=original) as folder:
                    self.folder = Path(folder)
                    self.observe(message)
                    claim = self.claim(25)
                    self.assertIn("没有能确认", self.observe("你刚才为什么来找我？", 26))
                    acknowledged_at = self.now + timedelta(minutes=27)
                    self.assertTrue(needs.confirm_nudge(self.folder, "traveler", claim["token"],
                                                        delivered=status, now=acknowledged_at))
                    after = self.observe("我来了，刚刚找我怎么啦？", 28)
                    if status is not True:
                        self.assertIn("没有能确认", after)
                        continue
                    self.assertIn(initial, after)
                    self.observe(care, 29)
                    self.assertIn(settled, self.observe("你刚才为什么来找我？", 30))
                    self.assertIn("隔了很久", self.observe("刚刚找我怎么啦？", 760))
        self.folder = original

    def test_followup_after_automatic_recovery_and_legacy_state(self):
        self.observe("派蒙，你真烦人。")
        token = self.claim(7)["token"]
        needs.confirm_nudge(self.folder, "traveler", token, delivered=True, now=self.now + timedelta(minutes=8))
        self.assertIn("已经缓过来", self.observe("你刚才为什么来找我？", 121))
        # The earlier release only retained claim outcome. It cannot supply a
        # reason for an old receipt, and upgrading must preserve the companion.
        with closing(sqlite3.connect(self.folder / needs._STORE)) as db, db:
            db.execute("DROP TABLE nudge_details")
        self.assertIn("没有能确认", self.observe("刚刚找我怎么啦？", 122))
        self.assertIsNone(self.claim(125))

    def test_reopen_in_new_process_and_confirm_server_outcome(self):
        script = (
            "from datetime import datetime; import sys; sys.path.insert(0,sys.argv[1]); "
            "from companion_needs import claim_nudge; "
            "claim=claim_nudge(sys.argv[2], 'traveler', allow_proactive=True, now=datetime.fromisoformat(sys.argv[3])); "
            "print(claim['token'] if claim else '')"
        )
        for outcome, label in ((True, "sent"), (False, "failed")):
            with self.subTest(label=label), tempfile.TemporaryDirectory(dir=self.folder) as folder:
                needs.observe_turn(folder, "traveler", "verified-message", "派蒙，你真烦人", now=self.now)
                command = [sys.executable, "-B", "-c", script, str(Path(needs.__file__).parent), folder,
                           (self.now + timedelta(minutes=6)).isoformat()]
                token = subprocess.check_output(command, text=True).strip()
                self.assertRegex(token, "^[a-f0-9]{32}$")
                self.assertEqual(subprocess.check_output(command, text=True).strip(), "")
                self.assertTrue(needs.confirm_nudge(folder, "traveler", token, delivered=outcome))
                with closing(sqlite3.connect(Path(folder) / needs._STORE)) as db:
                    self.assertEqual(db.execute("SELECT outcome FROM nudges").fetchone()[0], label)

    def test_silence_can_be_requested_then_lifted(self):
        self.observe("派蒙，你今天真的有点烦人。")
        self.assertIn("清静", self.observe("先别主动找我", 3))
        self.assertIsNone(self.claim(14))
        self.assertIn("照常", self.observe("可以再来找我啦", 15))
        self.assertIsNone(self.claim(20))
        self.assertEqual(self.claim(21)["kind"], "seek")

    def test_quiet_hours_stale_activity_and_opt_in(self):
        self.now = self.now.replace(hour=21, minute=50)
        self.observe("咱们午饭还没吃")
        self.assertIsNone(self.claim(21))
        self.assertIsNone(self.claim(600))
        self.assertIsNone(self.claim(611, allowed=False))
        self.assertIsNone(self.claim(611, allowed="yes"))
        self.assertEqual(self.claim(611)["kind"], "hungry")
        self.assertIsNone(self.claim(1440))

    def test_replay_restart_and_concurrent_claim(self):
        self.observe("派蒙，你真烦人", event="one-off")
        self.assertIn("有点重", self.observe("其他文字", 5, "one-off"))
        self.assertIsNone(self.claim(5))
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(self.claim, [6] * 4))
        claims = [result for result in results if result]
        self.assertEqual(len(claims), 1)
        self.assertIsNone(self.claim(7))
        token = claims[0]["token"]
        self.assertFalse(needs.confirm_nudge(self.folder, "other", token, delivered=True))
        self.assertTrue(needs.confirm_nudge(self.folder, "traveler", token, delivered=None))
        self.assertFalse(needs.confirm_nudge(self.folder, "traveler", token, delivered=True))
        with closing(sqlite3.connect(self.folder / needs._STORE)) as db:
            self.assertEqual(db.execute("SELECT outcome FROM nudges").fetchone(), ("uncertain",))
            self.assertEqual(db.execute("SELECT turns FROM companion").fetchone(), (1,))
        self.assertIsNone(self.claim(8))
        self.observe("给你一块饼干", 9)
        self.observe("派蒙，你真烦人", 10)
        self.assertIsNone(self.claim(30))
        data = (self.folder / needs._STORE).read_bytes()
        for private in ("你真烦人", "one-off", "traveler"):
            self.assertNotIn(private.encode(), data)


if __name__ == "__main__":
    unittest.main()
