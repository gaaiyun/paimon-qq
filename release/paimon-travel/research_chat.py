"""Fast evidence-backed lookups, follow-ups and CSV handoff in the bound QQ DM."""
import asyncio
from datetime import datetime
import logging
import re
from time import monotonic

from . import research_export, research_flow, research_tools


_LOG = logging.getLogger(__name__)
_FOLLOW = re.compile(r"^(?:那|所以|也就是说|也就是說|接着|接著)|刚才|剛才|方才|上(?:一[条條次]|面)|这(?:个|份|篇|些|里|页)|這(?:個|份|篇|些|裡|頁)|它|该[版本页]|該[版本頁]")
_DETAIL = re.compile(r"为什么|為什麼|分析|比较|比較|對比|对比|区别|區別|翻[译譯]|意味着|意味著|建议|建議|推[断斷]|详细解[释釋]")
_ASSISTANT_METHOD = re.compile(r"(?:你|妳)(?:是|[会會]|可以|能)?(?:怎么|怎麼|如何)(?:[帮幫]我|查到|查[资資]料|核[对對]|[发發][语語]音|使用工具)"
                               r"|(?:你|妳)(?:[刚剛]才|之前|上次)?(?:明明|不是)?[说說](?:自己)?(?:只能聊天|不能[联聯][网網]|不能[发發][语語]音)")
_PERSONAL = re.compile(r"我(?:的|之前|上次).{0,12}(?:生日|工作|面试|面試|求职|求職|实习|實習|笔记|筆記|训练|培訓|培训|学校|學校|关系|關係|隐私|隱私|账户|帳戶|日程)|聊天記錄|聊天记录")
_LOOKUP = re.compile(r"官[网網]|官方(?:网站|網站|文档|文檔|公告|消息|发布|發佈)|公开资料|公開資料|发布说明|發佈說明|"
                     r"(?:帮我|幫我|想|去|请|請|让我).{0,4}(?:上网|上網|网搜|網搜)|"
                     r"(?:查|核[实實对對]|找).{0,12}(?:公开|公開|网页|網頁|来源|來源)|(?:最新|目前).{0,12}(?:稳定版|穩定版|新闻|新聞|动态|動態)|(?:图书馆|圖書館|博物[馆館]).{0,24}(?:开放|開放|闭馆|閉館|开门|開門)")
_URL = re.compile(r"""https://[^\s<>"'()\[\]{}，。！？；、（）【】《》「」]+""")


_ELLIPTICAL = re.compile(r"^(?:具体|具體|所以)?(?:发布日期|發布日期|發佈日期|哪天发布的|哪天發布的|星期一|周一|週一|法定[节節]假日)(?:是哪[一]?天|是什么时候|呢|开不开|开吗|开放吗|开放么)?[？?。！! ]*$")


def is_followup(text, snapshot=None):
    if _PERSONAL.search(text) or _ASSISTANT_METHOD.search(text) or not (_FOLLOW.search(text) or _ELLIPTICAL.fullmatch(text.strip())):
        return False
    if snapshot:
        topic = " ".join([snapshot.get("query", ""), *snapshot.get("sources", []),
                          *(p.get("title", "") for p in snapshot.get("pages", []))]).casefold()
        names = re.findall(r"[A-Za-z][A-Za-z0-9+#.-]*", text)
        if any(name.casefold() not in topic for name in names):
            return False
        named_site = re.search(r"([\u3400-\u9fff]{2,18})(?:的)?官[网網]", text)
        if named_site:
            subject = re.sub(r"^(?:那|换成|換成|再查|我想看|帮我看|幫我看|看看|沿用|依照|仍用|继续用|繼續用|还是用|還是用)+",
                             "", named_site[1]).rstrip("的")
            if subject and subject not in {"它", "这个", "這個", "刚才", "剛才", "刚刚", "前面", "上一条"} and subject not in topic:
                return False
    return True


def method_context(text):
    if not _ASSISTANT_METHOD.search(text):
        return ""
    return ("这个私聊的语音条是派蒙生成并回复给旅行者的，旅行者可以发文字「来条晚安语音」。"
            "只要一句文字就能请求语音。旅行者指出刚才说错了，直接承认那一句并把方法说清。"
            "收到用户音频后的识别取决于本轮是否真的取得转写。"
            "询问操作方法时举例就够；需要核实一件新事实时再查官网并给原文链接。")


