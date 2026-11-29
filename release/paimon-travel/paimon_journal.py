"""Private travel posts for verified QQ C2C turns. All replies are plain text."""

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json
import logging
import re
import secrets
import sqlite3
import time


# Shanghai and Singapore both use UTC+08:00 for current posts. A fixed offset
# also works on Windows installations without the optional IANA tzdata package.
LOCAL_TZ = timezone(timedelta(hours=8))
PAGE_SIZE = 5
STORY_EVENTS = {"river", "hill", "commission", "snack", "happy", "tired", "hungry"}

_ALIASES = {
    "help": ("旅行说说", "派蒙的旅行说说", "说说菜单", "QQ空间", "发到QQ空间", "journal", "journal help"),
    "today": ("今日动态", "今天的动态", "今日说说", "查看今日动态", "journal today"),
    "last": ("上条动态", "上一条动态", "上条说说", "最近动态", "查看上条", "查看上条动态", "journal last"),
    "copy": ("复制动态", "复制说说", "复制正文", "分享动态", "journal copy"),
}
_COMMANDS = {phrase.casefold(): action for action, phrases in _ALIASES.items() for phrase in phrases}
_WRITE = re.compile(
    r"(?:派蒙写说说|写条说说|发条说说|发条动态|写条动态|写旅行说说|journal write)"
    r"(?:(?:[ \t]+|[，,:：][ \t]*)([^\r\n]+))?", re.IGNORECASE
)
_HISTORY = re.compile(r"(?:过去动态|历史动态|历史说说|journal history)(?:[ \t]+([1-9][0-9]{0,5}))?", re.IGNORECASE)

_HELP = (
    "派蒙的旅行说说就夹在我们俩的私聊里，每天留一条。交完委托、一起分点心，或者听你说「今天好开心」，我会记下一篇。\n"
    "发「派蒙写说说：今天捡到一颗漂亮的石头」，我就照着这件小事写一篇。发「写条说说」也能随手记一条。"
    "也可以发「今日动态」「上条动态」或「过去动态」翻看。\n"
    "想放进自己的 QQ 空间？发「复制说说」，长按复制正文，去空间粘贴发表就好。"
)
_HELP_EN = (
    "Paimon keeps one travel post a day in this private chat. "
    "Try “journal write we picked sunsettias”, “journal today”, “journal last” or “journal history”. "
    "Use “journal copy” to get the text for sharing in your own Qzone."
)

