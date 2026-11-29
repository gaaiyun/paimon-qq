"""Explicit, authenticated QQ requests for research, computation, artwork and Windows."""
import asyncio
import logging
import os
import re

from hermes_constants import get_hermes_home
from . import chat_files, illustration, research_tools, workstation, private_talk, personal_profile
from .companion_media import deliver
from . import companion_tools, daily_life, market_quotes, public_tools, search_history


def classify(text, owner=None):
    private = private_talk.classify(get_hermes_home() / "paimon-travel", owner, text) if owner else None
    if private:
        return "private", (private, text)
    manage = personal_profile.classify(text)
    if manage:
        return "profile", manage
    work = workstation.classify(text)
    if work:
        return "workstation", work
    reminder = daily_life.reminder_request(text)
    if reminder:
        return "reminder", reminder
    if re.search(r"然后|然後|再(?:看|查|帮|比較|比较|讀|读|算|总结|告[诉訴])|核[实實]|对照|對照|按原文|查[证證]|看看原文|各自|相比|帮我比较|幫我比較", text):
        # Give the agent one turn to gather evidence and combine tool results.
        if chat_files.request(text) not in {"deduplicate", "pdf_copy"}:
            return None
    file_action = chat_files.request(text)
    if file_action:
        return "chat_file", (file_action, None, None)
    indices = public_tools.quote_request(text)
    if indices is not None:
        return "market_quotes", indices
    tool = companion_tools.intent(text)
    if tool:
        return "companion_tool", (tool, text)
    if public_tools.message_links(text):
        return None
    research = research_tools.classify_research(text)
    if research:
        return "research", research
    if research_tools.asks_capabilities(text):
        return "tools", None
    prompt = illustration.classify(text)
    if prompt:
        return "illustration", prompt
    return None


async def run(adapter, owner, event, action):
    if (not event or not owner or owner != os.getenv("QQ_ALLOWED_USERS")
            or getattr(adapter, "_allow_from", []) != [owner] or not adapter._is_dm_intake_allowed(owner)):
        return "这项操作只在已绑定的私聊里可用。"
    kind, payload = action
    if kind == "market_quotes":
        result = await asyncio.to_thread(market_quotes.fetch_market_quotes, payload or None)
        logging.getLogger(__name__).info("QQ market lookup status=%s rows=%d", result["status"], len(result["quotes"]))
        return result["text"]
    if kind == "reminder":
        return await asyncio.to_thread(daily_life.manage_reminder, get_hermes_home() / "paimon-travel", owner, event, payload)
    if kind == "companion_tool":
        return await asyncio.to_thread(companion_tools.answer, get_hermes_home(), owner, *payload)
    if kind == "tools":
        bridge = "启用电脑桥接后，可以读你授权目录里的文档摘录。" if workstation.enabled() else ""
        return ("可以呀。这个私聊能实际联网搜公开网页并附来源，也能运行 Python 并贴出输出。"
                + bridge + "你可以直接把 TXT、Markdown、CSV、TSV 发在这里。"
                "CSV 或 TSV 我还能统计、整行去重，把处理好的文件发回来。")
    if kind == "chat_file":
        from gateway.platforms.base import get_document_cache_dir
        op, new_name, stamp = payload
        answer, document = await asyncio.to_thread(chat_files.process, get_hermes_home(), get_document_cache_dir(),
                                                   owner, op, new_name, received_at=stamp)
        if document:
            status = await deliver(adapter, owner, event, "document", document, reply_to=event)
            if status not in {"sent", "duplicate"}:
                answer += " 腾讯还没确认接收结果文件。" if status in {"busy","uncertain"} else " 结果文件这次没能送达。"
        return answer
    if kind == "private":
        action, text = payload
        return await asyncio.to_thread(private_talk.respond, get_hermes_home() / "paimon-travel", owner, event, text, action)
    if kind == "profile":
        return await asyncio.to_thread(personal_profile.manage, get_hermes_home() / "paimon-travel", owner, payload)
    if kind == "workstation":
        return await workstation.execute(get_hermes_home(), owner, event, payload)
    if kind == "research":
        op, arg = payload
        result = await asyncio.to_thread(research_tools.run_research, owner, op, arg)
        if op == "search":
            search_history.record(owner, arg, result.get("sources", []))
        return result["text"]
    if kind == "illustration":
        try:
            state = await deliver(adapter, owner, event, "illustration", payload, reply_to=event)
        except Exception as exc:
            logging.getLogger(__name__).warning("QQ illustration unavailable (%s)", type(exc).__name__)
            state = "prepare_failed"
        if state in {"sent", "duplicate", "busy"}:
            return None
        return "腾讯还没确认收图，我先不重复发。" if state == "uncertain" else "这张画没能生成或送达，你可以稍后再试。"
    raise ValueError("Unsupported requested action")