def asks_web_and_voice_method(text):
    """A request for two instructions, with no lookup or delivery to perform."""
    if not isinstance(text, str) or len(text) > 240 or not _ASSISTANT_METHOD.search(text):
        return False
    wording = text.translate(research_tools._VERBS)
    if re.search(r"https?://|转述|引用|翻译|假设|举例造句|[「“『]|(?:顺便|请|麻烦|同时|还要|现在就|马上|再帮我|直接帮我)(?:你|也|去|再|帮我)*(?:查|搜|发|读|整理)", wording):
        return False
    public_source = re.search(r"官网|网页|联网|核对.{0,12}(?:时间|资料|来源|原文)", wording)
    outgoing_voice = re.search(r"(?:听到|想听|收到).{0,8}(?:你|妳|派蒙)(?:的)?(?:声音|语音)|(?:你|妳|派蒙).{0,5}(?:发|用|回)语音", wording)
    how_to_request = re.search(r"怎么开口|该怎么说|怎么让|如何让|要说什么|怎么请求|怎样开口|如何开口", wording)
    return bool(public_source and outgoing_voice and how_to_request)


def previous_method_example(owner, question):
    if not _ASSISTANT_METHOD.search(question) or not re.search(r"分清|分辨|拿捏|什[么麼][时時]候", question):
        return None
    text = question.translate(research_tools._VERBS)
    match = re.search(r"(?:刚才|刚刚|前面)(?:你|我|我们)?(?:帮我)?(?:查过的|查的|查了|查|看过的)\s*([\w+#.-]{2,45})", text)
    if not match:
        return None
    subject = re.split(r"和|与|[这那]两|的时候|之后", match[1], maxsplit=1)[0].strip()
    snapshot = research_export.recent(owner, owner) if len(subject) >= 2 else None
    for page in (snapshot or {}).get("pages", []):
        topic = " ".join((page.get("title", ""), page.get("query", ""), snapshot.get("query", "")))
        if subject.casefold() in topic.casefold() and page.get("text") and page.get("url"):
            return {"subject": subject, "url": page["url"], "facts": research_export.facts(page["text"], page.get("title", ""))[:14],
                    "excerpt": page["text"][:900]}
    return None


def preference_reply_with_source(example, body, question):
    if not example or not re.search(r"\d{1,4}\s*[:：点时時分年月日号號]|[一二三四五六七八九十]{1,3}[点點時时月日]|"
                                    r"(?:周|週|星期|礼拜|禮拜)[一二三四五六天日]|每天开放|天天开放", body):
        return body
    reply = ("只是想聊，我先听你把话说完。像刚才你开口让我查" + example["subject"] + "，我才去看官网；想看依据，原文就在这里："
             + example["url"])
    if re.search(r"晚安|[语語]音|[声聲]音", question):
        reply += "。说声晚安可以就用文字；你说想听我亲口讲，我再回语音。"
    return reply


def passages(page, question):
    """Rank passages from the actual excerpt for a factual reply."""
    words = re.findall(r"[a-z][a-z0-9_.+-]+", _URL.sub("", question.lower()))
    grams = {s[i:i+2] for s in re.findall(r"[\u3400-\u9fff]+", question) for i in range(len(s)-1)}
    groups = ((r"日期|哪天|哪[一日]|何[时時]|什么时候|什麼時候", r"release date|published|\d{4}[-年]|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"),
              (r"版本|稳定版|穩定版|发布|發[布佈]", r"\d+\.\d+\.\d+"),
              (r"时间戳|時間戳|时间序列|時間序列|時點|时点", r"timestamp|time series|point in time|ordered data"),
              (r"开放时间|開放時間|闭馆|閉館|周一|週一|星期一", r"周一|週一|星期一|\d{1,2}:\d{2}|閉館|闭馆"))
    rows = []
    for i,line in enumerate(re.split(r"\n+|(?<=[。！？])", page.get("text",""))):
        s = line.strip()
        if len(s) < 6 or re.search(r"\[\[|[<>@]|https?://", s):
            continue
        folded = s.lower()
        hit = sum(2 for word in words if word in folded) + sum(1 for gram in grams if gram in s)
        hit += sum(5 for intent, pattern in groups if re.search(intent, question) and re.search(pattern,s,re.I))
        rows.append((hit, i, s[:350]))
    ranked = sorted(rows, key=lambda x:(-x[0], x[1]))
    chosen = sorted(ranked[:3],key=lambda x:x[1])
    score = ranked[0][0] if ranked else 0
    return [s for n, _, s in chosen if n or not score], score


