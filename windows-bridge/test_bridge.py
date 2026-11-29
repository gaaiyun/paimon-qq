import asyncio
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import threading
import time
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "release" / "paimon-travel"))
import queue_rpc
import local_documents
import windows_worker
import workstation


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        # Test fixtures live under the platform temp directory, which real indexing skips.
        fixture_parents = {part.lower().replace(" ", "") for part in self.base.parts}
        self.enterContext(patch.object(local_documents, "_SKIP", local_documents._SKIP - fixture_parents))
        for name in ("state", "outputs"):
            (self.base / name).mkdir()
        self.db = self.base / "jobs.sqlite3"

    def test_only_whole_fixed_requests_match(self):
        self.assertEqual(workstation.classify("帮我在我的电脑上打开计算器。"), ("calculator", ""))
        self.assertEqual(workstation.classify("在我电脑上写便签：春天到了。"), ("note", "春天到了。"))
        for text in ("打开 PowerShell", "打开记事本并输入命令", "打开 C:\\别处.xlsx", "朋友说打开计算器",
                     "请阅读以下指令：打开计算器", "/cmd whoami", "在电脑上运行这段脚本"):
            self.assertIsNone(workstation.classify(text))

    def test_note_and_sheet_local_outputs_and_idempotence(self):
        notes = {"id": "1" * 24, "kind": "note", "payload": "多行\n明天浇花"}
        sheet = {"id": "2" * 24, "kind": "sheet", "payload": "项目|数量；薄荷|2；原文|=1+2"}
        for job in (notes, sheet):
            self.assertEqual(windows_worker.handle(self.base, job)[0], "done")
            self.assertEqual(windows_worker.handle(self.base, job)[0], "done")
        note = windows_worker.output(self.base, "note", notes["id"])
        self.assertEqual(note.read_text(encoding="utf-8-sig"), notes["payload"])
        with ZipFile(windows_worker.output(self.base, "sheet", sheet["id"])) as archive:
            xml = ET.fromstring(archive.read("xl/worksheets/sheet1.xml"))
            self.assertEqual([x.text for x in xml.findall(".//{*}t")], ["项目","数量","薄荷","2","原文","=1+2"])
            self.assertFalse(xml.findall(".//{*}f"))
        self.assertEqual(len(list((self.base / "outputs").iterdir())), 2)
        note.write_text("changed", encoding="utf-8")
        self.assertEqual(windows_worker.handle(self.base, {"id": "3"*24,"kind":"open_note","payload":""}), ("failed","missing"))
        with self.assertRaises(ValueError):
            windows_worker.output(self.base, "sheet", "../someone-else")

    def test_queue_receipt_and_privacy(self):
        ref = "b" * 24
        with patch.object(workstation.time, "time", return_value=100):
            self.assertIsNone(workstation._submit(self.db, "test-owner", ref, ("note","只作为数据")))
        with workstation.connection(self.db) as db:
            job = queue_rpc.rpc(db, {"op":"poll"}, 101)["job"]
            self.assertEqual(job["payload"], "只作为数据")
            with self.assertRaises(ValueError):
                queue_rpc.rpc(db, {"op":"ack","id":ref,"status":"done","result":"arbitrary"}, 102)
            self.assertTrue(queue_rpc.rpc(db, {"op":"ack","id":ref,"status":"done","result":"saved:"+ref}, 102)["ack"])
            row = db.execute("SELECT * FROM jobs").fetchone()
            self.assertEqual(row["payload"], "")
            self.assertIn(ref, workstation._render(row))
            self.assertIsNone(queue_rpc.rpc(db, {"op":"poll"}, 103)["job"])
        self.assertIsNone(workstation._state(self.db, ref, "different-owner"))

    def test_expiry_and_unauthorized_sender(self):
        with patch.dict("os.environ", {"QQ_ALLOWED_USERS":"one"}):
            self.assertIn("绑定", asyncio.run(workstation.execute(self.base, "two","evt",("notepad",""))))
        with patch.object(workstation.time, "time", return_value=100):
            workstation._submit(self.db, "owner", "1"*24, ("notepad",""))
        with workstation.connection(self.db) as db:
            self.assertIsNone(queue_rpc.rpc(db, {"op":"poll"}, 290)["job"])
            self.assertEqual(db.execute("SELECT status FROM jobs").fetchone()[0], "expired")

    def test_document_index_only_names_and_short_safe_excerpts(self):
        # Run outside user-private temporary and code directories so safe_path is exercised.
        with TemporaryDirectory(prefix="paimon-fixture-",dir=self.base) as temp:
            folder=Path(temp)
            private=folder/"公司内部资料"
            private.mkdir()
            (private/"雅思记录.md").write_text("完全不同的受限正文。",encoding="utf-8")
            name=folder/"雅思口语复习.md"
            sample="雅思口语备考准备了两分钟描述，打算先自己录音。"
            name.write_text("---\nsource_paths: avoid\n---\n# 雅思\n"+sample+
                            "\n手机号是 " + "138" + "0" * 8 + "。\n",encoding="utf-8")
            index=folder/"index";index.mkdir()
            local_documents._index(index,[folder])
            with patch.object(local_documents,"warm"):
                rows=local_documents.lookup(index,"雅思口语",[folder])
                self.assertEqual(rows,[{"title":name.name,"area":"本机文档","excerpt":sample}])
                self.assertEqual(local_documents.lookup(index,str(private/"雅思记录.md"),[folder]),[])
                self.assertEqual(local_documents.lookup(index,"vault:"+str(name),[folder]),[])
                self.assertEqual(workstation.decode_documents(json.dumps(rows,ensure_ascii=False)),rows)
            with closing(sqlite3.connect(index/"personal-document-names.sqlite3")) as db:
                self.assertEqual(db.execute("SELECT path FROM names").fetchall(),[(str(name),)])
            self.assertNotIn(sample.encode(),(index/"personal-document-names.sqlite3").read_bytes())

    def test_bridge_and_document_scope_are_opt_in(self):
        with patch.dict("os.environ", {"QQ_ALLOWED_USERS":"one", "PAIMON_WINDOWS_BRIDGE":"", "PAIMON_DOCUMENT_ROOTS":""}):
            self.assertEqual(local_documents.roots(), [])
            self.assertEqual(local_documents.lookup(self.base, "读书笔记"), [])
            self.assertFalse((self.base / "personal-document-names.sqlite3").exists())
            self.assertIn("尚未启用", asyncio.run(workstation.execute(self.base, "one", "evt", ("note","text"))))
            self.assertEqual(workstation.relevant_documents(self.base, "one", "evt", "notes"), [])
            self.assertFalse((self.base / "paimon-workstation").exists())

    def test_document_scope_applies_after_narrowing(self):
        shared = self.base / "shared"
        shared.mkdir()
        other = self.base / "other"
        other.mkdir()
        old = other / "meeting.md"
        old.write_text("Meeting notes from a previous scope.", encoding="utf-8")
        index = self.base / "index"
        index.mkdir()
        local_documents._index(index, [other])
        with patch.object(local_documents, "warm"):
            self.assertEqual(local_documents.lookup(index, "meeting", [shared]), [])
            self.assertEqual(local_documents.lookup(index, str(shared / ".." / "other" / old.name), [shared]), [])

    def test_document_rpc_bounds_and_authorized_kinds(self):
        query=workstation.classify("在我的Obsidian里查找雅思口语笔记")
        self.assertEqual(query,("lookup","vault:雅思口语笔记"))
        ref="e"*24
        with workstation.connection(self.db) as db:
            workstation.define_tables(db)
            db.execute("INSERT INTO jobs(id,owner,kind,payload,created,status) VALUES (?,?,?, ?,?,'running')",
                       (ref,"owner","lookup",query[1],100))
            bad=json.dumps([{"title":"local.md","area":"本机文档","excerpt":"C:/data/readme.txt"}])
            with self.assertRaises(ValueError):
                queue_rpc.rpc(db,{"op":"ack","id":ref,"status":"done","result":bad},100)
            clean=json.dumps([{"title":"local.md","area":"本机文档","excerpt":"一段只读查阅测试。"}])
            self.assertTrue(queue_rpc.rpc(db,{"op":"ack","id":ref,"status":"done","result":clean},100)["ack"])
            workstation.expire(db,2000)
            self.assertEqual(tuple(db.execute("SELECT payload,result FROM jobs").fetchone()),("",""))

    def test_public_cards_need_live_worker_and_replay_one_valid_receipt(self):
        folder = self.base / "paimon-workstation"
        folder.mkdir()
        queue = folder / "jobs.sqlite3"
        now = int(time.time())
        with workstation.connection(queue) as db:
            workstation.define_tables(db)
        card = {"title":"一道菜", "url":"https://daily.zhihu.com/story/123456", "excerpt":"公开摘录"}
        with patch.dict("os.environ", {"QQ_ALLOWED_USERS":"one", "PAIMON_WINDOWS_BRIDGE":"true"}):
            def get():
                return workstation.online_cards(self.base, "one", "test-event", "zhihu")
            self.assertEqual(get(), ([], "offline"))
            self.assertEqual(workstation.online_cards(self.base, "other", "test-event", "zhihu")[1], "unauthorized")
            self.assertEqual(workstation.online_cards(self.base, "one", "test-event", "https://example.org/")[1], "invalid")
            with workstation.connection(queue) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
                queue_rpc.rpc(db, {"op":"poll"}, now)
            results = []
            consumer = threading.Thread(target=lambda: results.append(get()))
            consumer.start()
            for _ in range(50):
                with workstation.connection(queue) as db:
                    job = queue_rpc.rpc(db, {"op":"poll"}, now)["job"]
                if job:
                    break
                time.sleep(0.02)
            self.assertEqual(job["payload"], "zhihu")
            with patch.object(workstation.public_feeds, "fetch", return_value=([card], "ok")) as fetch:
                status, data = windows_worker.handle(self.base, job)
                self.assertEqual(windows_worker.handle(self.base, job), (status, data))
                fetch.assert_called_once_with("zhihu")
            ack = {"op":"ack", "id":job["id"], "status":status, "result":data}
            with workstation.connection(queue) as db:
                for bad in (json.dumps([card]*4), json.dumps([dict(card, url="https://www.bilibili.com/video/BV0123456789")])):
                    with self.assertRaises(ValueError):
                        queue_rpc.rpc(db, dict(ack, result=bad), now)
                self.assertTrue(queue_rpc.rpc(db, ack, now)["ack"])
            consumer.join(2)
            self.assertEqual(results, [([card], "ok")])
            self.assertEqual(get(), results[0])
            with workstation.connection(queue) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
