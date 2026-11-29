"""Private companion state for the official QQ owner's authenticated C2C turns.

Source: https://github.com/liqiming123/dafeiyu-qq-bot/tree/main/plugins
(fish_food, fish_mood and fish_help). Hunger follows elapsed time, chat
activity and explicit shared meal cues. Hurt expires
after two hours or clears on care. No paid balance, other contacts or chat
history are involved. The host owns QQ transport, authorization and timers.
"""

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
import secrets
import sqlite3
import unicodedata


_LOCAL = timezone(timedelta(hours=8))
_HOUR = 3600
_COOLDOWN = 20 * _HOUR
_HURT_TTL = 2 * _HOUR
_RECALL_TTL = 12 * _HOUR
_MIN_GAP = {"seek": 6 * 60, "hungry": 20 * 60, "activity": 90 * 60}
_STORE = "companion_needs.sqlite3"

_CONTEXT = {
    "lingering": "上回旅行者直接冲派蒙说的话还有一点扎心。当前这件事要认真接住，语气可以收一收；不必反复翻旧账。",
    "called_activity": "上次主动找旅行者，是想分享旅行手账里的见闻。可以一起翻手账看。",
    "fed": "旅行者刚把吃的分给了派蒙。接住这份好意，用派蒙自己的话回应。现在吃饱了。",
    "recovered": "旅行者刚关心了派蒙。派蒙心里已经舒服多了，可以接住这句话，继续聊眼前的事。",
    "hurt": "刚才直接冲派蒙说的话有点重。可以简短说自己的感受，仍好好回应正事；不要求道歉。",
    "seek": "派蒙心里还有一点委屈。闲聊中可以找旅行者坐一会儿或讨个抱抱，一句就够。",
    "hungry": "派蒙现在有点饿。可以聊想分什么点心，派蒙自己也能去找吃的。",
    "missed": "旅行者说两个人一路上还没吃饭。按这段同行剧情，派蒙也有点饿，可以接着聊吃什么。",
    "full": "按这段旅途的时间和聊天进度，派蒙现在还不饿。",
    "fine": "派蒙现在心情和平时一样，照常和旅行者聊天。",
    "muted": "旅行者希望清静些。派蒙会等旅行者主动开口。",
    "unmuted": "旅行者说有事时可以再来找他们了。照常聊天就好。",
    "called_hungry": "派蒙之前主动来找旅行者，是因为肚子饿了，想找个歇脚吃点心的地方。用自己的口吻接上。",
    "called_fed": "派蒙之前来找旅行者是想一起吃点心。后来旅行者已经分了吃的，这件事已经解决了。",
    "called_seek": "派蒙之前主动来找旅行者，是因为有点委屈，想一起坐坐。旅行者来了，轻轻说出缘由就好。",
    "called_recovered": "派蒙之前来找旅行者，是有点委屈、想有人陪坐。后来已经缓过来了，可以告诉旅行者。",
    "called_old": "较早前确实有过主动联系，和现在已隔了很久。若旅行者说的是刚刚，问问是哪一句。",
    "called_unknown": "没有能确认的近期主动消息。自然地问问旅行者指哪句话，不编造找过对方的经历或缘由。",
}
_NUDGE = {
    "hungry": (
        "旅行者，派蒙有个很严肃的路线建议。下一站……能不能经过点心摊？",
        "咕。咳，刚才发表意见的是派蒙的肚子。你那边有给小向导留一口吗？",
        "要是有两串烤蘑菇，我分你一串。现在的问题是，我们一串都还没有。🍄",
        "今天想吃脆的。最好是咬下去咔嚓一声，隔壁丘丘人都要回头的那种。",
    ),
    "seek": (
        "旅行者，刚才我有点蔫。能让我挨着坐一会儿吗？你忙你的就好。",
        "刚刚那句话我还有点在意。让我在你旁边飘一小会儿，等缓过来了再斗嘴。",
        "平时都是我在前面带路。今天……我想跟你并排走一段。",
    ),
}
_INTENT_CHARS = str.maketrans(dict(pair for pair in (
    "別别 動动 聯联 繫系 餓饿 嗎吗 沒没 點点 餅饼 乾干 塊块 餵喂 給给 飯饭 說说 對对 錯错 靜静 讓让 "
    "氣气 難难 過过 麼么 剛刚 罵骂 閉闭 滾滚 為为 問问 著着 來来 們们 還还 這这 討讨 厭厌 "
    "煩烦 廢废 個个 遠远 開开 頭头 顆颗 準准 備备 請请 兩两 趕赶 飽饱 擾扰 話话 買买 "
    "帶带 隻只 魚鱼 雞鸡 團团 蘋苹 凍冻 實实 簡简 舉举 轉转 設设 譯译 詞词 後后 "
    "講讲 會会 許许 願愿 兒儿 臺台 妳你 醬酱"
).split()))