def render(snapshot, text, *, followup=False):
    blocks = []
    for page in snapshot.get("pages", [])[:2]:
        facts = research_export.facts(page.get("text",""), page.get("title",""))
        fields = []
        if re.search(r"周一|週一|星期一|节假日|節假日",text):
            fields = [f for f in facts if f["field"] == "开放规则"]
        elif re.search(r"停止入[馆館场場]|最后入[馆館场場]", text):
            fields = [f for f in facts if re.search(r"(?:停止|最后)入[馆館场場]", f["field"])]
        elif re.search(r"开放|開放|闭馆|閉館|[几幾]点",text):
            fields = [f for f in facts if re.search(r"[馆館]|[园園]|[开開]放|售票",f["field"])]
        elif re.search(r"哪[年月天日]|日期|何[时時]|什么时候|什麼時候",text):
            fields = [f for f in facts if f["field"] == "发布日期"]
        elif re.search(r"版本|[稳穩]定|发布说明|發佈說明",text):
            fields = [f for f in facts if f["field"] in {"版本","发布日期"}]
        if fields:
            groups = {}
            for f in fields:
                label = f["field"]
                value = f["value"]
                if label == "发布日期":
                    for fmt in ("%b %d, %Y","%B %d, %Y"):
                        try:
                            value = datetime.strptime(value.replace(".",""),fmt).date().isoformat()
                            break
                        except ValueError:
                            continue
                groups.setdefault(f["context"],[]).append(value if label == "开放规则" else f"{label} {value}")
            blocks.append("\n".join((context + "：" if context else "") + "；".join(values)
                                    for context,values in groups.items()) + "\n" + page["url"])
            continue
        lines, score = passages(page, text)
        if lines and (score >= 3 or not followup):
            blocks.append(" ".join(lines) + "\n" + page["url"])
    if blocks:
        prefix = "刚才那页写的是：\n" if followup else "我在来源里读到：\n"
        if not followup and any(a.get("status") not in {"ok", None} for a in snapshot.get("attempts",())[:1]):
            prefix = "第一个来源没读通，我从备选来源查到：\n"
        return prefix + "\n\n".join(blocks)
    return ""


def request(text, owner):
    from . import public_tools
    if not owner or not isinstance(text, str) or not text.strip() or _ASSISTANT_METHOD.search(text):
        return None
    export = research_export.request(text)
    head = research_export.query_part(text) if export else text
    if export and not head:
        return "export", "", text, False
    if export and public_tools.quote_request(head) is not None:
        return "quotes", head, text, True
    if public_tools._RESTRICT.search(head) or _PERSONAL.search(head) or public_tools.quote_request(head) is not None:
        return None
    links = public_tools.message_links(head)
    if links and re.search(r"看|[读讀]|查|原文|官网|官網|这页|這頁|网页|網頁",head) and not _DETAIL.search(head):
        return "link", head, text, bool(export)
    prior = research_export.recent(owner,owner)
    if not prior and is_followup(head) and re.search(r"日期|哪[年月天日]|时间|時間|出处|出處|来源|來源|周一|週一",head):
        missing = research_export.failed_topic(owner,owner)
        if missing:
            return "search", missing, head, bool(export)
    if prior and is_followup(head, prior) and not _DETAIL.search(head) and not re.search(r"另[一外]|换[一家个]|換[一家個]|再查一下|再搜",head):
        if render(prior,head,followup=True) and not re.search(r"重新|再搜|换个|換個|另外查",head):
            return "followup", "", head, bool(export)
    explicit = research_tools.classify_research(head)
    if not (_LOOKUP.search(head) or explicit and explicit[0] == "search"):
        return None
    query = research_flow.search_query(head)
    if query and not _DETAIL.search(head):
        return "search", query, head, bool(export)
    return None


async def send_file(adapter, owner, event, expected_event=None):
    from .companion_media import deliver
    answer, document = research_export.export(owner,owner,expected_event=expected_event)
    if not document:
        return answer, "empty"
    status = await deliver(adapter,owner,event,"document",document,reply_to=event)
    if status not in {"sent","duplicate"}:
        return "文件已整理，腾讯尚未确认接收。", status
    return answer, status


async def run(adapter, owner, event, plan):
    from . import market_quotes, public_tools, search_history
    op, query, text, export = plan
    start = monotonic()
    try:
        if op == "export":
            return (await send_file(adapter,owner,event))[0]
        if op == "followup":
            snapshot = research_export.recent(owner,owner) or {}
            answer = render(snapshot,text,followup=True) or "刚才的来源已经过期，可以再查一次。"
        else:
            ticket = research_export.begin(owner,owner,event)
            if op == "quotes":
                result = await asyncio.to_thread(market_quotes.fetch_market_quotes, public_tools.quote_request(query) or None)
            elif op == "link":
                from .chat_media import only_requested_links
                strict = only_requested_links(text)
                links = strict or public_tools.message_links(text)
                topic = research_flow.search_query(_URL.sub(" ",text))
                result = await asyncio.to_thread(research_flow.read_with_fallback,owner,links[0],
                                                 allowed_urls=links,query=topic or "",provided_alternatives=links[1:],
                                                 only_provided=bool(strict))
            else:
                result = await asyncio.to_thread(research_flow.search_and_read,owner,query)
            result = dict(result, query=result.get("query") or query)
            research_export.record(owner,owner,event,result,ticket=ticket)
            search_history.record(owner,result["query"],result.get("sources",[]))
            answer = render(result,text) or result.get("text") or "这次没有取得可核对的网页正文。"
        if export:
            expected = snapshot.get("event_id") if op == "followup" else event
            file_reply, _ = await send_file(adapter,owner,event,expected_event=expected)
            answer += "\n" + file_reply
        return answer
    finally:
        _LOG.info("QQ research action=%s elapsed_s=%.3f",op,monotonic()-start)
