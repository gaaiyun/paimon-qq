"""Short-lived public sources from the bound QQ conversation, for follow-up questions."""
import os
import re
from threading import Lock
from time import monotonic


_followup = re.compile(r"刚才|剛才|方才|第一[条條个個篇]|第[二三兩两][条條个個篇]|上[面次一条條]|"
                       r"那[个個条條篇]|这[个個条條篇几幾些]|這[個條篇幾些]|原文|正文|那些来源|再查|再搜")
_lock = Lock()
_recent = None


def record(owner, query, urls):
    global _recent
    if not urls or not owner or owner != os.getenv("QQ_ALLOWED_USERS"):
        return
    with _lock:
        _recent = (owner, monotonic(), query, tuple(urls[:6]))


def previous(owner, text):
    if not owner or owner != os.getenv("QQ_ALLOWED_USERS") or not _followup.search(text):
        return "", ()
    with _lock:
        if _recent and _recent[0] == owner and monotonic() - _recent[1] < 900:
            return _recent[2], _recent[3]
    return "", ()
