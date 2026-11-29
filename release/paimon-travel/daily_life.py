"""Owner-scoped reading journal and user-requested reminders for the QQ timer."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import os
import re
import sqlite3
import time
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

if __package__:
    from . import public_feeds
else:  # The systemd timer invokes the worker directly in the plugin directory.
    import public_feeds


ZONE = timezone(timedelta(hours=8))
_FEED = "https://www.nasa.gov/feed/"
_TRAVEL = (
    ("路标", "我在旅行手账里画了个岔路口。左边那块牌子太像勺子了，我差点给它标成饭馆。"),
    ("菜谱", "今天给营地的小菜谱添了个点子：果子切一半烤，另一半留着尝酸甜。试菜这份工作我先认领啦。"),
    ("地图", "我整理了手账里的路线，把适合歇脚的地方画成一把小伞。这个记号一眼就懂吧？"),
    ("谜语", "我给猜轮廓攒了一道题：一个弧顶，下面挂着个小弯钩。先不翻谜底。"),
)


def _key(owner):
    if not owner or owner!=os.getenv("QQ_ALLOWED_USERS") or re.search(r"[,;*\s]",owner):
        raise ValueError("unbound owner")
    return sha256(owner.encode()).hexdigest()


@contextmanager
def _store(folder):
    folder=Path(folder);folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    with closing(sqlite3.connect(folder/"daily_life.sqlite3",timeout=5)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS activities(owner TEXT, slot INTEGER, title TEXT, body TEXT, link TEXT, PRIMARY KEY(owner,slot))")
        db.execute("CREATE TABLE IF NOT EXISTS feed_visits(owner TEXT,event TEXT,site TEXT,title TEXT,link TEXT,excerpt TEXT,device TEXT,reply TEXT,stamp INTEGER,PRIMARY KEY(owner,event))")
        db.execute("CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY, owner TEXT, event TEXT, due INTEGER, body TEXT, state TEXT, UNIQUE(owner,event))")
        yield db


def _read_article():
    with httpx.Client(timeout=6,trust_env=False) as client, client.stream("GET",_FEED) as response:
        response.raise_for_status()
        data=bytearray()
        for block in response.iter_bytes():
            data.extend(block)
            if len(data)>2_000_000:
                raise ValueError("large feed")
    if b"<!ENTITY" in data.upper():
        raise ValueError("unexpected feed format")
    for item in ElementTree.fromstring(data).findall("./channel/item"):
        title=" ".join((item.findtext("title") or "").split())[:145]
        url=(item.findtext("link") or "").strip()
        if title and len(url)<350 and urlsplit(url).scheme=="https" and urlsplit(url).hostname in {"www.nasa.gov","science.nasa.gov"}:
            return title,url
    raise ValueError("no readable headline")


_BROWSE = re.compile(r"^(?:小?派蒙[，,、 ]*)?(?:你|自己|替我|帮我|幫我|陪我|现在|現在|用(?:我的)?(?:电脑|電腦)|在(?:我的)?(?:电脑|電腦)上|到|去|随便|隨便|刷刷|刷一下|刷一刷|刷|逛一逛|逛逛|逛一下|逛|看看|看一眼|看)*(B站|哔哩哔哩|知乎(?:日报)?|小[红紅][书書])(?:的)?(?:首页|首頁|信息流|热门|熱門|看点什么|找点好玩的|给我挑一条|吧|呀|呢|。|！|？|[!? ～~])*$",re.I)
_WANDER = {"自己上网逛逛吧","你自己上网玩耍吧","你自己去网上玩会儿","去网上逛逛","去刷点好玩的","给我挑条有意思的"}
_LOOK_BACK = {"刚才那条说的是什么","刚才那条的链接呢","你刚才刷到什么","你刚看到的那条呢","你为什么挑这条","你为什么选它","还记得上次刷到什么吗",
              "你今天刷到了什么","你今天刷到什么了","派蒙最近上网刷到了什么","今天逛到什么好玩的了","你刚才看到什么好玩的"}
_EDGE_SITE = re.compile(
    r"(?:小?派蒙[，,]?)?(?:请|請|帮我|幫我|你|可以|能不能|只|就|直接|先){0,4}(?:用|打开|打開|在)"
    r"(?:我|的|那个|那個|已|已经|已經|登录|登入|登錄|本地|本机|本機|电脑|電腦|上|里面|裡面|当前|當前|常用){0,9}"
    r"(?:Microsoft)?Edge(?:浏览器|瀏覽器|实例|實例|里面|裡面|里|裡|上|中|帮我|幫我|去|[，,]){0,5}"
    r"(?:逛逛|逛|看看|看一下|刷刷|刷一下|刷一刷|刷|看|打开|打開)(B站|哔哩哔哩|知乎|小[红紅][书書])"
    r"(?:的)?(?:首页|首頁|推荐|推薦|信息流|看看有什么|有啥){0,3}[吧呀吗嘛呢]?",re.I)


def _site_label(site, device):
    return "知乎" if site == "zhihu" and device == "电脑上的 Edge 推荐页" else public_feeds.SITES[site]


def recent_card(folder, owner, *, within=None):
    if not (Path(folder) / "daily_life.sqlite3").is_file():
        return None
    with _store(folder) as db:
        row = db.execute("SELECT site,title,link,excerpt,stamp FROM feed_visits WHERE owner=? AND link<>'' ORDER BY stamp DESC,rowid DESC LIMIT 1",(_key(owner),)).fetchone()
    if row and (within is None or int(time.time()) - row["stamp"] <= within):
        return dict(row)
    return None


def browse_request(text):
    if not isinstance(text,str) or len(text)>96:
        return None
    line = re.sub(r"\s+", "",text).rstrip("？?！!。～~")
    edge = _EDGE_SITE.fullmatch(line)
    if edge:
        site = "bili" if edge[1].lower() in ("b站","哔哩哔哩") else "zhihu" if edge[1] == "知乎" else "rednote"
        return "edge/" + site
    if line in _WANDER:
        return "any"
    if line in _LOOK_BACK:
        return "previous"
    if not re.search(r"B站|哔哩哔哩|知乎|小[红紅][书書]",line,re.I):
        return None
    m = _BROWSE.fullmatch(line)
    if not m or not re.search(r"刷|逛|看",line):
        return None
    return "bili" if m[1].lower() in ("b站","哔哩哔哩") else "zhihu" if m[1].startswith("知乎") else "rednote"


def invites_outing(text):
    if not isinstance(text,str) or re.search(r"不用|不要|別刷|别刷|别逛|先不|只听|只聽|假如|假设|翻译|转述|私密",text):
        return False
    return bool(browse_request(text) or re.search(r"(?:刷|逛|挑).{0,12}(?:B站|知乎|小红书|小紅書|有趣|好玩|好看的|视频|視頻)|"
            r"(?:你|派蒙).{0,10}(?:刷到了啥|刷到什么|刷到什麼|新鲜事|新鮮事|网上见闻)|刚才那条.{0,8}(?:链接|说|讲|视频)",text,re.I))


def browse(folder, owner, event, requested, *, now=None):
    key = _key(owner)
    stamp = int(time.time() if now is None else now)
    edge_only = requested.startswith("edge/")
    if edge_only:
        requested = requested.removeprefix("edge/")
        if requested not in public_feeds.SITES:
            raise ValueError("unknown Edge source")
    if requested not in (*public_feeds.SITES, "any", "previous"):
        raise ValueError("unknown source")
    with _store(folder) as db:
        if requested == "previous":
            previous = db.execute("SELECT * FROM feed_visits WHERE owner=? AND link<>'' ORDER BY stamp DESC,rowid DESC LIMIT 1",(key,)).fetchone()
            if not previous:
                return "我的浏览手账还没有夹过原链接。"
            return ("上次我在" + _site_label(previous["site"],previous["device"]) + "看到《" + previous["title"] + "》。" +
                    public_feeds.remark(dict(previous)) + ("\n卡片上还写了：" + previous["excerpt"] if previous["excerpt"] else "") +
                    "\n" + previous["link"])
        known = db.execute("SELECT reply FROM feed_visits WHERE owner=? AND event=?",(key,event)).fetchone()
        if known:
            return known[0]
        recent = db.execute("SELECT link FROM feed_visits WHERE owner=? AND link<>'' ORDER BY stamp DESC LIMIT 60",(key,)).fetchall()
    order = list(public_feeds.SITES)
    first = order[(stamp//5400) % len(order)] if requested == "any" else requested
    notes = []
    winner = None
    device = ""
    sites = [first] if edge_only else [first, *(s for s in order if s != first)]
    for site in sites:
        if __package__:
            from .workstation import online_cards
        else:
            from workstation import online_cards
        cards, route = online_cards(Path(folder).parent, owner, event, site)
        if edge_only and (route != "edge" or not cards):
            return "我这次没从你电脑上的 Edge 拿到这页推荐。电脑在线时，点开派蒙的 Edge 扩展，看看这个站的开关有没有亮。"
        device = ("电脑上的 Edge 推荐页" if route == "edge" else "电脑桥") if cards else "云端"
        if not cards:
            cards, reason = public_feeds.fetch(site)
        else:
            reason = "ok"
        winner = public_feeds.pick(cards, {r["link"] for r in recent})
        if winner:
            break
        why = ("要登录才能看推荐流" if reason == "login_required" else
               "这一批已经翻过" if cards else "这次没拿到可读的公开卡片")
        notes.append(public_feeds.SITES[site] + why)
    if winner:
        reply = ("、".join(notes) + "。我换了个地方。\n" if notes else "") + (
            "我从" + device + "翻到" + _site_label(site,device) + "的一条公开卡片：《" + winner["title"] + "》。" +
            public_feeds.remark(winner) + ("\n卡片摘录：" + winner["excerpt"] if winner["excerpt"] else "") + "\n" + winner["url"])
    else:
        reply = "这趟没找到新东西。" + "；".join(notes) + "。"
    with _store(folder) as db:
        row = winner or {"title":"","url":"","excerpt":""}
        db.execute("INSERT OR IGNORE INTO feed_visits VALUES(?,?,?,?,?,?,?,?,?)",
                   (key,event,site,row["title"],row["url"],row["excerpt"],device,reply,stamp))
        db.execute("DELETE FROM feed_visits WHERE owner=? AND stamp<?",(key,stamp-30*86400))
        return db.execute("SELECT reply FROM feed_visits WHERE owner=? AND event=?",(key,event)).fetchone()[0]


def update_activity(folder,owner,*,now=None):
    """At most one journal activity per 90-minute slot while the traveler is around."""
    stamp=time.time() if now is None else now
    at=datetime.fromtimestamp(stamp,ZONE)
    if not 8<=at.hour<22:
        return ""
    key=_key(owner);slot=int(stamp//5400)
    with _store(folder) as db:
        if db.execute("SELECT 1 FROM activities WHERE owner=? AND slot=?",(key,slot)).fetchone():
            return ""
        # Claim before any network call. A crashed reader never invents a finished activity.
        db.execute("INSERT INTO activities VALUES(?,?,'','','')",(key,slot))
    title,body=_TRAVEL[slot%len(_TRAVEL)];link=""
    if slot%3!=2:
        report = browse(folder,owner,"outing-"+str(slot),"any",now=stamp)
        if "\nhttps://" in report:
            body,link=report.rsplit("\n",1)
            title="网上散步"
    else:
        try:
            title,link=_read_article()
            body="刚翻到 NASA 的一条新标题，《"+title+"》。我把原文夹进手账了。"
        except (OSError,httpx.HTTPError,ValueError,ElementTree.ParseError):
            pass
    with _store(folder) as db:
        db.execute("UPDATE activities SET title=?,body=?,link=? WHERE owner=? AND slot=?",(title,body,link,key,slot))
        db.execute("DELETE FROM activities WHERE owner=? AND slot<?",(key,slot-80))
    return body


def latest_activity(folder,owner,*,now=None):
    key=_key(owner);stamp=time.time() if now is None else now
    if not (Path(folder)/"daily_life.sqlite3").is_file():
        return ""
    with _store(folder) as db:
        row=db.execute("SELECT body,link FROM activities WHERE owner=? AND slot>=? AND body<>'' ORDER BY slot DESC LIMIT 1",(key,int(stamp//5400)-7)).fetchone()
    return (row["body"]+("\n"+row["link"] if row["link"] else "")) if row else ""


_REL = re.compile(r"^(?:小?派蒙[，, ]*)?(?:(?:请|幫我|帮我|請|麻烦你|麻煩你|你)\s*)*(\d{1,4})\s*(分钟|分鐘|小时|小時|天)(?:以后|以後|之后|之後|后|後)提醒我[：:，, ]*(.{1,100})$",re.S)
_CLOCK = re.compile(r"^(?:小?派蒙[，, ]*)?(?:请|請|帮我|幫我)?(今天|明天|后天|後天)\s*(\d{1,2})[:：](\d{2})\s*提醒我[：:，, ]*(.{1,100})$")
_LIST = re.compile(r"^(?:派蒙[，, ]*)?(?:看看|列出|查看|查一下|我有|还有|還有)?(?:我的|什么|什麼|哪些)?(?:待办提醒|待辦提醒|提醒列表|提醒清单|提醒清單|待提醒的事)[。？?!！ ]*$")
_CANCEL = re.compile(r"^(?:派蒙[，, ]*)?取消(?:我的|那条|那條)?提醒\s*[#＃]?(\d{1,9})[。！! ]*$")


def reminder_request(text,*,now=None):
    line=text.strip();at=datetime.now(ZONE) if now is None else now
    if _LIST.fullmatch(line):return ("list",0,"")
    match=_CANCEL.fullmatch(line)
    if match:return ("cancel",int(match[1]),"")
    match=_REL.fullmatch(line)
    if match:
        due=at+timedelta(seconds=int(match[1])*{"分钟":60,"分鐘":60,"小时":3600,"小時":3600,"天":86400}[match[2]])
        body=match[3].strip()
    else:
        match=_CLOCK.fullmatch(line)
        if not match:return None
        if int(match[2])>23 or int(match[3])>59:return ("invalid",0,"")
        due=(at+timedelta(days={"今天":0,"明天":1,"后天":2,"後天":2}[match[1]])).replace(hour=int(match[2]),minute=int(match[3]),second=0,microsecond=0)
        body=match[4].strip()
    if not body or "\n" in body or not 0<(due-at).total_seconds()<=30*86400:return ("invalid",0,"")
    return ("add",int(due.timestamp()),body)


def manage_reminder(folder,owner,event,action):
    key=_key(owner);op,when,body=action
    if op=="invalid":return "给我一个未来 30 天内的时间吧，比如「明天 09:30 提醒我带材料」。"
    with _store(folder) as db:
        if op=="cancel":
            changed=db.execute("UPDATE reminders SET state='cancelled' WHERE owner=? AND id=? AND state='pending'",(key,when)).rowcount
            return "这条提醒已经收起来了。" if changed else "没找到这个编号的待发提醒。"
        if op=="list":
            rows=db.execute("SELECT id,due,body FROM reminders WHERE owner=? AND state='pending' ORDER BY due LIMIT 20",(key,)).fetchall()
            return "\n".join(f"#{r['id']} {datetime.fromtimestamp(r['due'],ZONE):%m-%d %H:%M} {r['body']}" for r in rows) or "目前没有等着发的提醒。"
        ref=sha256(event.encode()).hexdigest()
        if not db.execute("SELECT 1 FROM reminders WHERE owner=? AND event=?",(key,ref)).fetchone():
            if db.execute("SELECT COUNT(*) FROM reminders WHERE owner=? AND state='pending'",(key,)).fetchone()[0]>=20:return "已经有 20 条待发提醒了，先看看提醒列表吧。"
            db.execute("INSERT INTO reminders(owner,event,due,body,state) VALUES(?,?,?,?,'pending')",(key,ref,when,body))
        r=db.execute("SELECT id,due,body,state FROM reminders WHERE owner=? AND event=?",(key,ref)).fetchone()
        return f"记下啦，#{r['id']}，{datetime.fromtimestamp(r['due'],ZONE):%m-%d %H:%M}（UTC+8）提醒你{r['body']}。"


def claim_reminder(folder,owner,*,now=None):
    if not (Path(folder)/"daily_life.sqlite3").is_file():return None
    key=_key(owner);stamp=int(time.time() if now is None else now)
    with _store(folder) as db:
        db.execute("UPDATE reminders SET state='expired' WHERE owner=? AND state='pending' AND due<?",(key,stamp-3600))
        r=db.execute("SELECT id,body FROM reminders WHERE owner=? AND state='pending' AND due<=? ORDER BY due,id LIMIT 1",(key,stamp)).fetchone()
        if not r:return None
        db.execute("UPDATE reminders SET state='sending' WHERE owner=? AND id=?",(key,r['id']))
        return {"token":r['id'],"kind":"reminder","text":"旅行者，之前让我提醒你的事到时间啦："+r['body']}


def finish_reminder(folder,owner,token,delivered):
    with _store(folder) as db:
        db.execute("UPDATE reminders SET state=? WHERE owner=? AND id=? AND state='sending'",
                   ({True:"sent",False:"rejected",None:"unconfirmed"}[delivered],_key(owner),token))
