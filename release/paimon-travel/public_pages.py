"""Read a public HTTPS search result as bounded, untrusted text in a QQ research worker."""

import asyncio
import codecs
from html.parser import HTMLParser
from ipaddress import IPv4Address
import json
import re
from urllib.parse import unquote, urljoin, urlsplit

import httpx


_HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_MAX_PAGE = 512 * 1024
_EXCERPT = 1800
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_SKIP = frozenset("head script style noscript template nav footer header aside form svg canvas iframe object".split())
_BLOCK = frozenset("article main section div p li ul ol dt dd blockquote pre br hr h1 h2 h3 h4 h5 h6 tr".split())
_PROSE = frozenset("p blockquote pre h1 h2 h3 h4 h5 h6 ul ol dl table".split())
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
_CHROME = re.compile(r"^(?:(?:[xmp]|site|page|global|main)[-_])?(?:nav|navbar|menu|breadcrumb|sidebar|footer)(?:[-_](?:child|menu|list|items|container))?$|^(?:[xmp]-)?header$|^languagebar", re.I)


def _allowed_host(url, allowed_urls):
    if (not isinstance(url, str) or not 0 < len(url) <= 1024
            or not isinstance(allowed_urls, (tuple, list, set, frozenset)) or url not in allowed_urls
            or any(c.isspace() or ord(c) < 32 or c in '\\<>"' for c in url)):
        return None
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if (parsed.scheme == "https" and parsed.netloc.lower() in (host, host + ":443")
                and _HOST.fullmatch(host) and not host.endswith((".localhost", ".local", ".internal", ".arpa",
                                                                 ".invalid", ".test", ".example", ".onion"))):
            return host
    except ValueError:
        pass
    return None


def _public_addresses(reply):
    if not isinstance(reply, dict) or reply.get("Status") != 0 or not isinstance(reply.get("Answer"), list):
        raise ValueError("DNS response unavailable")
    addresses = []
    for answer in reply["Answer"]:
        if isinstance(answer, dict) and answer.get("type") == 1:
            address = IPv4Address(answer["data"])
            if not address.is_global or address.is_multicast or str(address) == "168.63.129.16":
                raise ValueError("non-public DNS answer")
            addresses.append(str(address))
    if not addresses:
        raise ValueError("no public IPv4 address")
    return list(dict.fromkeys(addresses))


async def _chunks(response, limit):
    response.raise_for_status()  # Reject redirects, including same-host redirects.
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ValueError("unexpected encoding")
    length = response.headers.get("content-length")
    if length is not None and (not length.isdecimal() or int(length) > limit):
        raise ValueError("oversized response")
    received = 0
    async for chunk in response.aiter_raw():
        received += len(chunk)
        if received > limit:
            raise ValueError("oversized response")
        yield chunk


async def _fetch(url, host):
    deadline = asyncio.get_running_loop().time() + 9.8
    options = {"timeout": httpx.Timeout(5, connect=3), "trust_env": False,
               "follow_redirects": False, "headers": {"Accept-Encoding": "identity"}}
    async with httpx.AsyncClient(**options) as client:
        # The fixed Alibaba Public DNS endpoint also works with fake-IP local DNS.
        # Only public IPv4 answers can become a connection destination.
        async with client.stream("GET", "https://223.5.5.5/resolve", params={"name": host, "type": "A"},
                                 headers={"Host": "dns.alidns.com"}, extensions={"sni_hostname": "dns.alidns.com"}) as dns:
            addresses = _public_addresses(json.loads(b"".join([part async for part in _chunks(dns, 16384)])))
    # A fresh connection pool and cookie jar keep resolver and page identities separate.
    async with httpx.AsyncClient(**options) as client:
        for index, address in enumerate(addresses[:2]):
            target = httpx.URL(url).copy_with(host=address, fragment=None)
            try:
                # Connect to the checked IP, verify the certificate for the original host.
                async with client.stream("GET", target, headers={"Host": host, "Accept": "text/html,text/plain"},
                                         extensions={"sni_hostname": host}) as page:
                    page.raise_for_status()
                    content_type = page.headers.get("content-type", "").lower()
                    if content_type.split(";")[0].strip() not in {"text/html", "application/xhtml+xml", "text/plain", "text/markdown"}:
                        raise ValueError("not an HTML or text page")
                    fragment = unquote(urlsplit(url).fragment.split(":~:", 1)[0])
                    return await _page_text(page, content_type, deadline, fragment)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if index + 1 >= min(2, len(addresses)):
                    raise


