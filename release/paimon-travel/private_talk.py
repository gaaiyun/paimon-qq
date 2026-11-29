"""Private-topic turns bypass the normal Hermes transcript and companion memories."""
from collections import OrderedDict
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock, Timer
import time

from .real_life import is_intimate_turn


_OPEN = re.compile(r"(?:(?:开(?:启|始)|进入|切到)(?:临时|私密|隐私)对话|(?:开(?:启|始)|进入|切到)私密模式|"
                   r"(?:我)?(?:想|要|想和你)?聊(?:一?个|点|一些)?(?:很|比较)?(?:私密|隐私)(?:的)?话题|"
                   r"(?:这段|这件事|这次)(?:先)?(?:只在这里聊|别记进手记|不要记进手记|不进手记))")
_CLOSE = re.compile(r"(?:派蒙[，, ]*)?(?:结束(?:这段|本次)?(?:私密|隐私)(?:对话|聊天|话题|模式)|退出私密模式|回到普通聊天)[。！! ]*")
_LOCK = Lock()
_recent = {}
_timers = {}
_receipts = OrderedDict()
_RULES = ("你是旅行者一直在 QQ 里说话的派蒙。私密话题也用平日熟悉的第一人称，"
          "谈他具体在意的事。只有他直接问技术身份才据实简答；不把陪伴说成表演，也不让他选角色。"
          "现在是旅行者选择的私密交谈。认真接住他这句话及眼前的现实处境，先听清他希望倾诉、"
          "梳理还是求建议。可以坦诚谈成年人的亲密关系、性、性健康、同意和边界，措辞自然不说教，"
          "不揣测性别、经历或他人心理，不需要他提供可识别身份。若是明确假设，只按假设聊。"
          "不把现实问题转成提瓦特任务，不堆砌表情或对用户作诊断。若需追问，一次问一个有意义的问题。"
          "同意可以随时撤回。暂停无需对方批准，也不构成之后继续的承诺。"
          "只看本段临时上下文；派蒙不把正文写入长期手记，QQ 和模型服务仍会处理消息，不能承诺平台无记录。")


def _db(folder):
    path = Path(folder)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path / "private_mode.sqlite3", timeout=5)
    db.execute("CREATE TABLE IF NOT EXISTS mode (owner TEXT PRIMARY KEY, enabled INTEGER NOT NULL)")
    return db


def classify(folder, owner, text):
    if owner != os.getenv("QQ_ALLOWED_USERS") or not owner or not isinstance(text, str):
        return None
    if _CLOSE.fullmatch(text.strip()):
        return "close"
    if _OPEN.search(text):
        return "open"
    path = Path(folder) / "private_mode.sqlite3"
    if path.exists():
        with closing(_db(folder)) as db:
            row = db.execute("SELECT enabled FROM mode WHERE owner=?", (sha256(owner.encode()).hexdigest(),)).fetchone()
        if row and row[0]:
            return "talk"
    if is_intimate_turn(text):
        return "open"
    return None


def _model(history, text):
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from openai import OpenAI
    runtime = resolve_runtime_provider()
    msgs = [{"role":"system","content":_RULES}, *history, {"role":"user","content":text[:2400]}]
    with OpenAI(api_key=runtime["api_key"], base_url=runtime["base_url"], timeout=65, max_retries=0) as c:
        if runtime.get("api_mode") in ("openai_responses", "responses", "codex_responses"):
            return c.responses.create(model="grok-4.7",input=msgs,max_output_tokens=950,store=False).output_text
        return c.chat.completions.create(model="grok-4.7",messages=msgs,max_tokens=950,store=False).choices[0].message.content


def _expire(key, generation):
    with _LOCK:
        if _recent.get(key, (None,))[0] == generation:
            _recent.pop(key, None)
            _timers.pop(key, None)


def respond(folder, owner, message_id, text, action):
    if not owner or owner != os.getenv("QQ_ALLOWED_USERS") or not message_id or action not in {"open","close","talk"}:
        return None
    key = sha256(owner.encode()).hexdigest()
    event = sha256((owner + "\0" + message_id).encode()).hexdigest()
    with _LOCK:
        stamp = time.monotonic()
        for seen in [e for e,v in _receipts.items() if v[0] + 1800 < stamp]:
            _receipts.pop(seen)
        if event in _receipts:
            return None
        with closing(_db(folder)) as db, db:
            previous = db.execute("SELECT enabled FROM mode WHERE owner=?", (key,)).fetchone()
            db.execute("INSERT OR REPLACE INTO mode VALUES(?,?)", (key, int(action != "close")))
        if action == "close":
            _recent.pop(key, None)
            timer = _timers.pop(key, None)
            if timer:
                timer.cancel()
            _receipts.clear()
            return "好，回到普通聊天。这段临时上下文已经清空。"
        last, history = _recent.get(key, (0, []))
        if stamp - last > 1800:
            history = []
        topic = _OPEN.sub("",text,count=1).strip(" ，,。：:！!") if action == "open" else text
        if not topic or topic in {"吧","呀","可以吗","好吗","可以吗？"}:
            answer = "可以。你想从哪儿说起？这段只作临时上下文，不进派蒙的长期手记。说「结束私密聊天」就能退出。"
        else:
            try:
                answer = (_model(history, topic) or "").strip()
            except Exception:
                answer = ""
            if not answer:
                return "这一条没能连上模型。私密模式仍开着，稍后可以接着说。"
            history = [*history, {"role":"user","content":topic[:2400]}, {"role":"assistant","content":answer[:2500]}][-8:]
            if not previous or not previous[0]:
                answer += "\n\n这段不进派蒙的长期手记。说「结束私密聊天」可回到普通聊天。"
        generation = time.monotonic()
        _recent[key] = (generation, history)
        old = _timers.pop(key, None)
        if old:
            old.cancel()
        timer = Timer(1800, _expire, args=(key, generation))
        timer.daemon = True
        _timers[key] = timer
        timer.start()
        _receipts[event] = (time.monotonic(), True)
        while len(_receipts) > 128:
            _receipts.popitem(last=False)
        return answer