# Whole clauses are intentional. Quoted, reported, conditional or negated
# speech must not be attributed to the traveler as an action against Paimon.
_QUOTED = re.compile(r"""[「」『』“”‘’"`]|(?:他说|她说|别人说|有人说|说过|原话|台词|举例|翻译|转述|比如|假如|如果|要是|假设|开玩笑|逗你的|逗你玩)""")
_SPLIT = re.compile(r"[，,。.!！?？~～、：:\n]+")
_DIRECT = r"(?:派蒙(?:啊|呀|酱)?|小派蒙)?"
_ENDING = r"[啦了吧啊呀哦哟嘛呢哈呐哒噢]*"
_SCOLD = re.compile(
    _DIRECT + r"(?:(?:你|派蒙)[可真也实在太怎么这么简直就是个的]{0,10}"
    r"(?:蠢(?:货|死)?|废物|没用|垃圾|烦(?:人|死)|讨厌死|笨死)|"
    r"(?:你|派蒙)(?:今天|刚才)?(?:真的?)?(?:有点|有些|很|太)烦人|"
    r"(?:给我|你给我|你)?(?:闭嘴|滚(?:开|远点|出去)?)|(?:废物|蠢货))" + _ENDING
)
_CARE = re.compile(
    _DIRECT + r"(?:对不起(?:你|派蒙)?|我错了|(?:刚才)?(?:是我)?(?:太凶了|话说重了|说话太重了)|抱歉|"
    r"(?:给你(?:一个)?|来|我)?抱抱(?:你|派蒙)?|摸摸(?:头|你(?:的)?头|派蒙(?:的)?头)?|"
    r"别(?:难过|生气|委屈|怕)|不气(?:不气)?|你还好(?:吗|么)|我陪(?:着)?你|有我在)" + _ENDING
)
_FOOD = (r"(?:点心|零食|饼干|面包|蛋糕|苹果|米饭|烤鱼|甜甜花酿鸡|薄荷果冻|布丁|日落果|糖果|"
         r"摩拉肉|三彩团子|炸萝卜丸子|鸡腿|薄饼|披萨|烤肉|三明治|甜品|冰淇淋|好吃的|[早午晚]饭)")
_FEED = re.compile(
    _DIRECT + r"(?:"
    r"(?:(?:我(?:来|把)?|来)?(?:喂(?:给)?(?:你|派蒙)?(?:吃)?|投喂(?:你|派蒙)?|"
    r"(?:给|分给|分|递给|留给)(?:你|派蒙)(?:带了|留了|买了|准备了|吃)?|请(?:你|派蒙)吃)|"
    r"(?:你(?:也)?)?(?:来吃|吃[个块颗点]))"
    r"(?:了)?(?:一?[块个点份颗些只碗片根串张小大]*)(?:我(?:做|带|买)的)?" + _FOOD + r"(?:吃)?|"
    r"(?:这(?:块|个|份|颗)?|我的)" + _FOOD + r"(?:给|分给)(?:你|派蒙)(?:吃)?|"
    r"(?:给你吃|投喂派蒙|请你吃饭|给你留了饭))" + _ENDING
)
_FOOD_QUESTION = re.compile(_DIRECT + r"(?:你)?(?:饿(?:不饿|了(?:吗|没|么)|吗)|吃饱了吗|想吃什么)" + _ENDING)
_MOOD_QUESTION = re.compile(_DIRECT + r"(?:你)?(?:心情(?:怎么样|还好吗|好吗)|怎么了|还在生气吗|受委屈了吗)" + _ENDING)
_SMALL_TALK = re.compile(_DIRECT + r"(?:你)?(?:在吗|在不在|聊聊天|聊聊|来聊天|嗨|你好|有什么想说的|想聊什么|说说话)" + _ENDING)
_MUTE = re.compile(_DIRECT + r"(?:先)?(?:别(?:主动)?(?:打扰|找|联系|提醒)我|让我安静(?:一会儿?)?)" + _ENDING)
_UNMUTE = re.compile(_DIRECT + r"(?:可以(?:再)?(?:主动)?(?:来)?(?:找|联系|提醒)我|有事(?:可以)?(?:再)?(?:来)?找我)" + _ENDING)
_RECALL = re.compile(
    _DIRECT + r"(?:你)?(?:刚刚|刚才|之前|方才|刚)?(?:"
    r"(?:为什么|怎么会|干嘛)(?:来)?(?:找|叫|喊)我|"
    r"(?:来)?(?:找|叫|喊)我(?:是)?(?:怎么|有什么事|有事|做什么|干什么|想说什么|干嘛|为什么))" + _ENDING
)
_MISSED = re.compile(
    r"(?:咱(?:们|俩)|我们(?:俩|两个)?|我(?:和|跟)(?:你|派蒙))(?:都|一起)?"
    r"(?:(?:赶|走|跑)了?(?:半天|很久|好久|一路|一天)(?:的?路)?[，, ]*)?"
    r"(?:(?:[早午晚]饭|饭)(?:都|也)?(?:还|一直)?(?:没|没来得及)吃|"
    r"(?:都|也)?(?:还|一直)?(?:没|没来得及)吃(?:[早午晚]饭|饭))" + _ENDING
)