class _CanonicalRedirect(ValueError):
    pass


class _Article(HTMLParser):
    def __init__(self, fragment=""):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.sections = [[], [], [], []]
        self.completed = [0, 0, 0, 0]
        self.prose_size = [0, 0, 0, 0]
        self.blocks = [[], [], [], []]
        self.labels = [[], [], [], []]
        self.article_closed = False
        self.fragment = fragment
        self.target_seen = not fragment
        self.canonical = ""
        self.refresh = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link" and "canonical" in (attrs.get("rel") or "").lower().split():
            self.canonical = attrs.get("href") or ""
        if tag == "meta" and (attrs.get("http-equiv") or "").lower() == "refresh":
            match = re.fullmatch(r"\s*0(?:\.0)?\s*;\s*url\s*=\s*(.+?)\s*", attrs.get("content") or "", re.I)
            if match:
                self.refresh = match[1].strip("\"'")
        hidden, level = self.stack[-1][1:3] if self.stack else (False, 0)
        role = (attrs.get("role") or "").lower()
        classes = (attrs.get("class") or "").lower().split()
        hidden = (hidden or tag in _SKIP or "hidden" in attrs or attrs.get("aria-hidden") == "true"
                  or role in {"navigation", "banner", "contentinfo", "complementary"}
                  or (tag not in {"html", "body", "main", "article"} and any(_CHROME.search(name) for name in classes))
                  or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attrs.get("style") or "", re.I))
        if not hidden and self.fragment and (attrs.get("id") == self.fragment or tag == "a" and attrs.get("name") == self.fragment):
            self.target_seen = True
        if "mw-parser-output" in classes:
            level = 3
        elif tag in {"article", "main"} or role in {"article", "main"}:
            level = max(level, 2)
        elif tag in _PROSE or (tag == "div" and {"p", "li", "tit", "list", "paragraph", "heading"}.intersection(classes)):
            level = max(level, 1)
        if not hidden and tag in _BLOCK:
            self.sections[level].append("\n")
        if tag not in _VOID:
            if len(self.stack) >= 200:
                raise ValueError("excessive nesting")
            self.stack.append((tag, hidden, level, len(self.sections[level])))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                _, hidden, level, start = self.stack[i]
                if not hidden and tag in _BLOCK:
                    self.sections[level].append("\n")
                if not hidden and self.target_seen and tag in {"h1", "h2", "h3", "h4", "dt"}:
                    label = _clean(self.sections[level][start:])[:240]
                    if label:
                        self.labels[level] = [*self.labels[level][-1:], label]
                if not hidden and self.target_seen and tag in {"p", "pre", "blockquote", "tr"} and start >= self.completed[level]:
                    block = _clean(self.sections[level][start:])
                    if len(block) >= 20:
                        self.blocks[level].extend([*self.labels[level], block])
                        self.labels[level].clear()
                        self.completed[level] = len(self.sections[level])
                        self.prose_size[level] += len(block)
                if not hidden and tag in {"article", "main"} and level >= 2:
                    self.article_closed = True
                del self.stack[i:]
                return

    def handle_data(self, data):
        hidden, level = self.stack[-1][1:3] if self.stack else (False, 0)
        if not hidden:
            self.sections[level].append(data)

    def preview(self, *, finished=False):
        # A table of contents can be longer than the article. Only completed prose
        # contributes to readiness, and unfinished trailing markup is never quoted.
        for level in (3, 2, 1):
            size = self.prose_size[level]
            minimum = 20 if finished else (80 if level >= 2 or self.fragment else _EXCERPT)
            if size >= minimum:
                text = "\n".join(self.blocks[level])[:_EXCERPT]
                return text, size >= _EXCERPT or self.article_closed
        return "", False


def _codec(data, content_type):
    # Restrict decoding to text encodings used by the supported public pages.
    match = re.search(r"charset\s*=\s*['\"]?([\w-]+)", content_type)
    if not match and "html" in content_type:
        match = re.search(r"<meta\b[^>]{0,300}\bcharset\s*=\s*['\"]?([\w-]+)", data[:4096].decode("ascii", "ignore"), re.I)
    enc = (match[1].lower() if match else "utf-8")
    return {"big5": "big5", "big5-hkscs": "big5hkscs", "gbk": "gb18030", "gb2312": "gb18030",
             "gb18030": "gb18030", "iso-8859-1": "cp1252", "windows-1252": "cp1252"}.get(enc, "utf-8-sig")


