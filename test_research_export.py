import codecs
import csv
import importlib
import io
import os
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch


package = ModuleType("_test_qq_export")
package.__path__ = [str(Path(__file__).parent / "release/paimon-travel")]
sys.modules[package.__name__] = package
exporter = importlib.import_module(package.__name__ + ".research_export")
url = "https://www.dpm.org.cn/Visit.html"


def page(body, link=url):
    return {"kind": "read_page", "status": "ok", "url": link, "sources": [link], "text": body,
            "title": '开放时间，"参观"', "source_type": "publisher", "source_basis": "网站出版方"}


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, QQ_ALLOWED_USERS="bound"))
        self.enterContext(patch.object(exporter, "_recent", {}))

    def save(self, event, result, **kwargs):
        exporter.record("bound", "chat", event, result, **kwargs)

    def rows(self):
        summary, (data, name) = exporter.export("bound", "chat")
        self.assertTrue(name.endswith(".csv"))
        self.assertIn("条查询结果", summary)
        self.assertTrue(data.startswith(codecs.BOM_UTF8))
        return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))

    def test_export_has_actual_page_excerpt_and_source(self):
        expected = '2026-09-01 起，每周一闭馆，法定节假日除外。\n开放时间 08:30 至 16:30。'
        self.save("research", {"kind": "search", "query": "故宫开放时间", "status": "ok", "pages": [page(expected)],
                               "sources": [url, "https://www.bing.com/"], "text": "不相关的导航页",
                               "attempts": [{"url": "https://www.bing.com/", "text": "失败"}]})
        rows = self.rows()
        extracted = {r["项目"]: r["值"] for r in rows}
        self.assertEqual(extracted["开放时间"], "08:30 至 16:30")
        self.assertIn("每周一闭馆，法定节假日除外", extracted["开放规则"])
        self.assertTrue(all(row["正文摘录或摘要"] in expected and row["来源链接"] == url
                            and row["名称或标题"] == '开放时间，"参观"' and row["查询主题"] == "故宫开放时间"
                            for row in rows))
        data = exporter.recent("bound", "chat")
        self.assertEqual(data["sources"], [url])
        self.assertEqual(data["pages"][0]["source_type"], "publisher")
        data["pages"][0]["text"] = "changed"
        self.assertEqual(exporter.recent("bound", "chat")["pages"][0]["text"], expected)
        self.assertIsNone(exporter.export("bound", "chat", expected_event="another-event")[1])
        self.assertIsNotNone(exporter.export("bound", "chat", expected_event="research")[1])

    def test_seasonal_hours_and_release_fields_are_linked_to_their_labels(self):
        body = ("旺季 每年3月2日至8月15日采用旺季开放时间\n开放入馆时间：8:05\n"
                "停止入馆时间：16:20\n展览厅、艺术馆停止入馆时间：16:35\n闭馆时间：18:00。\n"
                "淡季 每年8月16日至次年3月1日采用淡季开放时间\n停止入馆时间：14:25。\n"
                "除法定节假日外，\n本馆全年实行周二闭馆。")
        fields = {(f["context"], f["field"]): f["value"] for f in exporter.facts(body)}
        self.assertEqual(fields["旺季 3月2日至8月15日", "停止入馆时间"], "16:20")
        self.assertEqual(fields["旺季 3月2日至8月15日", "展览厅、艺术馆停止入馆时间"], "16:35")
        self.assertEqual(fields["淡季 8月16日至次年3月1日", "停止入馆时间"], "14:25")
        self.assertIn("除法定节假日外", fields["", "开放规则"])
        release = ("Example Studio 7.3.2\nRelease date: Nov. 14, 2031\n"
                   "Previously supported Example Studio 6.0.0.\nCopyright 1991.")
        fields = {(f["context"], f["field"]): f["value"] for f in exporter.facts(release)}
        self.assertEqual(fields, {("", "版本"): "7.3.2", ("7.3.2", "发布日期"): "Nov. 14, 2031"})

    def test_release_lead_names_the_subject_before_mentioning_an_older_version(self):
        body = ("Release date: Oct. 25, 2026\nThis is the second maintenance release of Example 3.15\n"
                "Example 3.15.2 is an expedited security release containing fixes since 3.15.1.\n"
                "Previous release\nExample 3.15.1")
        data = {(f["context"], f["field"]): f["value"] for f in exporter.facts(body, "Example 3.15.1")}
        self.assertEqual(data, {("", "版本"): "3.15.2", ("3.15.2", "发布日期"): "Oct. 25, 2026"})
        self.assertFalse(any(f["field"] == "版本" for f in exporter.facts("Released on 2029-01-01.\n"
                                "Contains changes since 3.15.1.", "Example 3.15.1")))

    def test_free_text_preserves_quoted_multiline_evidence(self):
        source = 'This project uses "open", public data.\nA second paragraph explains its purpose.'
        self.save("article", page(source))
        row, = self.rows()
        self.assertEqual(row["正文摘录或摘要"], source)
        self.assertEqual(row["项目"], "")

    def test_direct_url_fallback_keeps_only_successfully_read_page(self):
        alternative = "https://docs.example.org/overview"
        self.save("link", {"kind": "read_page", "status": "ok", "sources": [url, alternative],
                           "pages": [page("This project provides open data in a public repository.", alternative)],
                           "text": "combined tool output"})
        row, = self.rows()
        self.assertEqual(row["来源链接"], alternative)
        self.assertEqual(row["正文摘录或摘要"], "This project provides open data in a public repository.")

    def test_market_numeric_values_and_neutralized_formula(self):
        quote = {"symbol": "usDJI", "name": '=1+1', "price": "1234.56", "previous_close": "1236.56",
                 "change": "-2.00", "change_percent": "-0.16", "as_of": "2026-11-27T13:00:00-05:00",
                 "source_url": "https://gu.qq.com/usDJI", "timezone": "America/New_York"}
        self.save("mixed", {"kind": "market_quotes", "status": "partial", "quotes": [quote]})
        self.save("mixed", page(" \t＝1+2\r\n,origin"))
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["正文摘录或摘要"].startswith("'"))
        self.assertEqual(rows[1]["名称或标题"], "'=1+1")
        self.assertEqual(rows[1]["涨跌点数"], "-2.00")
        self.assertEqual(rows[1]["来源更新时间"], quote["as_of"])

    def test_failed_newer_query_clears_old_data_and_wins_race(self):
        first = exporter.begin("bound", "chat", "one")
        self.save("one", page("周一闭馆"), ticket=first)
        second = exporter.begin("bound", "chat", "two")
        self.assertIsNone(exporter.recent("bound", "chat"))
        self.save("two", {"kind": "search", "status": "unavailable"}, ticket=second)
        self.save("one", page("旧结果延迟到达"), ticket=first)
        self.assertIsNone(exporter.export("bound", "chat")[1])
        self.save("three", {"kind": "search", "status": "ok", "pages": [], "sources": [url],
                            "text": "只找到搜索导航，没有可引用的正文"})
        self.assertIsNone(exporter.export("bound", "chat")[1])

    def test_binding_expiry_and_private_tools(self):
        with patch.object(exporter, "monotonic", return_value=400):
            self.save("one", page("已读来源"))
            self.assertIsNone(exporter.recent("bound", "different-chat"))
            self.assertIsNone(exporter.recent("unknown", "chat"))
            self.assertIsNone(exporter.recent("bound", ""))
            self.save("other", {"kind": "memory", "status": "ok", "text": "私人记录", "sources": [url]})
            self.assertEqual(exporter.recent("bound", "chat")["event_id"], "one")
        with patch.object(exporter, "monotonic", return_value=1300):
            self.assertIsNone(exporter.recent("bound", "chat"))
        for link in ("file:///G:/notes", "https://reader:password@example.org/private",
                     "https://example.org/?access_token=private", "https://example.org/#access_token=private"):
            self.save("private", page("私有链接", link))
            self.assertIsNone(exporter.recent("bound", "chat"))

    def test_legacy_search_keeps_each_snippet_with_its_url(self):
        second = "https://www.python.org/"
        data = {"kind": "search", "status": "ok", "sources": [url, second],
                "text": f"查到的相关网页和搜索摘要：\n1. 标题一\n2026-03-25，测试\n{url}\n\n2. 标题二\n{second}"}
        self.save("first", data)
        self.assertEqual([(r["正文摘录或摘要"], r["来源链接"]) for r in self.rows()],
                         [("2026-03-25，测试", url), ("", second)])
        self.save("first", page("正文核实的日期为 2026-03-26。"))
        self.assertEqual(len(self.rows()), 1)

    def test_user_must_request_this_export(self):
        for line in ("把刚才查到的数据整理成文件发我", "把上一轮的结果做成CSV给我", "做成 CSV 发给我",
                     "幫我匯出成一份檔案給我", "把刚才的数据导出来给我"):
            with self.subTest(line=line):
                self.assertTrue(exporter.request(line))
                self.assertEqual(exporter.query_part(line), "")
        for query, suffix in (("官网怎么写的", "，把查到的数据做成文件发给我"),
                              ("读 https://www.dpm.org.cn/Visit.html", "，再做成 CSV 给我"),
                              ("上网查查故宫开放时间", "并整理成表格发给我")):
            with self.subTest(query=query):
                self.assertTrue(exporter.request(query + suffix))
                self.assertEqual(exporter.query_part(query + suffix), query)
        for line in ("不用整理成文件", "你知道怎么导出CSV吗", "这份附件去重", "读一下聊天记录并做成 CSV 给我",
                     "把刚才的结果做成文件发给张三", "把刚才的结果制成 CSV 发给我朋友", "把刚传的 CSV 整理成文件", "翻译「做成 CSV 给我」",
                     "把我的邮箱和刚才的数据一起做成文件", "把诗稿做成文件", "比较这张附件并导出CSV"):
            with self.subTest(line=line):
                self.assertFalse(exporter.request(line))
                self.assertEqual(exporter.query_part(line), "")


if __name__ == "__main__":
    unittest.main()