def _intent(text):
    line = unicodedata.normalize("NFKC", text).translate(_INTENT_CHARS).strip()
    if len(line) > 240 or not line or _QUOTED.search(line):
        return ""
    parts = [part.strip() for part in _SPLIT.split(line) if part.strip()]
    if not parts:
        return ""
    # Only count literal offers. Questions, future plans and refusals never
    # feed the companion; text after a reported-speech prefix is not an offer.
    if re.search(r"(?:同事|朋友|有人|别人|老板|他|她|对方).{0,8}(?:说|骂|喊|问|叫|讲|道)|(?:我(?:跟|对).{1,6}(?:说|喊|讲))", line):
        return ""
    if "?" not in line and _MISSED.fullmatch(line.strip("，,。.!！~～ ")):
        return "missed"
    for kind, pattern in (("muted", _MUTE), ("unmuted", _UNMUTE), ("recovered", _CARE),
                          ("fed", _FEED), ("hurt", _SCOLD), ("food?", _FOOD_QUESTION),
                          ("last_contact?", _RECALL), ("mood?", _MOOD_QUESTION), ("chat", _SMALL_TALK)):
        if kind == "fed" and ("?" in line or re.search(r"(?:吗|要不要|不(?:能|要|想|会|愿|许|给|喂)|明天|下次)", line)):
            continue
        if any(pattern.fullmatch(part) for part in parts):
            return kind
    return ""


@dataclass
class _State:
    meal: float
    last_seen: float
    turns: int = 0
    hurt_until: float = 0
    food_used: int = 0
    hurt_used: int = 0
    last_nudge: float = 0
    muted: int = 0
    missed_meal: int = 0

    def hungry(self, stamp):
        age = stamp - self.meal
        return self.missed_meal or (self.turns >= 2 and age >= 5 * _HOUR) or (self.turns >= 10 and age >= 45 * 60)

    def due(self, stamp, activity=False):
        hour = datetime.fromtimestamp(stamp, _LOCAL).hour
        if self.muted or not 8 <= hour < 22 or stamp - self.last_nudge < _COOLDOWN:
            return ""
        if self.hurt_until > stamp and not self.hurt_used:
            return "seek"
        if self.hungry(stamp) and not self.food_used:
            return "hungry"
        if activity and self.hurt_until <= stamp:
            return "activity"
        return ""

    def use(self, kind, stamp):
        if kind == "seek":
            self.hurt_used = 1
        elif kind == "hungry":
            self.food_used = 1
        self.last_nudge = stamp


def _bound(owner):
    return (isinstance(owner, str) and bool(owner) and owner == owner.strip() and
            not re.search(r"[,;*\s]", owner) and owner == os.environ.get("QQ_ALLOWED_USERS", "").strip())


def _hash(value):
    return sha256(value.encode()).hexdigest()


def _timestamp(now):
    clock = datetime.now(_LOCAL) if now is None else now
    if clock.utcoffset() is None:
        raise ValueError("Expected a timezone-aware clock")
    return clock.timestamp()


