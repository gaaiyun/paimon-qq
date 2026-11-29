from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from paimon_journal import handle_journal, matches_journal, record_story


UTC = timezone.utc
BEFORE = datetime(2026, 11, 27, 15, 59, 59, tzinfo=UTC)
AFTER = BEFORE + timedelta(seconds=1)


class PrivatePostsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name, "private")

    def turn(self, key, phrase, *, owner="bot1:alice", now=BEFORE, event=None):
        return handle_journal(self.directory, owner, key, phrase, now=now, story_event=event)

    def test_ordinary_chat_falls_through_without_creating_files(self):
        for phrase in ("你好呀", "旅行手账", "不是让你发条说说", "复制说说到第三方", "journalist"):
            self.assertFalse(matches_journal(phrase))
            self.assertIsNone(self.turn("a", phrase))
        self.assertIsNone(self.turn("a", "交付委托", event="unknown"))
        self.assertFalse(self.directory.exists())

    def test_empty_reads_and_help_do_not_use_a_daily_slot(self):
        self.assertIn("空着", self.turn("0", "今日动态"))
        self.assertIn("空着", self.turn("1", "过去动态"))
        self.assertIn("空着", self.turn("2", "复制说说"))
        self.assertIn("粘贴发表", self.turn("3", "发到QQ空间"))
        written = self.turn("4", "写条说说：今天面试通过了！")
        self.assertIn("仅此私聊", written)
        self.assertIn("好消息", written)
        self.assertNotIn("面试", written)
        self.assertIn("已经留过", self.turn("5", "发条说说 饿了"))
        self.assertEqual(written, self.turn("6", "今日动态"))
        self.assertEqual(written, self.turn("7", "查看上条"))
        self.assertEqual(written.split("\n", 1)[1], self.turn("8", "复制说说"))

    def test_queries_and_writes_are_idempotent_across_midnight(self):
        empty = self.turn("empty", "今日说说")
        first = self.turn("one", "写条动态")
        refused = self.turn("two", "写条说说")
        self.assertIn("11-27", first)
        self.assertEqual(self.turn("one", "写条动态", now=AFTER), first)
        self.assertEqual(self.turn("two", "写条动态", now=AFTER), refused)
        self.assertEqual(self.turn("empty", "今日动态", now=AFTER), empty)
        self.assertIn("空着", self.turn("again", "今日动态", now=AFTER))
        self.assertEqual(first, self.turn("last", "上条说说", now=AFTER))
        second = self.turn("fresh", "写条动态", now=AFTER)
        self.assertIn("11-28", second)
        self.assertNotEqual(first.split("\n", 1)[1], second.split("\n", 1)[1])

    def test_owners_are_isolated_even_if_event_ids_overlap(self):
        self.turn("one", "写条说说 开心，给棉花星球留个纪念", owner="bot1:alice")
        for owner in ("bot1:bob", "bot2:alice"):
            self.assertIn("空着", self.turn("a", "上条动态", owner=owner))
            other = self.turn("one", "写条说说 今天不开心", owner=owner)
            self.assertIn("地图先卷起来", other)
            self.assertNotIn("棉花星球", other)
        self.assertIn("好消息", self.turn("b", "复制动态"))
        with closing(sqlite3.connect(self.directory / "travel_posts.sqlite3")) as db:
            stored = "\n".join(db.iterdump())
        for private_text in ("棉花星球", "bot1:alice", "今天不开心"):
            self.assertNotIn(private_text, stored)

    def test_story_events_are_quiet_if_today_is_populated(self):
        first = self.turn("story-1", "喂派蒙薄荷果冻", event="snack")
        self.assertIn("薄荷果冻", first)
        self.assertEqual(first, self.turn("story-1", "喂派蒙薄荷果冻", event="snack"))
        self.assertIsNone(self.turn("story-2", "交付委托", event="commission"))
        self.assertIsNone(self.turn("story-2", "交付委托", event="commission", now=AFTER))
        second = self.turn("story-3", "交付委托", event="hill", now=AFTER)
        self.assertIn("日落果", second)

    def test_silent_hook_can_be_retried_and_failed_storage_is_contained(self):
        args = self.directory, "bot1:alice", "game-1", "river"
        self.assertTrue(record_story(*args, now=BEFORE))
        self.assertTrue(record_story(*args, now=AFTER))
        self.assertIn("薄荷", self.turn("read", "今日动态"))
        self.assertFalse(record_story(self.directory, "bot1:alice", "game-2", "snack", now=BEFORE))
        self.assertIn("空着", self.turn("empty", "今日动态", now=AFTER))
        self.assertFalse(record_story(self.directory, "bot1:alice", "bad", "made-up", now=AFTER))
        with self.assertLogs("paimon_journal", level="WARNING"):
            self.assertFalse(record_story(self.directory / "travel_posts.sqlite3", "bot1:alice", "bad", "river"))

    def test_concurrent_distinct_messages_keep_one_post_and_replay(self):
        keys = [str(i) for i in range(12)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            replies = list(pool.map(lambda key: self.turn(key, "写条说说"), keys))
        self.assertEqual(sum("已经留过" not in r for r in replies), 1)
        self.assertEqual(replies, [self.turn(key, "写条说说", now=AFTER) for key in keys])
        with closing(sqlite3.connect(self.directory / "travel_posts.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM posts").fetchone(), (1,))

    def test_history_paging_and_english_input(self):
        for i in range(7):
            date = AFTER + timedelta(days=i)
            reply = self.turn(str(i), "JOURNAL WRITE I passed!", now=date)
            self.assertIn("Good news" if i % 2 == 0 else "gold star", reply)
        history = self.turn("history", "journal history", now=date)
        older = self.turn("p2", "journal history 2", now=date)
        self.assertIn("journal history 2", history)
        self.assertNotIn("2026-11-28", history)
        self.assertIn("2026-11-28", older)
        self.assertNotIn("journal history 3", older)
        self.assertEqual(self.turn("copy", "journal copy", now=date), reply.split("\n", 1)[1])

    def test_invalid_identity_clock_and_topic(self):
        with self.assertRaises(ValueError):
            self.turn("", "写条说说")
        with self.assertRaises(ValueError):
            self.turn("one", "写条说说", owner="")
        with self.assertRaises(ValueError):
            self.turn("one", "写条说说", now=BEFORE.replace(tzinfo=None))
        self.assertIn("仅此私聊", self.turn("one", "写条说说"))


if __name__ == "__main__":
    unittest.main()