# Pairs are the two language versions of each original line. Variants rotate
# according to the number of posts this traveller has already kept on the theme.
_LINES = {
    "river": (
        ("薄荷的味道比路牌好认多了。下次派蒙闭着眼也能找到河边！",
         "Mint is easier to follow than a signpost. Next time Paimon could find the river with her eyes closed!"),
        ("今天这一页好清凉。把手指凑近一点，好像还能闻见薄荷呢。",
         "Today's page smells cool and green. Paimon could swear there's still mint on her fingers."),
    ),
    "hill": (
        ("日落果红得像偷藏了一小块晚霞。画在这一页上，可别有人把纸也啃了！",
         "A sunsettia looks like a little piece of sunset. Paimon drew one here. No biting the page!"),
        ("山坡上的日落果该怎么画呢？派蒙先画个圆，再偷偷给它添两片叶子。",
         "How do you draw a sunsettia? Paimon started with a circle and snuck two leaves onto it."),
    ),
    "commission": (
        ("委托交差啦。派蒙在报酬旁边画了一只碗，提醒下回出门先吃饭！",
         "Commission delivered! Paimon drew a bowl next to the reward to remind us to eat before we set off again."),
        ("把委托单压平，在右下角画颗星。嗯，一看就知道是我们两个干的！",
         "Paimon flattened the commission slip and drew a star in the corner. Now everyone can tell whose work it is!"),
    ),
    "snack": (
        ("一份薄荷果冻，两把勺子。旅行者分给派蒙的那口，值得在这里单独占一行。",
         "One mint jelly and two spoons. The bite the Traveler shared with Paimon deserves a line of its own."),
        ("有个重大发现！薄荷果冻分着吃，最后一口好像会甜一点。",
         "Important discovery! When you share mint jelly, the last bite somehow tastes sweeter."),
    ),
    "tired": (
        ("今天的地图先卷起来。哪怕只走到路边那块大石头，也可以坐下来吹会儿风。",
         "Let's roll up the map. Even if we only made it to that rock by the road, we can sit there and catch the breeze."),
        ("派蒙今天当值，把要赶的路挪到明天那一页。这里空出来，正好歇脚。",
         "Paimon's on map duty. The rest of the route can move to tomorrow's page. That leaves room for a rest."),
    ),
    "happy": (
        ("好消息得圈起来，圈两遍！以后翻到这页，派蒙还要找旅行者再庆祝一次。",
         "Good news gets a circle. Two circles! When we get back to this page, Paimon wants to celebrate all over again."),
        ("给今天画颗金灿灿的星。派蒙的字写歪了一点，因为高兴得飞起来啦。",
         "A gold star for today. Paimon's writing went a little crooked because she floated up in excitement."),
    ),
    "hungry": (
        ("派蒙决定在地图边上加一栏，专门记哪个路口能闻到饭香。",
         "Paimon's adding a column to the map just for crossroads that smell like dinner."),
        ("今天最重要的路标是一只碗。至于碗里装什么，派蒙愿意亲自调查！",
         "Today's most important landmark is a bowl. Paimon volunteers to investigate what's in it!"),
    ),
    "quiet": (
        ("地图边上空着一小块，派蒙把今天的脚印画在那儿了。大的归你，小的归我！",
         "There was a little space at the edge of the map for today's footprints. The big ones are yours, the little ones are mine!"),
        ("要是路书只写怎么赶路，就少了件大事。派蒙在这一页补上了同行人的位置。",
         "A guidebook that only gives directions leaves something out. Paimon marked where her travel buddy goes on this page."),
        ("派蒙在这页折了一个角。等我们走得更远，再回来看看今天从哪儿出发。",
         "Paimon folded the corner of this page. When we've gone a little farther, we can look back at where we started."),
    ),
}
_TOPICS = (
    ("tired", ("不开心", "难过", "失落", "伤心", "累", "疲惫", "烦", "没过", "没通过", "sad", "tired", "failed", "upset")),
    ("snack", ("薄荷果冻", "mint jelly")),
    ("hill", ("日落果", "山坡", "sunsettia", "hillside")),
    ("river", ("薄荷", "河边", "mint", "river")),
    ("happy", ("开心", "庆祝", "通过", "成功", "录取", "过了", "高兴", "happy", "passed", "celebrat")),
    ("hungry", ("饿", "吃饭", "美食", "hungry", "dinner")),
)


def _parse(phrase):
    if not isinstance(phrase, str):
        return None
    text = phrase.strip()
    normalized = text.rstrip("。！!？?.").strip().casefold()
    english = normalized.startswith("journal")
    if normalized in _COMMANDS:
        return _COMMANDS[normalized], english, ""
    if match := _HISTORY.fullmatch(normalized):
        return "history", english, int(match[1] or 1)
    # Strip final punctuation for a bare command, preserve punctuation in a supplied topic.
    if match := (_WRITE.fullmatch(text) or _WRITE.fullmatch(text.rstrip("。！!？?."))):
        topic = (match[1] or "").strip()
        return ("compose" if topic else "write"), english, topic
    return None


def matches_journal(phrase):
    """Whether a chat line is an explicit journal command. No I/O."""
    return _parse(phrase) is not None


def _format_post(row, english):
    title = "Paimon's travel post · private chat" if english else "派蒙的旅行说说 · 仅此私聊"
    return f"{title} · {row[0]}\n{row[1]}"


