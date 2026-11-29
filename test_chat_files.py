from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent / "release" / "paimon-travel"))
import chat_files
import workstation


class ChatFileTest(unittest.TestCase):
    def test_attachment_binding_and_file_replies(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        cache = root / "cache"
        cache.mkdir()
        name = "月份.csv"
        cached = cache / ("doc_123456abcdef_" + name)
        cached.write_text('項目,數量\n"蘋果,青",2\n"蘋果,青",2\n梨,3\n',encoding="utf-8")
        raw = {"filename":name}
        event = {"attachments":[raw], "content":""}
        rendered = f"[file: {name} ({cached})]"
        self.assertEqual(chat_files.incoming(event,rendered,cache), (cached.name,"received"))
        self.assertIsNone(chat_files.incoming(dict(event,content=rendered),rendered,cache))
        self.assertIsNone(chat_files.incoming(event,rendered,root))
        chat_files.process(root,cache,"one","received",cached.name)
        summary, output = chat_files.process(root,cache,"one","deduplicate")
        self.assertIn("保留 2 条",summary)
        self.assertEqual(output[0].decode("utf-8-sig").splitlines(),["項目,數量",'"蘋果,青",2',"梨,3"])
        self.assertEqual(output[1],"去重-月份.csv")
        self.assertIn("没有收到",chat_files.process(root,cache,"other","read")[0])
        self.assertIn("蘋果",chat_files.process(root,cache,"one","read")[0])

    def test_windows_file_and_qq_attachment_are_distinct(self):
        text = r"派蒙，你可以幫我讀一下 G:\測試\讀書筆記.md，告訴我裡面寫了什麼？"
        self.assertEqual(workstation.classify(text), ("lookup",r"G:\測試\讀書筆記.md"))
        self.assertIsNone(chat_files.request(text))
        self.assertEqual(chat_files.request("幫我把剛才傳的 CSV 去重"), "deduplicate")
        self.assertIsNone(chat_files.request("不要讀附件"))