@contextmanager
def _transaction(folder):
    path = Path(folder)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path / _STORE, timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS companion (owner TEXT PRIMARY KEY, meal REAL, last_seen REAL, "
                   "turns INTEGER, hurt_until REAL, food_used INTEGER, hurt_used INTEGER, last_nudge REAL, muted INTEGER, "
                   "missed_meal INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS turns (owner TEXT, event TEXT, note TEXT, PRIMARY KEY(owner,event))")
        db.execute("CREATE TABLE IF NOT EXISTS nudges (owner TEXT, token TEXT, outcome TEXT, PRIMARY KEY(owner,token))")
        db.execute("CREATE TABLE IF NOT EXISTS nudge_details (owner TEXT, token TEXT, kind TEXT, mood_until REAL, "
                   "confirmed_at REAL, resolved INTEGER DEFAULT 0, PRIMARY KEY(owner,token))")
        yield db


def _load(db, key):
    row = db.execute("SELECT meal,last_seen,turns,hurt_until,food_used,hurt_used,last_nudge,muted,missed_meal "
                     "FROM companion WHERE owner=?", (key,)).fetchone()
    return _State(**dict(row)) if row else None


def _save(db, key, state):
    db.execute("INSERT OR REPLACE INTO companion(owner,meal,last_seen,turns,hurt_until,food_used,hurt_used,last_nudge,muted,missed_meal) "
               "VALUES(:owner,:meal,:last_seen,:turns,:hurt_until,:food_used,:hurt_used,:last_nudge,:muted,:missed_meal)",
               {"owner": key, **asdict(state)})


def _recall(db, key, stamp):
    last = db.execute("SELECT kind,mood_until,confirmed_at,resolved FROM nudge_details "
                      "WHERE owner=? AND confirmed_at IS NOT NULL AND confirmed_at<=? "
                      "ORDER BY confirmed_at DESC LIMIT 1", (key, stamp)).fetchone()
    if not last:
        return "called_unknown"
    if stamp - last["confirmed_at"] > _RECALL_TTL:
        return "called_old"
    if last["kind"] == "hungry":
        return "called_fed" if last["resolved"] else "called_hungry"
    if last["kind"] == "activity":
        return "called_activity"
    return "called_recovered" if last["resolved"] or stamp >= last["mood_until"] else "called_seek"


def _observe(state, intent, stamp):
    state.last_seen = stamp
    state.turns = min(state.turns + 1, 10)
    if intent == "fed":
        state.meal, state.turns, state.food_used, state.missed_meal = stamp, 0, 0, 0
        state.hurt_until = 0
        return "fed"
    if intent == "missed":
        state.missed_meal = 1
        return intent
    if intent == "hurt":
        if state.hurt_until <= stamp:
            state.hurt_used = 0
        state.hurt_until = stamp + _HURT_TTL
        return "hurt"
    if intent == "recovered" and state.hurt_until > stamp:
        state.hurt_until = 0
        return "recovered"
    if intent in {"muted", "unmuted"}:
        state.muted = int(intent == "muted")
        return intent
    if intent == "food?":
        if state.hungry(stamp):
            state.use("hungry", stamp)
            return "hungry"
        return "full"
    if intent == "mood?":
        if state.hurt_until > stamp:
            state.use("seek", stamp)
            return "seek"
        return "fine"
    if intent == "chat" and (kind := state.due(stamp)):
        state.use(kind, stamp)
        return kind
    return "lingering" if intent == "chat" and state.hurt_until > stamp else ""


def observe_turn(state_dir, owner, message_id, text, *, now=None, game_snack=False):
    """Record one verified owner text turn. Return fixed pre-LLM context or ''.

    The host must already have checked the official QQ C2C event identity.
    game_snack=True is for a committed inventory feed, never an attempted one.
    Replaying an inbound ID reuses its fixed note without advancing any state.
    """
    if not _bound(owner) or not isinstance(message_id, str) or not message_id.strip() or not isinstance(text, str):
        return ""
    if not game_snack and (not text.strip() or text.lstrip().startswith("/") or
                           text.strip().rstrip("。.!！?？") == "喂派蒙薄荷果冻"):
        return ""
    key, receipt = _hash(owner), _hash(message_id)
    stamp = _timestamp(now)
    with _transaction(state_dir) as db:
        row = db.execute("SELECT note FROM turns WHERE owner=? AND event=?", (key, receipt)).fetchone()
        if row:
            return _CONTEXT.get(row["note"], "")
        state = _load(db, key) or _State(stamp, stamp)
        intent = "fed" if game_snack else _intent(text)
        stamp = max(stamp, state.last_seen)
        note = _observe(state, intent, stamp)
        if note in {"fed", "recovered"}:
            db.execute("UPDATE nudge_details SET resolved=1 WHERE owner=? AND (kind='seek' OR ?='fed')",
                       (key, note))
        if intent == "last_contact?":
            note = _recall(db, key, stamp)
        _save(db, key, state)
        db.execute("INSERT INTO turns VALUES(?,?,?)", (key, receipt, note))
        return _CONTEXT.get(note, "")


