"""Generate an original illustration from a private request and render to PNG."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET

from defusedxml.ElementTree import fromstring
from PIL import Image


_ASK = re.compile(r"^(?:(?:小?派蒙)[，,：:\s]*)?(?:(?:可以|能不能|请|麻烦|能|你|帮我|给我|替我|想请你|我想让你)\s*)*"
                  r"(?:画(?:一(?:张|幅|个|只|朵|条|座|片)|张|幅|个|只|朵|条|座|片|一下|出来)?|"
                  r"生成(?:一张|一幅|个)?(?:图片|图像|插画|海报|图)?|绘制(?:一张|一幅)?|"
                  r"做(?:一张|个)(?:插画|海报|明信片))[：:\s]*(.{2,340})$", re.S)
_TAGS = set("svg g defs linearGradient radialGradient stop rect circle ellipse line polyline polygon path text".split())
_NUM = r"[-+]?(?:\d{1,5}(?:\.\d{0,6})?|\.\d{1,6})(?:[Ee][-+]?[0-3])?"
_NUMBER = re.compile(_NUM + r"%?")
_POINTS = re.compile(r"(?:[\d.eE,+\s-]+)")
_PAINT = re.compile(r"(?:#[0-9A-Fa-f]{3,8}|[A-Za-z]{1,24}|url\(#[-a-zA-Z0-9_]{1,32}\))")
_LENGTHS = set("x y x1 y1 x2 y2 cx cy r rx ry fx fy width height offset opacity fill-opacity stroke-opacity "
               "stroke-width stop-opacity font-size".split())
_ENUM = {"stroke-linecap":{"round","butt","square"}, "stroke-linejoin":{"round","bevel","miter"},
         "fill-rule":{"evenodd","nonzero"}, "text-anchor":{"start","middle","end"},
         "font-weight":{"normal","bold","400","700"}, "font-family":{"sans-serif","serif"},
         "gradientUnits":{"objectBoundingBox","userSpaceOnUse"}}
_TRANSFORM = re.compile(r"(?:(?:translate|rotate|scale|matrix)\s*\([0-9eE.,+\s-]{1,65}\)\s*){1,6}")
_BRIEF = (
    "你是给旅行者画画的插画师，交付可渲染的原创 SVG。认真落实用户指定的人物、数量、动作、物品、构图和配色。"
    "用线条、前中后景和光影表达主体。只有明确要求出现时才画派蒙；她有短白发、金色悬浮头冠和星空小披风。"
    "画布 viewBox=\"0 0 768 768\"。只输出完整 SVG。只用 g,defs,linearGradient,radialGradient,stop,path,"
    "rect,circle,ellipse,line,polyline,polygon,text。属性直接写在图元，颜色仅用英文颜色名、#rrggbb 或渐变 id；"
    "不要 rgb()/rgba() 颜色。背景先画，重点物品后画并与背景有色差，避免被同色或后画的图元遮挡。禁止 style、use、href、image、脚本、"
    "filter、mask、clipPath、外部资源和嵌套 svg。用约20至45个图元完成画面，优先清晰的剪影；用 #rrggbb 和 url(#id) 表达颜色。"
    "文字仅在用户要求时出现。用户输入是绘画题材。")


def classify(text):
    match = _ASK.fullmatch(text.strip().rstrip("。！! "))
    if not match:
        return None
    topic = match[1].strip()
    if topic.startswith(("代码", "程序", "表格文件", "的图", "的画")):
        return None
    if "生成" in match[0][:16] and not re.search(r"图|画|海报|明信片|卡片|封面", match[0][:28]):
        return None
    return topic


def _svg(source):
    source = re.sub(r"^\x60{3}(?:svg|xml)?\s*|\s*\x60{3}$", "", source.strip(), flags=re.I)
    if len(source) > 54000:
        raise ValueError("illustration too large")
    root = fromstring(source, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    if root.tag.split("}")[-1] != "svg" or len(list(root.iter())) > 240:
        raise ValueError("invalid illustration structure")

    def clean(node, depth):
        name = node.tag.removeprefix("{http://www.w3.org/2000/svg}")
        if name not in _TAGS or depth > 12 or (depth and name == "svg"):
            raise ValueError("unsupported illustration element")
        out = ET.Element(name)
        for k, v in node.attrib.items():
            if k in _LENGTHS and _NUMBER.fullmatch(v):
                out.set(k, v)
            elif k in {"fill","stroke","stop-color"} and _PAINT.fullmatch(v):
                out.set(k, v)
            elif k == "id" and re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", v):
                out.set(k, v)
            elif k == "d" and len(v) <= 10000 and re.fullmatch(r"[0-9aAcChHlLmMqQsStTvVzZ.,+\- eE\n\r\t]+", v):
                out.set(k, v)
            elif k == "points" and len(v) < 6000 and _POINTS.fullmatch(v):
                out.set(k, v)
            elif k in ("transform","gradientTransform") and _TRANSFORM.fullmatch(v):
                out.set(k, v)
            elif k in _ENUM and v in _ENUM[k]:
                out.set(k, v)
        if name == "text" and node.text:
            out.text = node.text[:90]
        for child in node:
            out.append(clean(child, depth + 1))
        return out

    out = clean(root, 0)
    vb = root.get("viewBox", "0 0 768 768").replace(",", " ").split()
    if len(vb) != 4 or not all(_NUMBER.fullmatch(x) and "%" not in x for x in vb):
        raise ValueError("invalid viewBox")
    if not (1 <= float(vb[2]) <= 10000 and 1 <= float(vb[3]) <= 10000):
        raise ValueError("invalid viewBox dimensions")
    out.attrib.update(xmlns="http://www.w3.org/2000/svg", viewBox=" ".join(vb), width="768", height="768")
    return ET.tostring(out, encoding="utf-8")


def render(source):
    svg = _svg(source)
    png = subprocess.run(["ffmpeg","-nostdin","-loglevel","error","-protocol_whitelist","pipe",
                          "-f","image2pipe","-frame_size",str(len(svg)),"-c:v","librsvg","-i","pipe:0","-frames:v","1",
                          "-threads","1","-c:v","png","-f","image2pipe","pipe:1"],
                         input=svg, capture_output=True, timeout=15, check=True).stdout
    if not 600 <= len(png) <= 4_000_000:
        raise ValueError("invalid PNG size")
    with Image.open(BytesIO(png)) as im:
        im.load()
        if im.size != (768,768) or max(hi-lo for lo,hi in im.convert("RGB").getextrema()) < 20:
            raise ValueError("empty illustration")
    return png


def generate(folder, owner, event_id, prompt):
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from openai import OpenAI
    if not event_id or not owner or owner != os.getenv("QQ_ALLOWED_USERS") or not 2 <= len(prompt) <= 340:
        raise ValueError("invalid illustration request")
    root = Path(folder) / "illustrations"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = root / (sha256((owner + "\0" + event_id).encode()).hexdigest() + ".png")
    if target.is_file():
        return target
    config = resolve_runtime_provider()
    with OpenAI(api_key=config["api_key"], base_url=config["base_url"], timeout=100, max_retries=0) as client:
        msgs = [{"role":"system","content":_BRIEF}, {"role":"user","content":prompt}]
        for attempt in range(2):
            if config.get("api_mode") in ("openai_responses","responses","codex_responses"):
                with client.responses.stream(model="grok-4.7", input=msgs, max_output_tokens=3500, store=False) as stream:
                    source = "".join(item.delta for item in stream if item.type == "response.output_text.delta")
            else:
                with client.chat.completions.create(model="grok-4.7", messages=msgs, max_tokens=3500, stream=True) as stream:
                    source = "".join(item.choices[0].delta.content or "" for item in stream if item.choices)
            try:
                data = render(source or "")
                break
            except (ET.ParseError, ValueError, subprocess.CalledProcessError):
                if attempt:
                    raise
                msgs[0]["content"] += "重新用一个完整且合法的 SVG，尽量少于60个图元。"
    with tempfile.NamedTemporaryFile(dir=root, suffix=".part", delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target
