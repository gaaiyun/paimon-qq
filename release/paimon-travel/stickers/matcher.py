"""Choose one local Paimon sticker for a QQ reply using the adjacent manifest."""

import json
import re
from pathlib import Path
from random import choice
from .catalog import normalize_query, reaction_candidates, without_address


_STICKERS = json.loads(Path(__file__).with_name("stickers.json").read_text(encoding="utf-8"))["stickers"]
_ALIASES = {
    word.casefold(): entry["id"]
    for entry in _STICKERS
    for word in (entry["id"], entry["label"], *entry["keywords"])
}
_MEDIA = r"(?:表情包?|贴纸|贴图|sticker)"
_COMMAND = re.compile(rf"^(?:[/／]\s*)?(?:(?:qq|腾讯)(?:自带的?|系统的?|原版的?|的)?\s*)?{_MEDIA}[\s：:]*(.*)$", re.I)
_ASK = re.compile(
    rf"^(?:(?:我想要|我想看|我要)|(?:请|麻烦)?(?:你)?(?:给我|帮我)?(?:找|搜|发|来|整|丢|甩|想看|看看|求))"
    rf"(?:给我|我)?(?:一)?(?:个|张|下|枚)?(?=.*{_MEDIA})(.*)$", re.I
)
_NO_IMAGE = re.compile(r"(?:别(?!的|人)|不要|不用|不必|不想看|请勿)[^，,。！？!?\n]{0,6}(?:表情|贴纸|贴图|图片)|(?:只要|只发|只回)(?:纯)?文字")
_RETRY_IMAGE = re.compile(
    rf"^(?:没(?:有)?(?:看到|收到)(?:啊|呀|呢)?[，,、\s]*)?"
    rf"(?:换|再(?:发|来|给)|别的|其他的?|继续)[^“”「」\n]{{0,12}}{_MEDIA}"
    r"(?:继续|再试试|试试|吧|呀|呢|啦|啊|可以吗|[\s，,])*$"
)
_REPORT = re.compile(r"(?:他说|她说|朋友说|引用|转述|举例|翻译|怎么设置|怎么关闭)|[“「『\"]")
_MARKER = re.compile(r"&&([A-Za-z\u4e00-\u9fff]{1,16})&&\s*$")
_SEPARATOR = re.compile(r"[！!？?。，,~～…\s]+")
_SHORT = re.compile(r"^(?:(?:给我|帮我)?(?:来|发|找|搜)(?:一?[个张])?\s*((?:qq|腾讯).{1,14})|"
                    r"((?:小?派蒙)(?:的|抱瓜|抱着瓜).{0,12}))$")


def _message_text(text):
    return without_address(normalize_query(text)).rstrip(" \t\r\n。！!？?~～")


def sticker_followup(text):
    message = _message_text(text).translate(str.maketrans("剛換傳儲", "刚换传储"))
    if _NO_IMAGE.search(message) or _REPORT.search(message):
        return None
    missing = r"(?:我?没(?:有)?(?:看到|收到|保存|存下来)(?:啊|呀|呢)?[，,、\s]*)?"
    image = r"(?:那[张个]|这[张个])(?:表情包?|贴图|贴纸)"
    previous = r"(?:刚刚|刚才|上次|上一条|之前)?"
    again = r"再(?:给我)?(?:发|来|传)(?:给我)?(?:一遍|一次|一下)?"
    replay = again + previous + image + "|" + previous + image + r"[，,、\s]*" + missing + again
    if re.fullmatch(missing + "(?:" + replay + ")(?:吧|呀|啦)?", message):
        return "@previous"
    if re.fullmatch(missing + r"(?:换|别的|其他的?|再来|再发|继续)(?:一?[个张]|个别的|张别的)?(?:的)?(?:qq)?\s*" + _MEDIA + r"(?:继续|吧|呀|呢|啦|啊|\s)*", message):
        return "@different"
    return None


def _short_sticker(message):
    abbreviated = _SHORT.fullmatch(message)
    if abbreviated:
        choices = reaction_candidates(abbreviated[1] or abbreviated[2], limit=1)
        if choices:
            return choices[0][0]


def is_sticker_request(text):
    message = _message_text(text)
    return _requested(message) is not None or (not _NO_IMAGE.search(message) and not _REPORT.search(message)
                                               and _short_sticker(message) is not None)


def _requested(message):
    if _NO_IMAGE.search(message) or _REPORT.search(message):
        return None
    if _RETRY_IMAGE.fullmatch(message):
        return message
    for clause in re.split(r"[，,。！？!?；;\n]", message):
        clause = _message_text(clause)
        match = _COMMAND.match(clause) or _ASK.match(clause)
        if match:
            return match[1]
    return None


def pick_sticker(user_text: str, reply_text: str = "") -> tuple[str, str | None]:
    """Return (reply without a recognized trailing tag, sticker id or None).

    Explicit requests override a model tag. As a lightweight fallback, only a
    short opening exclamation or a standalone user reaction activates a sticker.
    """
    clean = reply_text
    tagged = None
    while (marker := _MARKER.search(clean)) and marker[1].casefold() in _ALIASES:
        tagged = tagged or _ALIASES[marker[1].casefold()]
        clean = clean[:marker.start()].rstrip()

    message = _message_text(user_text)
    if _NO_IMAGE.search(message):
        return clean, None

    request = _requested(message)
    if request is not None:
        request = request.strip()
        qq_only = "qq" in message or "腾讯" in message
        if any(term in message for term in ("商城", "收藏")):
            return clean, None
        bare = re.fullmatch(rf"(?:qq|腾讯|系统|自带|派蒙的?|一?[张个枚]|随机|随便|的|吧|呀|啦|嘛|{_MEDIA}|\s)*", request, re.I)
        if not bare:
            topic = re.sub(_MEDIA, " ", request).strip()
            if qq_only:
                topic = "qq " + topic
            candidates = reaction_candidates(topic, limit=1)
            if candidates:
                return clean, candidates[0][0]
            if _RETRY_IMAGE.fullmatch(message):
                return clean, choice(("q_277", "q_264", "q_20", "q_22", "q_4"))
            return clean, None
        if qq_only:
            return clean, "q_28"
        if "随机" in request or "随便" in request:
            return clean, choice(_STICKERS)["id"]
        return clean, "greeting"

    if tagged:
        return clean, tagged
    opening = _SEPARATOR.split(clean.strip(), maxsplit=1)[0].casefold()
    return clean, _short_sticker(message) or _ALIASES.get(opening) or _ALIASES.get(message)