def mood_line(folder, owner, *, now=None):
    if not _bound(owner) or not (Path(folder) / _STORE).is_file():
        return ""
    stamp = _timestamp(now)
    with _transaction(folder) as db:
        state = _load(db, _hash(owner))
    if state is None:
        return ""
    if state.hurt_until > stamp:
        return "刚才那句还有点扎心。不过旅行者，我在听呢。"
    return "我正惦记着下一顿点心呢。" if state.hungry(stamp) else "今天这段路，我还有精神陪你走。"


def allows_activity(folder, owner, *, now=None):
    if not _bound(owner) or not (Path(folder) / _STORE).is_file():
        return False
    stamp = _timestamp(now)
    with _transaction(folder) as db:
        state = _load(db, _hash(owner))
    return bool(state and not state.muted and 8 <= datetime.fromtimestamp(stamp, _LOCAL).hour < 22
                and 0 <= stamp - state.last_seen <= 20 * _HOUR)


def claim_nudge(state_dir, owner, *, allow_proactive=False, now=None, activity=""):
    """Reserve a single attempt after the host verifies official QQ push eligibility.

    Missing history, quiet hours, recent chat, old contact, a consumed episode
    or absent permission all yield None. The atomic reservation survives a
    crash before or after transport, so an uncertain delivery is never retried.
    """
    if allow_proactive is not True or not _bound(owner) or not (Path(state_dir) / _STORE).is_file():
        return None
    key, stamp = _hash(owner), _timestamp(now)
    with _transaction(state_dir) as db:
        state = _load(db, key)
        if not state or stamp - state.last_seen > 20 * _HOUR:
            return None
        kind = state.due(stamp, activity=bool(activity))
        if not kind or stamp - state.last_seen < _MIN_GAP[kind]:
            return None
        token = secrets.token_hex(16)
        state.use(kind, stamp)
        _save(db, key, state)
        db.execute("INSERT INTO nudges VALUES(?,?,'claimed')", (key, token))
        db.execute("INSERT INTO nudge_details(owner,token,kind,mood_until) VALUES(?,?,?,?)",
                   (key, token, kind, state.hurt_until))
        confirmed = db.execute("SELECT COUNT(*) FROM nudge_details WHERE owner=? AND kind=? "
                               "AND confirmed_at IS NOT NULL", (key, kind)).fetchone()[0]
        lines = (activity,) if kind == "activity" else _NUDGE[kind]
        return {"token": token, "kind": kind, "text": lines[confirmed % len(lines)]}


def confirm_nudge(state_dir, owner, token, *, delivered, now=None):
    """Confirm a claim once. True requires a positive official delivery result.

    Use False for definite rejection and None for unknown delivery (e.g. timeout).
    The return value reports whether this call finalized a pending receipt.
    """
    if (not _bound(owner) or (delivered is not None and type(delivered) is not bool)
            or not isinstance(token, str) or not re.fullmatch("[a-f0-9]{32}", token)):
        return False
    outcome = {True: "sent", False: "failed", None: "uncertain"}[delivered]
    key = _hash(owner)
    with _transaction(state_dir) as db:
        changed = db.execute("UPDATE nudges SET outcome=? WHERE owner=? AND token=? AND outcome='claimed'",
                             (outcome, key, token)).rowcount
        if not changed:
            return False
        if delivered is True:
            db.execute("UPDATE nudge_details SET confirmed_at=? WHERE owner=? AND token=?",
                       (_timestamp(now), key, token))
        else:
            db.execute("DELETE FROM nudge_details WHERE owner=? AND token=?", (key, token))
        return True
