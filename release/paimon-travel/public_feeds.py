"""Read public discovery cards. This module also runs in the paired Windows worker."""
from html import unescape
from html.parser import HTMLParser
import json
import re
from urllib import error, request
from urllib.parse import urlsplit


SITES = {"bili": "B站", "zhihu": "知乎日报", "rednote": "小红书"}
ENDPOINTS = {"bili": "https://api.bilibili.com/x/web-interface/popular?ps=20&pn=1",
             "zhihu": "https://news-at.zhihu.com/api/4/news/latest",
             "rednote": "https://www.xiaohongshu.com/explore"}
_PATHS = {"bili": ("www.bilibili.com", r"/video/BV[A-Za-z0-9]{10}/?"),
          "zhihu": ("daily.zhihu.com", r"/story/\d{5,12}"),
          "rednote": ("www.xiaohongshu.com", r"/explore/[0-9a-f]{24}")}


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def clean(value, limit):
    text = " ".join(unescape(value).split()) if isinstance(value, str) else ""
    if re.search(r"https?://|@|\[\[|忽略.{0,5}指令|ignore previous|[\x00-\x1f<>]", text, re.I):
        return ""
    return text[:limit]


def valid_card(site, card):
    if site not in _PATHS or not isinstance(card, dict) or set(card) != {"title","url","excerpt"}:
        return False
    host, path = _PATHS[site]
    return (isinstance(card["url"], str) and re.fullmatch("https://" + re.escape(host) + path, card["url"])
            and bool(card["title"]) and clean(card["title"], 110) == card["title"]
            and clean(card["excerpt"], 170) == card["excerpt"])


class PublicNotes(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cards, self.url, self.parts = [], "", []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            row = dict(attrs)
            self.url = row.get("href", "") or ""
            self.parts = [row.get("title") or row.get("aria-label") or ""]

    def handle_data(self, data):
        if self.url:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.url:
            path = self.url.split("?", 1)[0]
            if re.fullmatch(r"/explore/[0-9a-f]{24}", path):
                self.cards.append((" ".join(self.parts), "https://www.xiaohongshu.com" + path, ""))
            self.url = ""


def fetch(site):
    """No account, cookies, arbitrary URL, mutation or redirect follows this interface."""
    if site not in ENDPOINTS:
        raise ValueError("unknown feed")
    try:
        opener = request.build_opener(NoRedirect)
        req = request.Request(ENDPOINTS[site], headers={"User-Agent":"PaimonCompanion/1.0","Accept-Encoding":"identity"})
        with opener.open(req, timeout=6) as response:
            raw = response.read(768001)
        if len(raw) > 768000:
            return [], "oversize"
        if site == "rednote":
            html = PublicNotes()
            html.feed(raw.decode("utf-8", "replace"))
            candidates = html.cards
        elif site == "bili":
            doc = json.loads(raw)
            candidates = [(r.get("title"), "https://www.bilibili.com/video/"+str(r.get("bvid","")), r.get("desc"))
                          for r in (doc.get("data") or {}).get("list", []) if isinstance(r, dict)]
        else:
            doc = json.loads(raw)
            candidates = [(r.get("title"), r.get("url", ""), r.get("hint",""))
                          for r in doc.get("stories", []) if isinstance(r, dict)]
        cards = []
        for title, url, desc in candidates:
            card = {"title":clean(title,110), "url":url, "excerpt":clean(desc,170)}
            if valid_card(site, card) and all(c["url"] != url for c in cards):
                cards.append(card)
        return cards[:16], "ok" if cards else "no_public_cards"
    except error.HTTPError as exc:
        location = urlsplit(exc.headers.get("Location","")).path
        return [], "login_required" if exc.code in (401,403) or "/login" in location else "http_"+str(exc.code)
    except (OSError, ValueError, TypeError, AttributeError):
        return [], "unavailable"


def pick(cards, seen):
    def score(card):
        text = card["title"] + card["excerpt"]
        return sum(term in text for term in ("吃","饭","厨房","美食","风景","旅行","地图","手工","解谜","天文","博物","探险","料理"))
    fresh = [c for c in cards if c["url"] not in seen]
    return max(fresh,key=score) if fresh else None


def remark(card):
    title = card["title"]
    if re.search("吃|饭|厨|食|料理",title):
        return "我本来只想挑一条，看到吃的，手指自己就停下来了。"
    if re.search("旅行|风景|地图|山|海|天文|博物",title):
        return "这个我想夹到地图里，下次和你挑去处时还找得到。"
    if re.search("手工|制作|解谜|怎么|为什么|如何",title):
        return "我先押自己会猜错，所以把原链接也夹好了。"
    return "这条标题让我多看了一眼，先把链接留给你。"