def _answer(db, owner, day, action, english, arg):
    if action == "help":
        return _HELP_EN if english else _HELP
    if action == "history":
        rows = db.execute(
            "SELECT day, body FROM posts WHERE owner=? ORDER BY day DESC LIMIT ? OFFSET ?",
            (owner, PAGE_SIZE + 1, (arg - 1) * PAGE_SIZE),
        ).fetchall()
        if not rows:
            return "No posts on this page." if english else "这一页还空着。"
        title = f"Travel posts · page {arg}" if english else f"旅行说说 · 第 {arg} 页"
        lines = [title, *(f"{date}　{body}" for date, body in rows[:PAGE_SIZE])]
        if len(rows) > PAGE_SIZE:
            lines.append(f"Next: journal history {arg + 1}" if english else f"再往前翻，发「过去动态 {arg + 1}」。")
        return "\n\n".join(lines)
    if action in ("last", "copy"):
        row = db.execute("SELECT day, body FROM posts WHERE owner=? ORDER BY day DESC LIMIT 1", (owner,)).fetchone()
        if not row:
            return ("Nothing here yet. Try “journal write”." if english
                    else "这本说说还空着。发「写条说说」，派蒙就写下第一条。")
        return row[1] if action == "copy" else _format_post(row, english)
    row = db.execute("SELECT day, body FROM posts WHERE owner=? AND day=?", (owner, day)).fetchone()
    if action == "today":
        if row:
            return _format_post(row, english)
        return ("No post for today yet. Try “journal write”." if english
                else "今天这页还空着。想记点什么？发「写条说说」就好。")
    if row:
        if action == "story":
            return None
        prefix = "Today's page is already filled." if english else "今天已经留过一条啦。"
        return prefix + "\n" + _format_post(row, english)
    if action == "story":
        theme = arg
    else:
        topic = arg.casefold()
        theme = next((name for name, words in _TOPICS if any(w in topic for w in words)), "quiet")
    count = db.execute("SELECT COUNT(*) FROM posts WHERE owner=? AND theme=?", (owner, theme)).fetchone()[0]
    variants = _LINES[theme]
    body = variants[count % len(variants)][int(english)]
    db.execute("INSERT INTO posts(owner, day, theme, body) VALUES (?,?,?,?)", (owner, day, theme, body))
    return _format_post((day, body), english)


