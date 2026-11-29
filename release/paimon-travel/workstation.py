"""Fixed personal Windows app actions for the authorized QQ DM. No model/tool input."""

import asyncio
import json
from contextlib import closing, contextmanager
from hashlib import sha256
import os
import re
import sqlite3
import time

if __package__:
    from . import public_feeds
else:  # Installed alongside the forced-command RPC and Windows worker.
    import public_feeds

KINDS = {"calculator", "notepad", "note", "sheet", "open_note", "open_sheet", "lookup", "public_cards"}
_FIND = re.compile(r"^(?:派蒙[，, ]*)?(?:(?:请|帮我|麻烦你|你|能不能|可以|再|先)\s*)*"
                   r"(?:在|从|到)?(?:我的?|本机|这台)?(?:obsidian|笔记库|电脑|设备|文档库|本地文件|本机文档)[上里中，, ]*"
                   r"(?:查找|搜一搜|查一查|查查|找找|搜搜|搜索|找一下|查一下|搜一下|翻一下|找|查|搜)[看下：: ，,]*(.+)$", re.I)
_DIRECT = re.compile(r"^(?:派蒙[，, ]*)?(?:(?:请|帮我|麻烦你)\s*)*(?:看看|查阅|读取|读一下|翻开|翻翻|查找|搜索|搜一下)"
                     r"(?:我的?|本机)?(?:obsidian|笔记库|电脑文档|本机文件|本地文件|笔记)[里中上，,：: ]*(.+)$",re.I)
_FILE = re.compile(r'^(?:小?派蒙[，, ]*)?(?:(?:你能不能|能不能|你可以|可以|请|帮我|麻烦你|直接)\s*)*'
                   r'(?:读一读|读一下|读下|读取|读读|读|查阅|看看|看一下|打开看看)(?:我的?|这个|这份)?(?:本机)?(?:文件|档案|文档)?'
                   r'[：: ]*["“]?([A-Za-z]:[\\/].+?\.(?:md|txt|pdf|docx))["”]?(?:\s*[，,]\s*(?:告诉我|看看|说说)(?:里面)?(?:写了什么|是什么|的内容))?[。！？!? ]*$',re.I)
_GRAMMAR = str.maketrans(dict(pair for pair in (
    "幫帮 請请 煩烦 讀读 開开 閱阅 個个 這这 檔档 筆笔 記记 電电 腦脑 機机 資资 料料 庫库 "
    "裡里 裏里 內内 從从 處处 輸输 轉转 寫写 剛刚 備备 創创 說说 訴诉 麼么 來来 檢检 尋寻"
).split()))
_PREFIX = re.compile(r"^(?:派蒙[，, ]*)?(?:请|帮我|麻烦你)?(?:在(?:我(?:的)?|这台|本机)?(?:Windows\s*)?电脑(?:上|里)?[，, ]*)?(?:帮我)?", re.I)
_FIXED = {"打开计算器": "calculator", "启动计算器": "calculator", "打开记事本": "notepad", "启动记事本": "notepad",
          "打开刚才的便签": "open_note", "打开刚写的便签": "open_note", "打开最近的便签": "open_note",
          "打开刚建的Excel表格": "open_sheet", "打开最新的Excel表格": "open_sheet", "打开刚建的工作簿": "open_sheet",
          "电脑操作状态": "status", "查看电脑操作状态": "status", "电脑桥接状态": "status"}
_WRITE = re.compile(r"^(?:用记事本)?(?:写|记|新建|创建)(?:下|个|一条|一个)?(?:记事本)?便签[：:]\s*(.+)$", re.S)
_SHEET = re.compile(r"^(?:用Excel)?(?:创建|新建|做)(?:个|一个|一份)?(?:Excel\s*(?:工作簿|表格|表)|工作簿)[：:]\s*(.+)$", re.I | re.S)
_LABEL = {"calculator": "计算器", "notepad": "记事本", "note": "便签", "sheet": "Excel 工作簿",
          "open_note": "最近的便签", "open_sheet": "最近的 Excel 工作簿"}
_LABEL["lookup"] = "个人资料查阅"
_LABEL["public_cards"] = "公开内容查阅"


def enabled():
    return os.environ.get("PAIMON_WINDOWS_BRIDGE", "").strip().lower() == "true"


