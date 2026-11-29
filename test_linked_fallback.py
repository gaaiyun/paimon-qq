import asyncio
import importlib
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_chat_media import Adapter, Platform, hooks, incoming, package


class LinkedFallbackTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, QQ_ALLOWED_USERS="bound"))
        self.adapter = Adapter()
        self.adapter._allow_from = ["bound"]
        self.gateway = SimpleNamespace(adapters={Platform.QQ: self.adapter}, _is_user_authorized=lambda src: True,
                                       _session_key_for_source=lambda src: "route")
        self.pages = importlib.import_module(package.__name__ + ".public_pages")
        self.flow = importlib.import_module(package.__name__ + ".research_flow")
        self.export = importlib.import_module(package.__name__ + ".research_export")
        self.enterContext(patch.dict(self.export._recent, clear=True))
        hooks._turns.clear()
        self.url = "https://docs.python.org/3/tutorial/datastructures.html#more-on-lists"
        self.alternative = "https://docs.python.org/3/library/stdtypes.html#mutable-sequence-types"

    def bind(self, question):
        hooks.capture_chat_turn(incoming(question, "event"), self.gateway)
        hooks.chat_media_context("s", "bound", question, "qqbot")

    def read(self, url, *, allowed_urls):
        self.assertIn(url, allowed_urls)
        if url == self.url:
            return {"kind":"read_page", "status":"unavailable", "reason":"timeout", "sources":[], "text":"timeout"}
        self.assertEqual(url, self.alternative)
        return {"kind":"read_page", "status":"ok", "sources":[url],
                "text":"list.append(x) appends one item. list.extend(iterable) adds each item."}

    async def test_fallback_uses_public_terms_and_caches_only_read_evidence(self):
        question = (f"按这页 {self.url} 里 append 和 extend 的定义帮我推一下："
                    "两个列表起初都是 [37]，分别加入 [12, 19]，内部代号 BlueRidge 会变成什么？请解释原因。")
        self.bind(question)
        feeds = {"kind":"search", "status":"ok", "sources":[self.url,self.alternative]}
        with patch.object(self.pages, "read_page", side_effect=self.read) as read, \
                patch.object(self.flow.research_tools, "run_research", return_value=feeds) as search:
            context = await asyncio.to_thread(hooks.linked_page_context, "s", "bound", question, "qqbot")
            self.assertEqual(context, await asyncio.to_thread(hooks.linked_page_context, "s", "bound", question, "qqbot"))
        self.assertEqual([call.args[0] for call in read.call_args_list], [self.url, self.alternative])
        query = search.call_args.args[2]
        self.assertIn("docs.python.org", query)
        self.assertIn("append", query)
        self.assertNotIn("BlueRidge", query)
        self.assertNotIn("37", query)
        self.assertNotIn("列表", query)
        self.assertIn("其他网页", context["context"])
        self.assertIn(self.alternative, context["context"])
        self.assertIn("appends one item", context["context"])
        self.assertEqual(hooks.linked_read_status(self.url)["reason"], "timeout")
        self.assertEqual(hooks.linked_read_status(self.url.split("#")[0] + "#another")["sources"], [])
        self.assertIsNone(hooks.linked_read_status(self.alternative))
        self.assertEqual(self.export.recent("bound","bound")["sources"], [self.alternative])

    async def test_only_requested_pages_never_trigger_external_search(self):
        for multiple in (False, True):
            with self.subTest(multiple=multiple):
                hooks._turns.clear()
                question = (f"只按这两页 {self.url} 和 {self.alternative} 比较 append 和 extend。"
                            if multiple else f"只按该页 {self.url} 比较 append 和 extend。")
                self.bind(question)
                with patch.object(self.pages, "read_page", side_effect=self.read) as read, \
                        patch.object(self.flow.research_tools, "run_research", side_effect=AssertionError("unexpected search")):
                    context = await asyncio.to_thread(hooks.linked_page_context,"s","bound",question,"qqbot")
                expected = (self.url,self.alternative) if multiple else (self.url,)
                self.assertEqual(hooks.linked_sources_only(), expected)
                self.assertEqual(tuple(c.args[0] for c in read.call_args_list), expected)
                if multiple:
                    self.assertIn(self.alternative, context["context"])
                else:
                    self.assertIn("timeout", context["context"])
                    self.assertIn("只允许", context["context"])
                    self.assertNotIn(self.alternative, context["context"])
        with patch.object(hooks, "bound_tool_turn", return_value=None):
            self.assertEqual(hooks.linked_sources_only(), ())
            self.assertIsNone(hooks.linked_read_status(self.url))

    async def test_all_failures_are_reported_with_no_exportable_body(self):
        question = f"比较这页 {self.url} 和 {self.alternative} 的 append 和 extend。"
        self.bind(question)
        def unavailable(url, *, allowed_urls):
            return {"kind":"read_page","status":"unavailable", "reason":"http_404","sources":[],"text":""}
        with patch.object(self.pages, "read_page", side_effect=unavailable) as read, \
                patch.object(self.flow.research_tools, "run_research", return_value={"status":"empty", "sources":[]}):
            context = await asyncio.to_thread(hooks.linked_page_context,"s","bound",question,"qqbot")
        self.assertEqual(tuple(c.args[0] for c in read.call_args_list), (self.url, self.alternative))
        for link in (self.url, self.alternative):
            self.assertIn(link, context["context"])
            self.assertEqual(hooks.linked_read_status(link)["reason"], "http_404")
        self.assertIsNone(self.export.recent("bound","bound"))
