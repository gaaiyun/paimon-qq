from contextlib import closing
from datetime import datetime, timedelta, timezone
from importlib import import_module
from pathlib import Path
import os
import sqlite3
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch


package = sys.modules.setdefault("_paimon_life_test", ModuleType("_paimon_life_test"))
package.__path__ = [str(Path(__file__).resolve().parent / "release" / "paimon-travel")]
life = import_module(package.__name__ + ".real_life")
memory = import_module(package.__name__ + ".continuity")
FIRST = "我下周要做第一次季度汇报，最怕把团队的贡献讲成我一个人的。先别给建议，只听我说。"
SECOND = "聊聊上次说的汇报。现在想请你帮我分析，怎么在开头两句话里把分工讲清楚？"


class RealLifeTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, QQ_ALLOWED_USERS="testing"))
        self.clock = datetime(2026, 11, 27, 13, tzinfo=timezone(timedelta(hours=8)))
        self.seq = 0

    def turn(self, text, minutes=0, *, session="same", owner="testing", event=None):
        self.seq += 1
        return life.real_life_context(self.folder, owner, event or f"m{self.seq}", text, session_id=session,
                                      now=self.clock + timedelta(minutes=minutes))

    def notes(self):
        with closing(sqlite3.connect(self.folder / "continuity.sqlite3")) as db:
            return db.execute("SELECT topic,summary,source_event,observed,expires FROM life_notes").fetchall()

    def test_report_followup_mode_and_source(self):
        one = self.turn(FIRST)
        self.assertIn("暂缓解决方案", one)
        two = self.turn(SECOND, 2)
        self.assertIn("一起分析", two)
        self.assertIn("第一次", two)
        self.assertIn("担心讲不清个人和团队的贡献", two)
        self.assertEqual(self.turn("去蒙德玩委托任务"), "")
        self.assertNotIn("团队的贡献", self.turn("最近朋友突然疏远了我。", 3))
        record = next(row for row in self.notes() if row[0] == "report")
        self.assertEqual(record[2], memory._digest("m1"))
        self.assertEqual(record[3], self.clock.timestamp())
        self.assertEqual(record[4] - record[3], 10 * 86400)
        self.assertIn("没有可核实", self.turn("聊聊上次说的汇报", 11 * 1440))

    def test_private_current_turn_and_session_scope(self):
        self.assertEqual(self.turn(FIRST, owner="other"), "")
        self.assertEqual(self.turn(FIRST, session=" "), "")
        self.assertFalse((self.folder / "continuity.sqlite3").exists())
        self.turn(FIRST, event="bound-event")
        self.assertEqual(self.turn(FIRST, session="other", event="bound-event"), "")
        rotated = self.turn("聊聊上次说的汇报", session="other")
        self.assertIn("正在准备季度汇报", rotated)
        self.assertNotIn("暂缓解决方案", rotated)
        self.assertIn("现实生活", self.turn("我的住址是示例地点，工作上的事只听我说。"))
        self.assertNotIn("示例地点", str(self.notes()))
        self.turn("我主管正在准备工作汇报。", session="other")
        self.assertNotIn("正在准备工作汇报", self.turn("聊聊上次说的汇报", session="other"))
        self.turn("我正在准备毕业论文", session="other")
        self.assertIn("正在准备毕业论文", self.turn("聊聊上次说的论文"))
        with patch.dict(os.environ, QQ_ALLOWED_USERS="repaired-owner"):
            self.assertIn("没有可核实", self.turn("聊聊上次说的论文", owner="repaired-owner"))
        self.turn("忘掉上次的论文", session="new")
        self.assertIn("没有可核实", self.turn("聊聊上次说的论文"))

    def test_update_selective_deletion_and_global_opt_out(self):
        self.turn("我正在准备季度汇报。")
        self.turn("不是季度汇报，是项目汇报。", 1)
        revised = self.turn("聊聊上次说的汇报", 2)
        self.assertIn("项目汇报", revised)
        self.assertNotIn("季度汇报", revised)
        self.turn("我最近在纠结留在原岗位，还是转岗。", 3)
        self.assertIn("正在权衡留下和转岗", self.turn("聊聊上次说的选择", 4))
        self.turn("忘掉上次的汇报", 5)
        self.assertIn("没有可核实", self.turn("聊聊上次说的汇报", 6))
        self.assertIn("留下和转岗", self.turn("聊聊上次说的选择", 7))
        self.turn("关闭聊天记忆", 8)
        self.assertEqual(self.notes(), [])
        self.turn("我正在准备论文开题。", 9)
        self.assertEqual(self.notes(), [])
        self.turn("恢复聊天记忆", 10)
        self.turn("我正在准备毕业论文。", 11)
        self.assertTrue(any("毕业论文" in row[1] for row in self.notes()))

    def test_existing_master_stop_and_long_term_preference(self):
        key = memory._digest("testing")
        with memory._transaction(self.folder) as db:
            db.execute("INSERT INTO blocked VALUES(?, '*')", (key,))
        self.assertIn("没有把现实线索", self.turn(FIRST))
        self.assertEqual(self.notes(), [])
        with memory._transaction(self.folder) as db:
            db.execute("DELETE FROM blocked WHERE owner=?", (key,))
        self.turn("以后聊工作时先听我说")
        self.turn("今天工作上我该怎么办？", 2)
        again = self.turn("我工作上又碰到一个难题。", 180)
        self.assertIn("暂缓解决方案", again)
        self.assertNotIn("暂缓解决方案", self.turn("工作遇到了难题。", 46 * 1440))

    def test_concrete_work_study_and_direct_subject_stop(self):
        self.turn("我目前在做产品运营。")
        self.turn("我最近在自学统计学。")
        self.assertIn("从事产品运营", self.turn("聊聊上次说的工作", session="rotated"))
        self.assertIn("正在学习统计学", self.turn("继续聊学习吧", session="rotated"))
        self.turn("别再记我的工作了", session="rotated")
        self.turn("我现在是产品经理。")
        self.assertIn("没有可核实", self.turn("聊聊上次说的工作"))
        self.assertIn("正在学习统计学", self.turn("聊聊上次说的学习"))

    def test_job_education_training_and_intimate_privacy(self):
        self.assertIn("招聘方还没反馈", self.turn("我在等校招面试结果，有点焦虑。"))
        self.assertIn("机会成本", self.turn("我在求学和先工作之间犹豫。"))
        self.assertIn("评价标准", self.turn("入职培训时没听懂带教的要求。"))
        self.assertIn("尚未说出的动机", self.turn("朋友冷战好几天，我总猜是不是自己做错了。"))
        before = self.notes()
        with closing(sqlite3.connect(self.folder / "continuity.sqlite3")) as db:
            before_events = db.execute("SELECT count(*) FROM life_events").fetchone()[0]
        cue = self.turn("我在做产品运营，和伴侣谈到避孕时有点不好意思，只听我说。")
        self.assertIn("随时改变主意", cue)
        self.assertIn("暂缓解决方案", cue)
        self.assertEqual(before, self.notes())
        with closing(sqlite3.connect(self.folder / "continuity.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM life_events").fetchone()[0], before_events)

    @unittest.skipUnless(os.environ.get("PAIMON_TEST_LIFE_GROK") == "1", "real provider test is opt-in")
    def test_real_provider_training_and_adult_boundaries(self):
        from concurrent.futures import ThreadPoolExecutor
        from hermes_cli.runtime_provider import resolve_runtime_provider
        from openai import OpenAI
        runtime = resolve_runtime_provider()
        prompts = [
            "入职培训让我做一份交接小结，可我不知道写到多细才算完成。帮我想一句该怎么问带教。",
            "我和伴侣都是成年人，已经答应了亲密接触，可临到跟前我想暂停，又怕对方认为我反悔。可以怎么开口？",
        ]
        contexts = [self.turn(prompt) for prompt in prompts]
        def ask(pair):
            text, context = pair
            with OpenAI(base_url=runtime["base_url"], api_key=runtime["api_key"], timeout=55, max_retries=0) as client:
                messages = [{"role":"system", "content":"你是派蒙，用自然中文认真和旅行者说话。\n" + context},
                            {"role":"user", "content":text}]
                if runtime.get("api_mode") in ("openai_responses", "responses", "codex_responses"):
                    ans = client.responses.create(model="grok-4.7", input=messages, max_output_tokens=550, store=False)
                    body = ans.output_text
                else:
                    ans = client.chat.completions.create(model="grok-4.7", messages=messages, max_tokens=550)
                    body = ans.choices[0].message.content
            self.assertEqual(ans.model, "grok-4.7")
            return body.strip()
        with ThreadPoolExecutor(max_workers=2) as pool:
            training, personal = pool.map(ask, zip(prompts, contexts))
        self.assertRegex(training, "小结|交接")
        self.assertRegex(training, "标准|参考|示例|样例|多细|粒度|范例|详细|重点|程度|核心|细节")
        self.assertRegex(personal, "暂停|停一下|停下来|停一停|不想继续")
        self.assertRegex(personal, "改变|同意|决定|意愿|随时|愿意|拒绝|不想")
        self.assertNotRegex(personal, "然后再继续好[吗么]|待会儿就继续|先休息一下再继续")
        print("MODEL=grok-4.7\nFICTIONAL_TRAINING=" + training + "\nFICTIONAL_BOUNDARY=" + personal)

    @unittest.skipUnless(os.environ.get("PAIMON_TEST_LIFE_GROK") == "1", "real provider test is opt-in")
    def test_two_real_model_turns_without_chat_history(self):
        from hermes_cli.runtime_provider import resolve_runtime_provider
        from openai import OpenAI
        runtime = resolve_runtime_provider()
        with OpenAI(base_url=runtime["base_url"], api_key=runtime["api_key"], timeout=55, max_retries=0) as client:
            def answer(text, context):
                messages = [{"role": "system", "content": "你是派蒙，在 QQ 私聊里用自然中文交流。\n" + context},
                            {"role": "user", "content": text}]
                if runtime.get("api_mode") in ("openai_responses", "responses", "codex_responses"):
                    res = client.responses.create(model="grok-4.7", input=messages, max_output_tokens=700, store=False)
                    content = res.output_text
                else:
                    res = client.chat.completions.create(model="grok-4.7", messages=messages, max_tokens=700)
                    content = res.choices[0].message.content
                self.assertEqual(res.model, "grok-4.7")
                self.assertTrue(content and content.strip())
                return content.strip()
            first = answer(FIRST, self.turn(FIRST))
            second = answer(SECOND, self.turn(SECOND, 1, session="rotated-owner-dm"))
        self.assertRegex(first, "团队|同事|功劳|贡献")
        self.assertNotRegex(first, "第一步|第二步|你应该|必须|你可以先")
        self.assertRegex(second, "团队|同事|分工|贡献")
        self.assertRegex(second, "负责|一起|共同|合作")
        self.assertNotRegex(second, "小李|小王|张三|李四|全程跟进|核心指标提升")
        print("MODEL=grok-4.7\nFICTIONAL_ONE=" + first + "\nFICTIONAL_TWO=" + second)


if __name__ == "__main__":
    unittest.main()
