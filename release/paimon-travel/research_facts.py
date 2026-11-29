"""Extract explicitly labelled hours, closure rules and release data from page text."""

import re


_MONTH_DAY = r"(?:\d{1,2}月\s*\d{1,2}[日号號]?|\d{1,2}\.\d{1,2})"
_SPAN = re.compile(rf"{_MONTH_DAY}\s*(?:至|到|[-~～—–])\s*(?:次年|来年|來年|翌年)?\s*{_MONTH_DAY}")
_SEASON = re.compile(r"观众需求高峰期|高峰期|[旺淡冬夏春秋]季|工作日|周末|週末")
_CLOCK = r"(?<!\d)(?:[01]?\d|2[0-3])\s*(?:[:：][0-5]\d|[时時点點](?:[0-5]?\d分?)?)(?!\d)"
_HOURS = rf"{_CLOCK}(?:\s*(?:至|到|[-~～—–])\s*{_CLOCK})?"
_LOCATION = r"[\u3400-\u9fff]{1,7}[馆館厅廳区區楼樓场場]"
_LABEL = (rf"(?:(?:{_LOCATION})(?:、{_LOCATION})*)?"
          r"(?:[开開]放入[馆館]|[开開]始(?:入[馆館园園场場]|[检檢]票|售票)|"
          r"停止(?:入[馆館园園场場]|[检檢]票|售票|入[场場][检檢]票)|"
          r"最[后後](?:入[场場馆館]|[检檢]票)|[闭閉休][馆館园園]|[开開][馆館园園放]|"
          r"入[馆館园園场場]|[检檢]票|售票)(?:[时時][间間])?")
_SEP = r"[\s:：]*"
_PAIR = re.compile(rf"(?P<label>{_LABEL}){_SEP}(?P<value>{_HOURS})|(?P<before>{_HOURS}){_SEP}(?P<after>{_LABEL})")
_DAY = r"(?:[周週]|星期|[礼禮]拜)[一二三四五六日天]"
_CLOSURE = re.compile(rf"(?:{_DAY}.{{0,16}}(?:[闭閉休][馆館园園]|不[开開]放)|"
                      rf"(?:[闭閉休][馆館园園]|不[开開]放).{{0,16}}{_DAY})")
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
_DATE = (rf"(?:\d{{4}}[-/.年]\d{{1,2}}[-/.月]\d{{1,2}}日?|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}|"
         rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}\s+\d{{4}})")
_RELEASED = re.compile(rf"(?:Release\s+Date|Released(?:\s+on)?|[发發][布佈行]日期|[发發][布佈][于於])"
                       rf"\s*[:：]?\s*(?P<value>{_DATE})(?!\d)", re.I | re.ASCII)
_VERSION = r"v?\d{1,4}\.\d{1,4}\.\d{1,4}(?:(?:a|b|rc)[0-9]+|[-+][A-Za-z0-9.]+)?"
_HEADING = re.compile(rf"(?:(?:\#|\*)+\s*)?(?:Release\s+)?(?:[\w+.-]+\s+){{0,4}}(?P<version>{_VERSION})(?:\s*\**)?", re.I)
_NAMED_VERSION = re.compile(rf"(?:stable release of|稳定版本?|穩定版本?|(?:release\s+)?version)\s*[:：]?\s*"
                            rf"(?:[A-Za-z][\w+.-]*\s+)?(?P<version>{_VERSION})(?![\w.])", re.I)
_RELEASE_SUBJECT = re.compile(rf"^(?:[\w+.-]+\s+){{1,4}}(?P<version>{_VERSION})\s+is\s+(?:an?|the)\s+"
                              r"(?:(?:expedited|security|maintenance|stable|major|minor|bugfix|feature|patch|"
                              r"new|newest|latest|final|first|second|third|regular)\s+){0,5}release\b", re.I)
_HISTORY = re.compile(r"\b(?:previous(?:ly)?|older|prior|historical|superseded|earlier|before|since|formerly)\b", re.I)


def _version(body, title):
    date = _RELEASED.search(body)
    if date:
        # Prefer the actual page heading preceding its date. Some article readers instead retain
        # only the release introduction, which also names its subject before any comparisons.
        for line in reversed(body[:date.start()].strip().splitlines()[-3:]):
            match = _HEADING.fullmatch(line.strip())
            if match and not _HISTORY.search(line):
                return match["version"], line.strip()
        for line in body[date.end():].strip().splitlines()[:6]:
            match = _RELEASE_SUBJECT.match(line.strip())
            if match:
                return match["version"], match[0]
    versions = {}
    for line in body.splitlines():
        if not _HISTORY.search(line):
            match = _HEADING.fullmatch(line.strip()) or _NAMED_VERSION.search(line) or _RELEASE_SUBJECT.match(line.strip())
            if match:
                versions.setdefault(match["version"], match[0].strip())
    if len(versions) == 1:
        return next(iter(versions.items()))
    if isinstance(title, str) and (heading := _HEADING.fullmatch(title.strip())) and heading["version"] in versions:
        return heading["version"], versions[heading["version"]]
    return "", ""


def _scope(body, offset):
    # Use the nearest schedule heading, retaining the fuller month/day range when the page prints both forms.
    start = max(0, offset - 420)
    before = body[start:offset]
    sections = list(_SEASON.finditer(before))
    if not sections:
        return ""
    heading = sections[-1]
    spans = list(_SPAN.finditer(before, max(0, heading.start() - 45), min(len(before), heading.end() + 45)))
    span = min(spans, key=lambda m: min(abs(m.end()-heading.start()), abs(m.start()-heading.end()))) if spans else None
    return heading[0] + (" " + span[0] if span else "")


def facts(body, title=""):
    """Return literal values with source excerpts; each fact has context, field, value, excerpt."""
    if not isinstance(body, str) or not body.strip():
        return []
    body = body[:5000]
    result = {}

    def add(context, field, value, excerpt):
        result.setdefault((context, field, value), {"context": context, "field": field, "value": value,
                                                   "excerpt": excerpt.strip()})

    for match in _PAIR.finditer(body):
        label = match["label"] or match["after"]
        value = match["value"] or match["before"]
        add(_scope(body, match.start()), label, value, match[0])
    # Keep the full rule with its qualifying days and exceptions, even across a wrapped line.
    for match in re.finditer(r"[^。！？!?；;]{1,800}", body):
        sentence = match[0].strip()
        if not _CLOSURE.search(" ".join(sentence.split())):
            continue
        lines = [line.strip() for line in sentence.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            if _CLOSURE.search(line):
                kept = [line]
                if i and re.search(r"假[期日]|[节節]假日", lines[i-1]):
                    kept.insert(0, lines[i-1])
                if i + 1 < len(lines) and re.search(r"假[期日]|[节節]假日", lines[i+1]):
                    kept.append(lines[i+1])
                rule = " ".join(kept)
                add("", "开放规则", rule, rule)
                break
        else:
            rule = " ".join(lines)
            if len(rule) <= 220:
                add("", "开放规则", rule, rule)

    version, evidence = _version(body, title)
    if version:
        add("", "版本", version, evidence)
    for match in _RELEASED.finditer(body):
        add(version, "发布日期", match["value"], match[0])
    return list(result.values())


def excerpt(body):
    """Preserve source paragraphs while dropping isolated menu items in an unstructured article."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    prose = [line for line in lines if len(line) >= 16 and not re.fullmatch(r"(?:[\w -]{1,18}\s*\|\s*){3,}.+", line)]
    return "\n".join(prose or lines)[:2500]