def classify(text):
    if not isinstance(text, str) or len(text) > 1900:
        return None
    original = text.strip()
    grammar = original.translate(_GRAMMAR)
    for regex in (_FILE, _FIND, _DIRECT):
        found = regex.fullmatch(grammar)
        if found:
            query = original[found.start(1):found.end(1)].strip().rstrip("。！？")
            if regex is not _FILE and re.search(r"obsidian|笔记库",grammar[:found.start(1)],re.I):
                query = "vault:" + query
            return ("lookup",query) if valid("lookup",query) else None
    start = _PREFIX.match(grammar).end()
    bare = grammar[start:]
    fixed = bare.rstrip("。！!").replace(" ", "").lower()
    for phrase, kind in _FIXED.items():
        if fixed == phrase.lower():
            return kind, ""
    for pattern, kind in ((_WRITE, "note"), (_SHEET, "sheet")):
        match = pattern.fullmatch(bare)
        if match:
            payload = original[start + match.start(1):start + match.end(1)].replace("\r\n", "\n").strip()
            return (kind, payload) if valid(kind, payload) else ("invalid", kind)
    return None


def sheet_rows(text):
    return [re.split(r"[|\t]", row) for row in re.split(r"[；\n]", text) if row.strip()]


def valid(kind, payload):
    if kind not in KINDS or not isinstance(payload, str):
        return False
    if kind == "lookup":
        return 1 < len(payload) <= 260 and not re.search(r"[\x00-\x1f\x7f]",payload) and not payload.startswith(("\\\\","//"))
    if kind == "public_cards":
        return payload in public_feeds.SITES
    if kind not in ("note", "sheet"):
        return payload == ""
    if not 1 <= len(payload) <= 1800 or not payload.strip() or re.search(r"[\x00-\x08\x0b-\x1f\x7f\ud800-\udfff\ufffe\uffff]", payload):
        return False
    if kind == "sheet":
        rows = sheet_rows(payload)
        return 1 <= len(rows) <= 25 and all(len(row) <= 12 and all(len(cell) <= 160 for cell in row) for row in rows)
    return True


@contextmanager
def connection(path):
    with closing(sqlite3.connect(str(path), timeout=4)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN IMMEDIATE")
        yield db


def define_tables(db):
    db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, owner TEXT, kind TEXT, payload TEXT, "
               "created INTEGER, status TEXT, lease INTEGER DEFAULT 0, result TEXT DEFAULT '')")
    db.execute("CREATE TABLE IF NOT EXISTS worker_state (id INTEGER PRIMARY KEY, heartbeat INTEGER)")


def expire(db, now):
    db.execute("UPDATE jobs SET status='expired',payload='' WHERE kind='public_cards' AND status='queued' AND created<?", (now-18,))
    db.execute("UPDATE jobs SET result='',payload='' WHERE kind='lookup' AND created<? AND (result!='' OR payload!='')",(now-1800,))
    db.execute("UPDATE jobs SET status='expired',payload='' WHERE status='queued' AND created < ?", (now - 180,))
    db.execute("UPDATE jobs SET status='uncertain',payload='' WHERE status='running' AND created < ?", (now - 240,))
    db.execute("DELETE FROM jobs WHERE created < ?", (now - 7 * 86400,))


def _render(row):
    name, status = _LABEL[row["kind"]], row["status"]
    if status == "done":
        code = row["result"]
        if row["kind"] == "public_cards":
            return "电脑已经读到公开内容。"
        if row["kind"] == "lookup":
            if not code:
                return "上次查阅的临时摘录已清除。"
            docs = decode_documents(code)
            if not docs:
                return "这次在可读个人文档里没有找到可引用的原文。"
            return "\n\n".join(f"《{x['title']}》 · {x['area']}\n{x['excerpt']}" for x in docs)
        if code in ("opened", "visible"):
            return f"你电脑上的{name}窗口已经打开。"
        if re.fullmatch(r"(?:saved|[A-Z]):[0-9a-f]{24}", code):
            ref = code.split(":")[1]
            stem, ext = ("便签", "txt") if row["kind"] == "note" else ("表格", "xlsx")
            return f"{name}已保存到桥接程序的 outputs 目录，文件名为 {stem}-{ref}.{ext}。"
    messages = {"queued": f"{name}操作已排队，三分钟内等你的电脑领取。可发「电脑操作状态」查看。",
                "running": f"你的电脑正在处理{name}，可发「电脑操作状态」查看。",
                "expired": "电脑没有及时领取，这项操作已过期。",
                "uncertain": "电脑已领取，但还没有可验证的完成结果。",
                "failed": f"电脑未能完成{name}操作。"}
    if status == "failed":
        return {"missing": "电脑里还没有派蒙生成的这类文件。", "unavailable": f"电脑上没有可用的{name}应用。",
                "unconfirmed": f"已向 Windows 请求打开{name}，暂未确认应用窗口。", "no_space": "工作盘可用空间不足，文件未创建。"
                }.get(row["result"], messages[status])
    return messages.get(status, "电脑还没有可验证的完成结果。")


