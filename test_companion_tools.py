import importlib
import io
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch
import zipfile
import httpx


package = ModuleType("_paimon_tool_test")
package.__path__ = [str(Path(__file__).parent / "release/paimon-travel")]
sys.modules[package.__name__] = package
files = importlib.import_module(package.__name__ + ".chat_files")
life = importlib.import_module(package.__name__ + ".daily_life")
tools = importlib.import_module(package.__name__ + ".companion_tools")


class CompanionToolsTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, QQ_ALLOWED_USERS="owner"))

    def test_reminder_replay_and_receipt(self):
        action = life.reminder_request("2分钟后提醒我留块饼干")
        self.assertEqual(action[0], "add")
        self.assertEqual(life.manage_reminder(self.folder, "owner", "abc", action),
                         life.manage_reminder(self.folder, "owner", "abc", action))
        with self.assertRaises(ValueError):
            life.claim_reminder(self.folder, "other", now=action[1])
        r = life.claim_reminder(self.folder, "owner", now=action[1])
        self.assertIn("留块饼干", r["text"])
        life.finish_reminder(self.folder, "owner", r["token"], True)
        self.assertIsNone(life.claim_reminder(self.folder, "owner", now=action[1]+1))

    def test_grounded_overview(self):
        name = "doc_aabbccddeeff_行囊.csv"
        (self.folder/name).write_text("物品,数量\n梨,7\n梨,7\n薄荷,1\n", encoding="utf8")
        files.process(self.folder, self.folder, "owner", "received", name)
        base = ModuleType("gateway.platforms.base")
        base.get_document_cache_dir = lambda: self.folder
        with patch.dict(sys.modules, {"gateway.platforms.base": base}), patch.object(tools, "_select", return_value=("recent_table",{})):
            result = tools.answer(self.folder, "owner", "overview", "你现在有什么能力")
            self.assertIn("梨 7 份、薄荷 1 份", result)
            self.assertNotIn("苹果", result)
        self.assertIsNone(tools.intent("如果明天下雨呢"))
        self.assertEqual(tools.intent("上海明天要带伞吗"), "weather")

    def test_weather_links_to_the_request_that_produced_the_forecast(self):
        def respond(request):
            if request.url.host == "geocoding-api.open-meteo.com":
                return httpx.Response(200, json={"results":[{"name":"杭州","latitude":30.25,"longitude":120.16}]})
            self.assertEqual(request.url.params["latitude"], "30.25")
            self.assertEqual(request.url.params["longitude"], "120.16")
            daily = {"time":["2026-01-03","2026-01-04"], "temperature_2m_min":[7,0],
                     "temperature_2m_max":[14,12.7], "precipitation_probability_max":[0,23]}
            return httpx.Response(200, json={"daily":daily})

        client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.object(tools.httpx, "Client", return_value=client):
            result = tools.forecast("杭州", 1, "杭州明天冷吗？")
        self.assertEqual((result["city"],result["date"],result["min_c"],result["max_c"]), ("杭州","2026-01-04",0,12.7))
        self.assertTrue(result["sources"][0].startswith("https://api.open-meteo.com/v1/forecast?"))
        self.assertIn(result["sources"][0], result["text"])

    def test_word_extraction_and_pdf_copy(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as doc:
            doc.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:r><w:t>背包里有青苹果</w:t></w:r></w:p></w:document>')
        name = "doc_001122aabbcc_行囊.docx"
        (self.folder/name).write_bytes(data.getvalue())
        self.assertIn("背包里有青苹果", files.process(self.folder,self.folder,"owner","read",name)[0])
        _, pdf = files.process(self.folder,self.folder,"owner","pdf_copy")
        self.assertTrue(pdf[0].startswith(b"%PDF-"))
