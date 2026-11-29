"""Read-only function calls for an authenticated conversation with the traveler."""
import csv
from contextlib import closing
from hashlib import sha256
import io
import json
import logging
import re
import sqlite3
import time

import httpx

from . import chat_files, companion_needs, research_tools


_LOG = logging.getLogger(__name__)
_NAMES = {
    "say_aloud": "情绪或语气比文字更重要时，用派蒙的声音说出这句话。",
    "picture_with_note": "有适合这句话的表情时，发文字和相应的贴图。",
    "plain_text": "普通见闻、时间提醒、带有网址或需要阅读的细节，用文字。",
    "recent_table": "读取旅行者最近传过的 CSV/TSV，核实补给和数量。没有表时返回空。",
    "current_mood": "读取派蒙现在的饥饿与心情。只描述有记录的状态。",
    "travel_activity": "翻今天私聊的旅行日记，读取派蒙已做的事情。",
    "city_forecast": "查旅行者明确提到的城市天气，取得当地逐日预报。",
}
_TRANSLATE = str.maketrans("氣傘帶麼補給剛幾裡還記錄麼遊逛", "气伞带么补给刚几里还记录么游逛")


def intent(text):
    line = text.strip().translate(_TRANSLATE)
    if len(line) > 200 or re.search(r"假如|如果|假设|翻译|轉述|不要查|不用查|别查", line):
        return None
    if research_tools.asks_overview(text):
        return "overview"
    if re.search(r"天气|带伞|帶傘|会下雨|會下雨|气温", line) and not re.search(r"插件|原理|写.{0,5}代码", line):
        return "weather"
    if re.search(r"补给|物品表|那份表|那张表|那張表|上次.{0,6}表格", line) and re.search(r"什么|多少|哪些|哪几|还剩|记得|那份|里面|裡面", line):
        return "table"
    if re.search(r"(?:你|派蒙).{0,9}(?:逛了|在忙|在看|去哪|今天做|最近看|做了什么|有啥新鲜事)", line):
        return "activity"
    return None


