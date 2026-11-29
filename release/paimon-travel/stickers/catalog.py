"""Search the bundled Paimon and Microsoft Fluent catalogs without a network call."""

from collections import defaultdict
from functools import lru_cache
from hashlib import sha1
from io import BytesIO
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import urlopen
from zipfile import ZipFile


_ROOT = Path(__file__).parent
_FLUENT = _ROOT / "fluent"
_CATALOG = json.loads((_FLUENT / "catalog.json").read_text(encoding="utf-8"))
_CHARACTER = {row["id"]: row for row in json.loads(
    (_ROOT / "stickers.json").read_text(encoding="utf-8"))["stickers"]}
_REACTIONS = _CATALOG["assets"]
_QQ_CATALOG = json.loads((_ROOT / "qq" / "catalog.json").read_text(encoding="utf-8"))
_QQ = _QQ_CATALOG["assets"]
_SOURCE = "https://raw.githubusercontent.com/microsoft/fluentui-emoji/" + _CATALOG["revision"] + "/"
_MIRROR = "https://cdn.jsdelivr.net/gh/microsoft/fluentui-emoji@" + _CATALOG["revision"] + "/"
_LIMIT = 1024 * 1024
_TRADITIONAL = str.maketrans(dict(
    pair for pair in "幫帮 張张 開开 貼贴 圖图 來来 個个 發发 給给 當当 場场 裂裂 尷尴 尬尬 點点 讚赞 頭头 淚泪 翻翻 覺觉 閉闭 氣气 驚惊 聽听 說说 沒没 笑笑 禮礼 慶庆 祝祝 嗎吗 隨随 機机 夢梦 過过 餓饿 餅饼 乾干 飯饭 歡欢 認认 真真 無无 語语 離离 譜谱 捂捂 臉脸 單单 豐丰 禿秃 憊惫 確确 鬆松 總总 終终 於于 膽胆 抱抱 嗚呜 轉转 飛飞 強强 煩烦 親亲 軟软 體体 別别 純纯 勞劳 燈灯 籠笼 賀贺 歸归 響响 熱热 傷伤 樂乐 腦脑 兩两 難难 達达 屍尸".split()))


def normalize_query(text):
    text = unicodedata.normalize("NFKC", text).translate(_TRADITIONAL)
    return text.translate(str.maketrans("續講後這種帶騰訊庫覓見牌爺麼", "续讲后这种带腾讯库觅见牌爷么")).strip().casefold()


def without_address(query):
    return re.sub(r"^小?派蒙(?:[\s,，!！:：、~～]+|(?=来|发|请|给|帮|找|搜|麻烦|你|我|能不能))", "", query)


@lru_cache(maxsize=1)
def _index():
    index = defaultdict(dict)
    for key, asset in _CHARACTER.items():
        for term, weight in [(asset["label"], 14), (key, 14), *((w, 10) for w in asset["keywords"])]:
            term = normalize_query(term)
            index[term][key] = max(weight, index[term].get(key, 0))
    for key, asset in _REACTIONS.items():
        fields = [(asset["glyph"], 40), (asset["label"], 13), (asset["en"], 13)]
        fields.extend((w, 15) for w in asset.get("slang", ()))
        fields.extend((w, 5) for w in asset["terms"])
        for term, weight in fields:
            term = normalize_query(term)
            if term:
                index[term][key] = max(weight, index[term].get(key, 0))
    for key, asset in _QQ.items():
        for term in (asset["label"], *asset.get("terms", ())):
            term = normalize_query(term)
            if term:
                index[term][key] = 30
    return index


