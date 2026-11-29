import asyncio
from datetime import datetime, timezone
from importlib import import_module, reload
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace as Obj
import unittest
from unittest.mock import patch


package = ModuleType("_test_paimon_continuity")
package.__path__ = [str(Path(__file__).parent / "release" / "paimon-travel")]
sys.modules[package.__name__] = package
hooks = import_module(package.__name__ + ".continuity")


def incoming(text, event_id, owner="fixture"):
    return Obj(source=Obj(platform="qqbot", user_id=owner, chat_type="dm", chat_id=owner),
               message_id=event_id, message_type="text", text=text, media_urls=[], internal=False,
               raw_message={"id": event_id, "author": {"user_openid": owner}, "content": text})


class ContinuityTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"QQ_ALLOWED_USERS": "fixture"}))
        constants = ModuleType("hermes_constants")
        constants.get_hermes_home = lambda: self.folder
        self.enterContext(patch.dict(sys.modules, {constants.__name__: constants}))
        self.gateway = Obj(_is_user_authorized=lambda _: True)
        self.turn = 0

    async def chat(self, text, *, message=None, session="one", owner="fixture"):
        self.turn += 1
        event = incoming(text, message or str(self.turn), owner)
        hooks.capture_memory_turn(event, self.gateway)
        result = await asyncio.to_thread(hooks.memory_context, session, owner, text, "qqbot")
        return result["context"] if result else ""

    def fact_rows(self):
        from contextlib import closing
        with closing(sqlite3.connect(self.folder / "paimon-travel" / "continuity.sqlite3")) as db:
            return db.execute("SELECT topic,value,opinion FROM facts ORDER BY rowid").fetchall()

    async def test_recalled_on_another_day_and_new_session_after_module_restart(self):
        with patch.object(hooks, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 11, 25, tzinfo=timezone.utc)
            await self.chat("派蒙，我平时最喜欢喝茉莉花茶，下班回来总想来上一杯。")
            await self.chat("下雨了，街上的小猫都躲起来了。")
        reload(hooks)
        with patch.object(hooks, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 11, 28, tzinfo=timezone.utc)
            answer = await self.chat("茶铺新开了，帮我挑杯饮料吧。", session="two")
            self.assertIn("茉莉花茶", answer)
            self.assertIn("2026-11-25", answer)
            self.assertIn("茉莉花茶", await self.chat("还记得我最喜欢喝什么吗？", session="two"))
            self.assertNotIn("茉莉花茶", await self.chat("上次我说的谜底是什么？", session="two"))
        self.assertEqual(self.fact_rows(), [("drink", "茉莉花茶", "favorite")])

    async def test_correction_negation_forget_and_old_qq_redelivery(self):
        await self.chat("我最爱喝乌龙茶", message="old")
        await self.chat("不是乌龙茶，是茉莉花茶。")
        await self.chat("我不喜欢喝茉莉花茶了，现在更喜欢喝红茶。")
        self.assertEqual(self.fact_rows(), [("drink", "茉莉花茶", "dislike"), ("drink", "红茶", "prefer")])
        await self.chat("忘掉茉莉花茶这件事吧。")
        await self.chat("我最爱喝乌龙茶", message="old")
        await self.chat("忘掉我喜欢喝拿铁这件事吧。")
        self.assertEqual(self.fact_rows(), [("drink", "红茶", "prefer")])
        self.assertNotIn("茉莉花茶", await self.chat("还记得我喝什么吗？"))

    async def test_chat_name_and_shared_plan_are_separate(self):
        await self.chat("以后叫我小满就好。")
        await self.chat("我们说好了，下次一起去璃月看花灯。")
        self.assertIn("小满", await self.chat("早上好！"))
        self.assertIn("下次去璃月看花灯", await self.chat("我们上次约好要做什么？"))
        await self.chat("以后叫我小鹿吧。")
        self.assertNotIn("小满", await self.chat("你还记得我叫什么吗？"))
        await self.chat("忘掉我的昵称。")
        self.assertEqual([t for t, *_ in self.fact_rows()], ["plan"])

    async def test_optout_and_resume(self):
        await self.chat("我喜欢吃薄荷果冻。")
        await self.chat("我喜欢喝热可可。")
        await self.chat("以后别记我的口味了。")
        await self.chat("我喜欢吃草莓。")
        await self.chat("以后叫我小满吧。")
        self.assertEqual(self.fact_rows(), [("name", "小满", "name")])
        await self.chat("以后不要记录任何关于我的信息。")
        await self.chat("我喜欢看电影。")
        self.assertEqual(self.fact_rows(), [])
        await self.chat("恢复聊天记忆")
        await self.chat("我喜欢看电影。")
        self.assertEqual(self.fact_rows(), [("hobby", "看电影", "like")])

    async def test_no_quotes_guesswork_full_messages_or_sensitive_data(self):
        for msg in ("如果我喜欢咖啡，你会送什么？", "我喜欢喝奶茶吗？", "我喜欢喝奶茶，骗你的。",
                    "我朋友说我喜欢喝咖啡。", "我喜欢喝可乐，这句话别记。", "她说：“我喜欢吃椰子”。",
                    "我不确定我喜欢吃苹果。", "我喜欢吃降压药。", "我们约好明天一起去县医院。"):
            await self.chat(msg)
        self.assertEqual(self.fact_rows(), [])
        await self.chat("我喜欢吃苹果，忙的时候带一个出门。")
        self.assertEqual(self.fact_rows(), [("food", "苹果", "like")])
        db_bytes = (self.folder / "paimon-travel" / "continuity.sqlite3").read_bytes()
        for phrase in ("忙的时候", "县医院", "降压药", "fixture"):
            self.assertNotIn(phrase.encode(), db_bytes)

    async def test_owner_source_binding_and_profile_isolation(self):
        await self.chat("我喜欢吃苹果。")
        with patch.dict(os.environ, {"QQ_ALLOWED_USERS": "second"}):
            self.assertNotIn("苹果", await self.chat("你还记得我喜欢吃什么？", owner="second"))
        for change in ("raw", "allowlist", "group", "sender", "mismatch", "internal", "denied", "quote"):
            with self.subTest(change=change), patch.dict(os.environ):
                event = incoming("我喜欢吃葡萄。", "test-" + change)
                auth = self.gateway
                if change == "raw":
                    event.raw_message["author"]["user_openid"] = "other"
                elif change == "allowlist":
                    os.environ["QQ_ALLOWED_USERS"] = "fixture,second"
                elif change == "group":
                    event.source.chat_type = "group"
                elif change == "internal":
                    event.internal = True
                elif change == "denied":
                    auth = Obj(_is_user_authorized=lambda _: False)
                elif change == "quote":
                    event.reply_to_message_id = "another"
                hooks.capture_memory_turn(event, auth)
                result = hooks.memory_context("session", "other" if change == "sender" else "fixture",
                                              "different" if change == "mismatch" else event.text, "qqbot")
                self.assertIsNone(result)
        self.assertEqual(self.fact_rows(), [("food", "苹果", "like")])

    async def test_duplicate_delivery_and_restriction_on_one_named_value(self):
        await asyncio.gather(*(self.chat("我最喜欢喝桂花茶。", message="duplicate") for _ in range(6)))
        await self.chat("我喜欢喝红茶。")
        await self.chat("以后别记我喜欢桂花茶这件事。")
        await self.chat("我最喜欢喝桂花茶。")
        await self.chat("我喜欢喝绿茶。")
        self.assertEqual([(t, v) for t, v, _ in self.fact_rows()], [("drink", "红茶"), ("drink", "绿茶")])

    def test_history_import_is_atomic_dated_and_once_per_owner(self):
        folder = self.folder / "paimon-travel"
        source = [("h1", "我最喜欢的饮料是拿铁。", "2026-11-12"),
                  ("h2", "不是拿铁，是热可可。", "2026-11-13"),
                  ("h3", "我喜欢吃芒果。", "2026-11-14"),
                  ("h4", "忘掉芒果的事。", "2026-11-15"),
                  ("h5", "/测试，我喜欢吃橘子。", "2026-11-16"),
                  ("h6", "测试，我喜欢吃榴莲。", "2026-11-16"),
                  ("h7", "朋友说：“我喜欢吃柚子。”", "2026-11-16")]
        with self.assertRaises(ValueError):
            hooks.bootstrap_history(folder, "fixture", source + [("h8", "我喜欢喝奶茶。", "2026-11-01")])
        self.assertEqual(hooks.bootstrap_history(folder, "fixture", source)["status"], "imported")
        self.assertEqual(self.fact_rows(), [("drink", "热可可", "favorite")])
        self.assertEqual(hooks.bootstrap_history(folder, "fixture", iter(source))["status"], "already_imported")
        answer = hooks._remember(folder, "fixture", "receipt", "我平常喝什么？")
        self.assertIn("2026-11-13", answer)
        with self.assertRaises(ValueError):
            hooks.bootstrap_history(folder, "different", source)

    async def test_import_does_not_revive_a_live_deletion(self):
        await self.chat("忘掉我喜欢拿铁这件事。")
        status = hooks.bootstrap_history(self.folder / "paimon-travel", "fixture",
                                         [("history1", "我喜欢喝拿铁。", "2026-11-10")])
        self.assertEqual(status["status"], "live_state_exists")
        self.assertEqual(self.fact_rows(), [])

    async def test_topic_specific_recall_never_returns_unrelated_preferences(self):
        await self.chat("我最喜欢的颜色是浅蓝色。")
        await self.chat("我喜欢喝热可可。")
        answer = await self.chat("你还记得我喜欢什么颜色吗？")
        self.assertIn("浅蓝色", answer)
        self.assertNotIn("热可可", answer)
        self.assertEqual(await self.chat("我忘记带热可可了。"), await self.chat("我有热可可。"))

    async def test_gardening_and_beach_find_across_sessions_correction_and_forget(self):
        await self.chat("我今天把阳台那盆薄荷种活了，好高兴！")
        await self.chat("我旅行时在海边捡到了一块蓝色的石头。")
        await self.chat("朋友说，我今天把窗台那盆绿萝种活了。")
        reload(hooks)
        notes = await self.chat("我之前在阳台种的是什么？", session="new")
        self.assertIn("阳台·薄荷", notes)
        self.assertNotIn("石头", notes)
        self.assertIn("海边·蓝色石头", await self.chat("上回旅行捡到什么来着？", session="new"))
        await self.chat("不是薄荷，是罗勒。", session="new")
        self.assertIn("阳台·罗勒", await self.chat("阳台种的是什么？", session="new"))
        await self.chat("忘掉种罗勒的事吧。", session="new")
        self.assertEqual(self.fact_rows(), [("find", "海边·蓝色石头", "捡到")])
        self.assertNotIn("罗勒", await self.chat("我之前在阳台种的是什么？", session="new"))

    async def test_eight_recent_life_events_maximum(self):
        for plant in ("薄荷", "罗勒", "绿萝", "吊兰", "茉莉", "绣球", "草莓", "多肉", "向日葵"):
            await self.chat(f"我今天在窗台种下了一盆{plant}。")
        self.assertEqual(len(self.fact_rows()), 8)
        self.assertNotIn(("garden", "窗台·薄荷", "种下"), self.fact_rows())


if __name__ == "__main__":
    unittest.main()