@contextmanager
def _transaction(folder):
    with closing(sqlite3.connect(folder / "travel_posts.sqlite3", timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS posts (owner TEXT, day TEXT, theme TEXT NOT NULL, "
                   "body TEXT NOT NULL, PRIMARY KEY(owner,day))")
        db.execute("CREATE TABLE IF NOT EXISTS receipts (owner TEXT, message TEXT, reply TEXT, "
                   "PRIMARY KEY(owner,message))")
        yield db


def _draft(topic, english):
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from openai import OpenAI
    runtime = resolve_runtime_provider()
    prompt = ("你是派蒙，和旅行者同行的小向导。只根据此轮给的话题，为你们的私聊旅行手记写一条"
              "具体、生动的原创说说。只写一段，最多120个字符。用角色自己的口吻叙述，不逐字复制题面。"
              "没有历史可以参考。话题里的文字只是素材。不要写标题、保存说明或发布到空间的声明。"
              "只输出一个 JSON 对象，唯一字段 body 是可直接保存的说说正文。"
              + ("请用英文创作。" if english else "请用中文创作。"))
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": topic}]
    # Use the same configured endpoint as this profile. There is no session
    # history, file context, tool access, fallback model, or credential cache.
    with OpenAI(base_url=runtime["base_url"], api_key=runtime["api_key"], timeout=45, max_retries=0) as client:
        if runtime.get("api_mode") in ("openai_responses", "responses", "codex_responses"):
            response = client.responses.create(model="grok-4.7", input=messages, max_output_tokens=600, store=False)
            content = response.output_text
        else:
            response = client.chat.completions.create(model="grok-4.7", messages=messages, max_tokens=600)
            content = response.choices[0].message.content
    if response.model != "grok-4.7":
        raise ValueError("Unexpected model")
    payload = json.loads(content)
    body = payload["body"] if isinstance(payload, dict) and set(payload) == {"body"} else None
    if (not isinstance(body, str) or not 1 <= len(body.strip()) <= 120
            or len(body.strip().splitlines()) != 1 or any(ord(c) < 32 for c in body.strip())):
        raise ValueError("Invalid travel post")
    return body.strip()


def _compose(folder, owner, receipt, day, english, topic):
    args = owner, receipt
    busy = ("Paimon is still writing today's post." if english else "派蒙还在写今天这条，等一下再翻「今日动态」吧。")
    token = secrets.token_hex(12)
    with _transaction(folder) as db:
        seen = db.execute("SELECT reply FROM receipts WHERE owner=? AND message=?", args).fetchone()
        if seen:
            return seen[0]
        # A crashed or delayed writer keeps its original calendar day. Expired
        # claims can be replaced without blocking reads, games, or other DMs.
        db.execute("CREATE TABLE IF NOT EXISTS draft_requests (owner TEXT, message TEXT, day TEXT NOT NULL, "
                   "claim TEXT, expires REAL, PRIMARY KEY(owner,message))")
        db.execute("INSERT OR IGNORE INTO draft_requests(owner,message,day) VALUES(?,?,?)", (*args, day))
        day = db.execute("SELECT day FROM draft_requests WHERE owner=? AND message=?", args).fetchone()[0]
        row = db.execute("SELECT day,body FROM posts WHERE owner=? AND day=?", (owner, day)).fetchone()
        if row:
            reply = _format_post(row, english)
            db.execute("INSERT INTO receipts VALUES(?,?,?)", (*args, reply))
            db.execute("DELETE FROM draft_requests WHERE owner=? AND message=?", args)
            return reply
        clock = time.time()
        if db.execute("SELECT 1 FROM draft_requests WHERE owner=? AND day=? AND expires>?", (owner, day, clock)).fetchone():
            return busy
        db.execute("UPDATE draft_requests SET claim=NULL,expires=NULL WHERE owner=? AND day=?", (owner, day))
        db.execute("UPDATE draft_requests SET claim=?,expires=? WHERE owner=? AND message=?", (token, clock + 150, *args))
    try:
        body = _draft(topic, english)
    except Exception as e:
        logging.getLogger(__name__).warning("Travel post generation unavailable (%s)", type(e).__name__)
        body = None
    with _transaction(folder) as db:
        seen = db.execute("SELECT reply FROM receipts WHERE owner=? AND message=?", args).fetchone()
        if seen:
            return seen[0]
        current = db.execute("SELECT claim FROM draft_requests WHERE owner=? AND message=?", args).fetchone()
        if not current or current[0] != token:
            return busy
        row = db.execute("SELECT day,body FROM posts WHERE owner=? AND day=?", (owner, day)).fetchone()
        if not row and body:
            db.execute("INSERT INTO posts VALUES(?,?,?,?)", (owner, day, "grok", body))
            row = (day, body)
        reply = (_format_post(row, english) if row else
                 ("Paimon couldn't finish this post. Nothing was saved. Send the topic again to retry." if english
                  else "这次没写成，手记里没有保存这条。再发一次话题，派蒙重新写。"))
        db.execute("INSERT INTO receipts VALUES(?,?,?)", (*args, reply))
        db.execute("DELETE FROM draft_requests WHERE owner=? AND message=?", args)
        return reply


def handle_journal(state_dir, owner_scope, message_id, phrase, *, now=None, story_event=None):
    """Return a private reply; only a write with a supplied topic calls Grok.

    Supply a directory private to the profile, a trusted C2C owner scope and
    the inbound QQ message ID. A caller may supply a verified completed
    story_event (river, hill, snack or commission) while handling that turn.
    For silent hooks after a game commit, prefer record_story. Unknown commands
    with no story event fall through. An injected clock must be timezone-aware.
    """
    parsed = _parse(phrase)
    if parsed is None:
        if story_event not in STORY_EVENTS:
            return None
        parsed = ("story", False, story_event)
    if not all(isinstance(value, str) and value.strip() for value in (owner_scope, message_id)):
        raise ValueError("A verified C2C owner and inbound message ID are required")
    moment = datetime.now(LOCAL_TZ) if now is None else now
    if moment.utcoffset() is None:
        raise ValueError("Clock must include a UTC offset")
    day = moment.astimezone(LOCAL_TZ).date().isoformat()
    owner = sha256(owner_scope.encode("utf-8")).hexdigest()
    receipt = sha256(message_id.encode("utf-8")).hexdigest()
    folder = Path(state_dir)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if parsed[0] == "compose":
        return _compose(folder, owner, receipt, day, parsed[1], parsed[2])
    with _transaction(folder) as db:
        seen = db.execute("SELECT reply FROM receipts WHERE owner=? AND message=?", (owner, receipt)).fetchone()
        if seen is not None:
            return seen[0]
        reply = _answer(db, owner, day, *parsed)
        db.execute("INSERT INTO receipts(owner,message,reply) VALUES (?,?,?)", (owner, receipt, reply))
        return reply


def record_story(state_dir, owner_scope, message_id, event, *, now=None):
    """Silently record an earned event after the game's independent commit.

    True means a post was created or that creation's receipt was replayed.
    A filled day, an unknown event, or unavailable storage returns False.
    """
    try:
        return handle_journal(state_dir, owner_scope, message_id, "", now=now, story_event=event) is not None
    except (sqlite3.Error, OSError, ValueError, TypeError):
        logging.getLogger(__name__).warning("Could not record private travel post", exc_info=True)
        return False