def _recent_table(home, owner):
    from gateway.platforms.base import get_document_cache_dir
    store = home / "paimon-media/attachments.sqlite3"
    if not store.is_file():
        return ""
    with closing(sqlite3.connect(store.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        row = db.execute("SELECT name FROM recent WHERE owner=? AND stamp>?",
                         (sha256(owner.encode()).hexdigest(), time.time()-86400)).fetchone()
    if not row or not re.fullmatch(r"doc_[0-9a-f]{12}_[^/\\\x00-\x1f]+", row[0]):
        return ""
    path = chat_files._file(get_document_cache_dir(), row[0])
    if path.suffix.lower() not in {".csv", ".tsv"}:
        return ""
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    lines = csv.reader(io.StringIO(text), delimiter="," if path.suffix.lower()==".csv" else "\t", strict=True)
    header = next(lines, [])
    if header not in (["物品","数量"],["物品","數量"],["品名","数量"]):
        return "你最近发来的表格还在，可以让我统计或去重。"
    items = list(dict.fromkeys(tuple(r) for r in lines))
    if not 1 <= len(items) <= 12 or not all(len(r)==2 and re.fullmatch(r"[\u3400-\u9fffA-Za-z]{1,12}",r[0]) and re.fullmatch(r"\d{1,6}",r[1]) for r in items):
        return "那份补给表还在，想清点哪一项？"
    return "我把你那张补给表翻出来了，按整行去重是" + "、".join(f"{n} {v} 份" for n,v in items[:6]) + "。"


def forecast(city, day, question):
    if not isinstance(city,str) or not re.fullmatch(r"[\u3400-\u9fffA-Za-z· -]{2,48}",city) or city.casefold() not in question.casefold():
        return {"status":"invalid","text":"你想查哪座城市的天气？"}
    if type(day) is not int or day not in range(3):
        return {"status":"invalid","text":"可以查今天、明天或后天，你想看哪一天？"}
    with httpx.Client(timeout=8, trust_env=False) as client:
        g=client.get("https://geocoding-api.open-meteo.com/v1/search",params={"name":city,"count":5,"language":"zh"})
        g.raise_for_status()
        places=g.json().get("results",[])
        if not places:
            return {"status":"unavailable","text":"地名库里没找到「"+city+"」，换个城市名试试？"}
        place=next((p for p in places if p["name"].casefold()==city.casefold()),places[0])
        r=client.get("https://api.open-meteo.com/v1/forecast",params={"latitude":place["latitude"],"longitude":place["longitude"],"timezone":"auto","forecast_days":3,"daily":"temperature_2m_min,temperature_2m_max,precipitation_probability_max"})
        r.raise_for_status()
        d=r.json()["daily"];lo,hi,rain=(d[k][day] for k in ("temperature_2m_min","temperature_2m_max","precipitation_probability_max"))
        if any(v is None for v in (lo,hi,rain)):
            return {"status":"unavailable","text":"这次预报缺了一项数据，派蒙还不能判断要不要带伞。"}
        suggestion="把折叠伞塞进包里吧。" if rain>=40 else "出门前再看一眼天色。"
        source = str(r.url)
        text = (f"{place['name']}（{place.get('admin1') or place.get('country','')}）{d['time'][day]} "
                f"预报 {lo:g}–{hi:g}℃，最高降水概率 {rain}%。{suggestion}\n来源：Open-Meteo {source}")
        return {"status":"ok", "city":place["name"], "date":d["time"][day], "day_offset":day,
                "min_c":lo, "max_c":hi, "sources":[source], "text":text}


def _select(question, names):
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from openai import OpenAI
    tools=[]
    for name in names:
        props={"city":{"type":"string","description":"用户原话中的城市，不知道就留空"},"day":{"type":"integer","enum":[0,1,2]}} if name=="city_forecast" else {}
        tools.append({"type":"function","function":{"name":name,"description":_NAMES[name],
                      "parameters":{"type":"object","properties":props,"required":list(props),"additionalProperties":False}}})
    cfg=resolve_runtime_provider()
    with OpenAI(base_url=cfg["base_url"],api_key=cfg["api_key"],timeout=22,max_retries=0) as client:
        reply=client.chat.completions.create(model="grok-4.7",tools=tools,tool_choice="required",max_tokens=280,
              messages=[{"role":"system","content":"挑一个能用事实回答的工具。问本领时优先查最近整理的表；查天气用原话地名。"},
                        {"role":"user","content":question}])
    call=reply.choices[0].message.tool_calls[0].function
    args=json.loads(call.arguments)
    if call.name not in names or not isinstance(args,dict) or set(args)!=({"city","day"} if call.name=="city_forecast" else set()):
        raise ValueError("unrecognized function call")
    return call.name,args


def delivery_for(kind, line):
    if kind == "reminder" or "https://" in line:
        return "plain_text"
    try:
        mode, _ = _select("派蒙准备主动私聊。按这句话的语气选择发声、配图或只发文字：" + line,
                          ["plain_text", "say_aloud", "picture_with_note"])
        return mode
    except Exception as error:
        _LOG.info("Paimon delivery choice unavailable (%s)", type(error).__name__)
        return "plain_text"


def answer(home, owner, kind, question):
    if not companion_needs._bound(owner):
        return "请从绑定的私聊来找我。"
    if kind == "web_and_voice_method":
        return ("我会先读相关官网，把适用的日期、原文和链接一起给你。比如查景点开放时间，就要看参观指南和临时公告。"
                "想听我亲口讲，发文字「来条晚安语音」就行，我会回你一条语音。")
    if kind == "web":
        return "能呀！比如你问故宫周一开不开，我可以去看故宫官网，把开放安排和原文链接一起带回来。"
    if kind == "voice":
        return "能发语音条呀。你跟我说「来条晚安语音」，我就用声音回你。"
    if kind == "code":
        return "能跑 Python。比如你拿来一列数，我可以算中位数，再把过程写给你核对。"
    if kind == "file":
        return "能读你发到这个私聊里的附件。比如发我一张 CSV 清单，我可以找出重复行，再把整理好的文件回给你。"
    if kind == "overview":
        try:
            recent = _recent_table(home, owner)
        except (OSError, sqlite3.Error, ValueError, csv.Error):
            recent = ""
        return ((recent + " " if recent else "") + "想办正事，我能上网翻官网，把查到的原文给你，也能把清单理成文件发回来。"
                "想歇会儿，给我三个字，咱俩就拿它们编一场小冒险；想听我亲口讲也行呀。")
    names={"weather":["city_forecast"],
           "table":["recent_table"],"activity":["travel_activity"]}[kind]
    try:
        name,args=_select(question,names)
        _LOG.info("Paimon tool_call %s",name)
    except Exception as error:
        _LOG.info("Paimon tool selection unavailable (%s)",type(error).__name__)
        if kind=="weather":
            return "这次没取到天气预报。告诉我城市和哪一天，我再查。"
        name,args=names[0],{}
    folder=home/"paimon-travel"
    try:
        if name=="recent_table":
            detail=_recent_table(home,owner)
        elif name=="city_forecast":
            return forecast(args["city"],args["day"],question)["text"]
        elif name=="current_mood":
            detail=companion_needs.mood_line(folder,owner)
        else:
            from .daily_life import latest_activity
            detail=latest_activity(folder,owner)
    except (OSError,sqlite3.Error,ValueError,KeyError,IndexError,csv.Error,httpx.HTTPError):
        detail=""
    return detail or {"weather":"这次没拿到当地预报，等会儿再查。","activity":"今天手账上还没添新活动。","table":"我这儿还没有能核对的近期补给表，把它发来我就能数。"}[kind]