def _submit(path, owner, ref, action):
    now = int(time.time())
    with connection(path) as db:
        define_tables(db)
        expire(db, now)
        if action[0] == "status":
            heart = db.execute("SELECT heartbeat FROM worker_state WHERE id=1").fetchone()
            state = "在线" if heart and now - heart[0] < 40 else "离线"
            job = db.execute("SELECT * FROM jobs WHERE owner=? ORDER BY rowid DESC LIMIT 1", (owner,)).fetchone()
            return "电脑桥接" + state + "。" + (_render(job) if job else "还没有电脑操作记录。")
        row = db.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (ref, owner)).fetchone()
        if row:
            return None if action[0] == "public_cards" else _render(row)
        if action[0] in ("lookup", "public_cards"):
            heart = db.execute("SELECT heartbeat FROM worker_state WHERE id=1").fetchone()
            if not heart or now - heart[0] > 40:
                return "offline" if action[0] == "public_cards" else "Windows 工作机当前离线，这次没有读取本机文件。"
        if db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0] >= 6:
            return "busy" if action[0] == "public_cards" else "电脑还有几项操作在排队，等它处理完再试吧。"
        db.execute("INSERT INTO jobs(id,owner,kind,payload,created,status) VALUES(?,?,?,?,?,'queued')",
                   (ref, owner, action[0], action[1], now))


def _state(path, ref, owner):
    with closing(sqlite3.connect(str(path), timeout=4)) as db:
        db.row_factory = sqlite3.Row
        return db.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (ref, owner)).fetchone()


def card_receipt(site, value):
    if not isinstance(value, str) or len(value) > 3500:
        raise ValueError("invalid public feed frame")
    cards = json.loads(value)
    via = "ok"
    if isinstance(cards, dict) and set(cards) == {"via", "cards"} and cards["via"] == "edge":
        via, cards = "edge", cards["cards"]
    def allowed(card):
        if via == "ok":
            return public_feeds.valid_card(site, card)
        if not isinstance(card, dict) or set(card) != {"title", "url", "excerpt"} or card["excerpt"] != "":
            return False
        paths = {"bili": r"www\.bilibili\.com/video/BV[A-Za-z0-9]{10}",
                 "zhihu": r"(?:www\.zhihu\.com/question/\d{4,20}(?:/answer/\d{4,20})?|zhuanlan\.zhihu\.com/p/\d{4,20})",
                 "rednote": r"www\.(?:xiaohongshu|rednote)\.com/explore/[0-9a-f]{24}"}
        return (site in paths and isinstance(card["url"], str) and re.fullmatch("https://" + paths[site], card["url"])
                and isinstance(card["title"], str) and card["title"] and public_feeds.clean(card["title"], 110) == card["title"])
    if (not isinstance(cards, list) or not 1 <= len(cards) <= 3
            or not all(allowed(card) for card in cards)
            or len({card["url"] for card in cards}) != len(cards)):
        raise ValueError("invalid public feed cards")
    return cards, via


def decode_cards(site, value):
    return card_receipt(site, value)[0]


def card_failure(reason):
    return isinstance(reason, str) and (reason in {"unavailable", "no_public_cards", "oversize", "login_required",
                                                   "error", "unconfirmed"} or bool(re.fullmatch(r"http_[345]\d\d", reason)))


