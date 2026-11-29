from importlib import import_module
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch

pkg = ModuleType("qq_companion_profile_qa")
pkg.__path__ = [str(Path(__file__).parent / "release/paimon-travel")]
sys.modules[pkg.__name__] = pkg
profile = import_module(pkg.__name__ + ".personal_profile")
talk = import_module(pkg.__name__ + ".private_talk")
documents = import_module(pkg.__name__ + ".document_context")


class ProfileAndPrivateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.enterContext(patch.dict(os.environ, {"QQ_ALLOWED_USERS":"one"}))
        self.rows = [{"id":"study-example","topic":"求学","tags":["论文","研究","毕业"],
                      "fact":"曾在虚构例子中比较两种研究方法。","source_title":"练习笔记",
                      "source_kind":"obsidian","source_date":"2026-09-01","as_of":"2026-09-01"}]

    def test_selection_attribution_edit_and_forget_survive_import(self):
        self.assertEqual(profile.import_seed(self.folder,"one",self.rows),1)
        self.assertEqual(profile.import_seed(self.folder,"one",self.rows),0)
        ctx,_ = profile.context(self.folder,"one","聊聊论文")
        self.assertIn("练习笔记",ctx)
        self.assertNotIn("练习笔记",profile.context(self.folder,"one","怎么煎荷包蛋")[0])
        self.assertIn("study-example",profile.manage(self.folder,"one",profile.classify("查看我的记忆库")))
        profile.manage(self.folder,"one",profile.classify("更正档案 study-example：目前已经完成研究方法的比较。"))
        self.assertEqual(profile.import_seed(self.folder,"one",self.rows),0)
        self.assertIn("已经完成",profile.context(self.folder,"one","去年那篇论文")[0])
        profile.manage(self.folder,"one",profile.classify("忘掉档案 study-example"))
        self.assertEqual(profile.import_seed(self.folder,"one",self.rows),0)
        self.assertFalse(profile.context(self.folder,"one","论文")[0])
        with self.assertRaises(ValueError):
            profile.import_seed(self.folder,"another",self.rows)

    def test_global_forget_and_scoped_erasure(self):
        profile.import_seed(self.folder,"one",self.rows)
        _,handled = profile.context(self.folder,"one","忘掉我的论文")
        self.assertTrue(handled)
        self.assertEqual(profile.import_seed(self.folder,"one",self.rows),0)
        self.assertNotIn(self.rows[0]["fact"].encode(),(self.folder/"personal_profile.sqlite3").read_bytes())

    def test_school_choice_and_automatic_file_lookup(self):
        question = "结合我以前的经历，你觉得我该怎么选学校？"
        home = self.folder
        directory = home/"paimon-travel"
        profile.import_seed(directory,"one",[{**self.rows[0],"tags":["选校"]}])
        self.assertIn("练习笔记",profile.context(directory,"one",question)[0])
        hits = [{"title":"研究方向.md","area":"Obsidian","excerpt":"申请时曾比较研究方向。"}]
        with patch.object(documents.workstation,"relevant_documents",return_value=hits) as read:
            self.assertIn("研究方向.md",documents.context(home,"one","event",question,""))
            read.assert_called_once()
            self.assertNotIn("我",read.call_args.args[-1])
            read.reset_mock()
            for text in ("今天只听我说，我之前那段实习有点难受。", "别查资料，结合我之前实习聊聊",
                         "我之前实习时遇到了性骚扰", "我之前实习用的银行卡号忘了", "今天午饭吃什么？"):
                self.assertEqual(documents.context(home,"one","event",text,""),"")
            profile.context(directory,"one","不要再记住选校")
            self.assertEqual(documents.context(home,"one","event",question,""),"")
            read.assert_not_called()

    def test_plain_consent_question_enters_private_route(self):
        for text in ("我的个人边界应该怎么表达？","派蒙，我想聊聊性、同意和个人边界。"):
            self.assertEqual(talk.classify(self.folder,"one",text),"open")
        self.assertIsNone(talk.classify(self.folder,"one","上级同意我的分工建议了"))

    def test_specific_evidence_beats_multiple_generic_interview_notes(self):
        common = dict(self.rows[0],topic="求职",tags=["面试"])
        examples = [dict(common,id="job-"+str(n),fact="准备面试时看过这个岗位。") for n in range(6)]
        examples.append(dict(common,id="practice",topic="英文面试练习",tags=["口语","困扰"],
                             fact="在英文面试练习时不容易顺畅表达，希望练语法和句子结构。"))
        profile.import_seed(self.folder,"one",examples)
        hits = profile.context(self.folder,"one","我以前准备英文面试时说起来不顺，当时卡在哪呢？")[0]
        self.assertIn("语法和句子结构",hits.splitlines()[1])

    def test_private_turns_keep_no_message_bodies_on_disk(self):
        private_topic = "这件事只在这里聊：假设两个成年人对亲密关系的节奏有分歧，怎么开口？"
        second = "我指的是可以随时改变主意吗？"
        seen = []
        def model(hist, text):
            seen.append((list(hist),text))
            return "当然可以，是否同意由自己决定，也可以随时改变主意。"
        with patch.object(talk,"_model",model):
            for idx,text in enumerate([private_topic,second]):
                action = talk.classify(self.folder,"one",text)
                self.assertIsNotNone(action)
                self.assertIn("改变主意",talk.respond(self.folder,"one",str(idx),text,action))
            self.assertTrue(seen[1][0])
            self.assertIsNone(talk.respond(self.folder,"one","1",second,"talk"))
            self.assertIsNone(talk.classify(self.folder,"another",private_topic))
            talk.respond(self.folder,"one","end","结束私密聊天","close")
        self.assertFalse(talk._recent)
        self.assertIsNone(talk.classify(self.folder,"one","给我讲讲风车"))
        with closing(sqlite3.connect(self.folder / "private_mode.sqlite3")) as db:
            dump = "\n".join(db.iterdump())
            for private in ("亲密关系","改变主意",second):
                self.assertNotIn(private,dump)
        self.assertFalse((self.folder / "personal_profile.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