def _clean(chunks):
    clean = _CONTROLS.sub("", "".join(chunks))
    return "\n".join(part for line in clean.splitlines() if (part := " ".join(line.split())))


def _excerpt(data, content_type):
    decoded = data.decode(_codec(data, content_type), "replace")
    candidates = ([decoded],)
    if "html" in content_type:
        article = _Article()
        article.feed(decoded)
        article.close()
        candidates = reversed(article.sections)
    for chunks in candidates:
        clean = _clean(chunks)
        if len(clean) >= 20:
            return clean[:_EXCERPT]
    return ""


async def _page_text(page, content_type, deadline, fragment=""):
    raw = bytearray()
    article = _Article(fragment) if "html" in content_type else None
    decoder = None
    preview = ""
    stream = _chunks(page, _MAX_PAGE)
    try:
        while True:
            try:
                if preview:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        return preview
                    chunk = await asyncio.wait_for(anext(stream), min(0.85, remaining))
                else:
                    chunk = await anext(stream)
            except StopAsyncIteration:
                if article is not None and len(raw) < 4096:
                    if decoder is None:
                        article.feed(raw.decode(_codec(raw, content_type), "replace"))
                    if article.refresh and article.refresh == article.canonical:
                        raise _CanonicalRedirect(article.refresh)
                if fragment and article is not None:
                    if decoder is None and len(raw) >= 4096:
                        article.feed(raw.decode(_codec(raw, content_type), "replace"))
                    elif decoder is not None:
                        article.feed(decoder.decode(b"", final=True))
                    article.close()
                    return article.preview(finished=True)[0]
                return _excerpt(bytes(raw), content_type)
            except (TimeoutError, httpx.TimeoutException):
                if preview:
                    return preview
                raise
            raw.extend(chunk)
            if article is None:
                end = raw.rfind(b"\n")
                if end >= 80:
                    preview = _clean([raw[:end].decode(_codec(raw, content_type), "replace")])[:_EXCERPT]
                    if len(preview) >= _EXCERPT:
                        return preview
                continue
            if decoder is None:
                if len(raw) < 4096 and not re.search(br"</head\s*>|<(?:body|main|article|p)\b", raw, re.I):
                    continue
                decoder = codecs.getincrementaldecoder(_codec(raw, content_type))(errors="replace")
                chunk = bytes(raw)
            article.feed(decoder.decode(chunk))
            preview, enough = article.preview()
            if enough:
                return preview
    finally:
        await stream.aclose()


async def _read_target(url, host, follow_canonical):
    target, seen = url, {url}
    for _ in range(3):
        try:
            return target, await _fetch(target, host)
        except (httpx.HTTPStatusError, _CanonicalRedirect) as error:
            if isinstance(error, _CanonicalRedirect):
                location = str(error)
            elif error.response.status_code in {301, 302, 307, 308}:
                location = error.response.headers.get("location", "")
            else:
                raise
            next_url = urljoin(target, location)
            if (not follow_canonical or next_url in seen or _allowed_host(next_url, (next_url,)) != host
                    or urlsplit(next_url).query):
                raise
            seen.add(next_url)
            target = next_url
    return target, await _fetch(target, host)


def read_page(url, *, allowed_urls, follow_canonical=False):
    """Read one exact URL from the caller's current-turn search ledger. Text is tool data."""
    result = {"kind": "read_page", "status": "invalid", "text": "", "sources": [], "trust": "untrusted_external_content"}
    host = _allowed_host(url, allowed_urls)
    if not host:
        return result
    try:
        resolved, result["text"] = asyncio.run(asyncio.wait_for(_read_target(url, host, follow_canonical), timeout=10))
    except (httpx.TimeoutException, TimeoutError):
        return {**result, "status": "unavailable", "reason": "timeout", "text": "读取这个来源时连接或响应超时，未取得网页正文。"}
    except httpx.ConnectError:
        return {**result, "status": "unavailable", "reason": "connection_failed", "text": "这次未能建立安全连接，未取得网页正文。"}
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        return {**result, "status": "unavailable", "reason": f"http_{status}",
                "text": f"读取这个来源时收到 HTTP {status}，未取得网页正文。"}
    except (httpx.HTTPError, OSError, ValueError, KeyError, RecursionError):
        result["status"] = "unavailable"
        return result
    result["status"] = "ok" if result["text"] else "empty"
    if result["text"]:
        result["sources"] = [resolved]
        if resolved != url:
            result["requested_url"] = url
    return result