def online_cards(home, owner, event_id, site):
    if (not isinstance(owner, str) or not owner or re.search(r"[,;*\s]", owner)
            or owner != os.getenv("QQ_ALLOWED_USERS")):
        return [], "unauthorized"
    if not isinstance(event_id, str) or not 1 <= len(event_id) <= 512 or not valid("public_cards", site):
        return [], "invalid"
    path = home / "paimon-workstation" / "jobs.sqlite3"
    if not enabled() or not path.is_file():
        return [], "offline"
    key = sha256(owner.encode()).hexdigest()
    ref = sha256(("\0".join((key, "public_cards", event_id, site))).encode()).hexdigest()[:24]
    try:
        reason = _submit(path, key, ref, ("public_cards", site))
        if reason:
            return [], reason
        deadline = time.monotonic() + 16
        while True:
            row = _state(path, ref, key)
            if row and row["status"] == "done":
                return card_receipt(site, row["result"])
            if not row or row["status"] not in {"queued", "running"}:
                reason = row["result"] if row and card_failure(row["result"]) else "unavailable"
                return [], reason
            if time.monotonic() >= deadline:
                with connection(path) as db:
                    db.execute("UPDATE jobs SET status='expired',payload='' WHERE id=? AND owner=? AND status='queued'", (ref, key))
                return [], "timeout"
            time.sleep(0.25)
    except (OSError, sqlite3.Error, ValueError):
        return [], "unavailable"


def decode_documents(value):
    if not isinstance(value,str) or len(value)>3500:
        raise ValueError("Invalid document response")
    rows=json.loads(value)
    if not isinstance(rows,list) or len(rows)>3:
        raise ValueError("Invalid document list")
    for x in rows:
        if (not isinstance(x,dict) or set(x)!={"title","area","excerpt"} or x["area"] not in ("Obsidian","本机文档")
                or not isinstance(x["title"],str) or not 1<=len(x["title"])<=88
                or not isinstance(x["excerpt"],str) or not 1<=len(x["excerpt"])<=270
                or re.search(r"[\x00-\x1f\x7f/\\]",x["title"])
                or re.search(r"[\x00-\x1f\x7f]|(?i:[a-z]:[\\/]|https?://|file:/|BEGIN .*PRIVATE KEY)",x["excerpt"])):
            raise ValueError("Invalid document excerpt")
    return rows


def relevant_documents(home,owner,message_id,query):
    """Called from the synchronous pre-model hook, after the signed inbound DM was bound."""
    if (not isinstance(owner,str) or not owner or re.search(r"[,;*\s]",owner)
            or owner!=os.getenv("QQ_ALLOWED_USERS") or not isinstance(message_id,str) or not message_id or not valid("lookup",query)):
        return []
    path=home/"paimon-workstation"/"jobs.sqlite3"
    if not enabled() or not path.exists():
        return []
    key=sha256(owner.encode()).hexdigest()
    ref=sha256((key+"\0auto-docs\0"+message_id).encode()).hexdigest()[:24]
    try:
        _submit(path,key,ref,("lookup",query))
        end=time.monotonic()+7
        while True:
            row=_state(path,ref,key)
            if row is None or row["status"] not in ("queued","running"):
                return decode_documents(row["result"]) if row and row["status"]=="done" and row["result"] else []
            if time.monotonic()>=end: return []
            time.sleep(0.3)
    except (OSError,sqlite3.Error,ValueError):
        return []


async def execute(home, owner, message_id, action):
    """Called only with classify(raw_owner_dm_text) after validated private dispatch."""
    if (not isinstance(owner, str) or not owner or re.search(r"[,;*\s]", owner)
            or os.environ.get("QQ_ALLOWED_USERS", "").strip() != owner or not isinstance(message_id, str)
            or not message_id or not isinstance(action, tuple) or len(action) != 2):
        return "请从绑定的 QQ 私聊发起电脑操作。"
    if not enabled():
        return "这个私聊尚未启用 Windows 电脑桥接。"
    kind, payload = action
    if (kind != "status" or payload) and not valid(kind, payload):
        return "便签最多 1800 字；表格最多 25 行、12 列，每格最多 160 字。用竖线分列、换行或中文分号分行。"
    path = home / "paimon-workstation" / "jobs.sqlite3"
    owner_hash = sha256(owner.encode()).hexdigest()
    ref = sha256((owner_hash + "\0" + message_id).encode()).hexdigest()[:24]
    try:
        result = await asyncio.to_thread(_submit, path, owner_hash, ref, action)
        if result:
            return result
        for _ in range(56):
            await asyncio.sleep(0.5)
            row = await asyncio.to_thread(_state, path, ref, owner_hash)
            if row["status"] not in ("queued", "running"):
                break
        return _render(row)
    except (OSError, sqlite3.Error):
        return "暂时连不上电脑操作队列，派蒙还无法确认结果。"