def reaction_candidates(text, limit=3):
    """Return ranked (trusted media ID, visible scene) pairs; never transmit the query."""
    query = without_address(normalize_query(text))[:500]
    if not query or limit <= 0:
        return []
    scores = defaultdict(int)
    portrait = bool(re.search(r"派蒙(?:的|本人|角色|抱瓜|抱着瓜|肖像)", query))
    qq_only = not portrait and ("qq" in query or "腾讯" in query)
    if any(term in query for term in ("商城", "我的收藏", "我收藏")):
        return []
    if re.search(r"(?:别|不要|不用|不发).*?(?:表情|贴图|贴纸|图片)|只[要发回用](?:纯)?文字", query):
        return []
    for term, candidates in _index().items():
        if term not in query or term in {"图片", "图案", "表情", "表情包", "符号", "贴图", "qq"}:
            continue
        if term.isascii() and not re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", query):
            continue
        if len(term) == 1 and term != query and ord(term) < 0x2600:
            continue
        if len(term) == 1 and "\u3400" <= term <= "\u9fff" and term != query:
            continue
        for key, weight in candidates.items():
            if portrait and key not in _CHARACTER:
                continue
            if qq_only and key not in _QQ:
                continue
            scores[key] += weight + min(len(term), 8) + (12 if term == query else 0)
    ordered = sorted(scores, key=lambda k: (-scores[k], k not in _QQ, k not in _CHARACTER, k))
    result = []
    for key in ordered[:min(limit, 12)]:
        if key in _QQ:
            action = f"QQ 系统表情「{_QQ[key]['label']}」（{key[2:]} 号原图）"
        elif key in _CHARACTER:
            action = _CHARACTER[key]["action"]
        else:
            action = "通用反应图：" + _REACTIONS[key]["label"]
        result.append((key, action))
    return result


def _verified(data, entry):
    header = b"blob " + str(len(data)).encode("ascii") + b"\0"
    return (len(data) == entry["size"] <= _LIMIT and data.startswith(b"\x89PNG\r\n\x1a\n")
            and sha1(header + data).hexdigest() == entry["sha"])


def resolve_sticker(key, cache_folder):
    """Resolve one catalog ID. Only a pinned official asset path ever leaves the host."""
    if key in _CHARACTER:
        path = (_ROOT / _CHARACTER[key]["path"]).resolve()
        if path.parent != _ROOT.resolve() or path.suffix != ".png":
            raise ValueError("Invalid Paimon sticker path")
        if path.is_file():
            return path
        key = {"greeting": "f_1f44b", "cheer": "f_1f389", "snack": "f_1f60b",
               "pout": "f_1f644", "sleep": "f_1f634", "think": "f_1f914",
               "surprise": "f_1f631", "comfort": "f_1f91d", "dizzy": "f_1f92f",
               "gossip": "f_1f37f"}[key]
    qq = key in _QQ
    asset = _QQ[key] if qq else _REACTIONS[key]
    filename = key + ".png"
    local = _FLUENT / "assets" / filename
    cache = (Path(cache_folder) / "qq-stickers" / _QQ_CATALOG["snapshot"] if qq
             else Path(cache_folder) / "fluent-stickers" / _CATALOG["revision"])
    target = cache / filename
    for candidate in ((target,) if qq else (local, target)):
        if candidate.is_file() and candidate.stat().st_size == asset["size"] <= _LIMIT:
            if _verified(candidate.read_bytes(), asset):
                return candidate
    if qq:
        number = key[2:]
        url = f"https://wa.qq.com/qgif-web-permanent/sysemoji/v1/singleres/{number}_base_{asset['version']}.zip"
        with urlopen(url, timeout=8) as response:
            archive = response.read(4 * _LIMIT + 1)
        if len(archive) > 4 * _LIMIT:
            raise ValueError("QQ sticker archive exceeded size limit")
        with ZipFile(BytesIO(archive)) as bundle:
            member = bundle.getinfo(f"{number}/png/{number}.png")
            if member.file_size != asset["size"] or member.file_size > _LIMIT:
                raise ValueError("Unexpected QQ sticker image size")
            data = bundle.read(member)
    else:
        encoded_path = quote(asset["path"])
        try:
            with urlopen(_SOURCE + encoded_path, timeout=6) as response:
                data = response.read(_LIMIT + 1)
        except (URLError, TimeoutError, ConnectionError) as error:
            if isinstance(error, HTTPError) and error.code not in (408, 429, 500, 502, 503, 504):
                raise
            with urlopen(_MIRROR + encoded_path, timeout=6) as response:
                data = response.read(_LIMIT + 1)
    if not _verified(data, asset):
        raise ValueError("Downloaded PNG does not match its pinned catalog entry")
    cache.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=cache, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            try:
                os.replace(temporary, target)
            except PermissionError:
                # Windows can hold the winning cache entry open in a concurrent reader.
                if not target.is_file() or not _verified(target.read_bytes(), asset):
                    raise
        finally:
            temporary.unlink(missing_ok=True)
    return target
