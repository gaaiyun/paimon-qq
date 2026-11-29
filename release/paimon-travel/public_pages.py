"""Read a public HTTPS search result as bounded, untrusted text in a QQ research worker."""

import asyncio
from html.parser import HTMLParser
from ipaddress import IPv4Address
import json
import re
from urllib.parse import urlsplit

import httpx


_HOST = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_MAX_PAGE = 512 * 1024
_EXCERPT = 1800
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_SKIP = frozenset("head script style noscript template nav footer header aside form svg canvas iframe object".split())
_BLOCK = frozenset("article main section div p li ul ol blockquote pre br hr h1 h2 h3 h4 h5 h6 tr".split())
_PROSE = frozenset("p blockquote pre h1 h2 h3 h4 h5 h6".split())
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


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


async def _body(response, limit):
    response.raise_for_status()  # Reject redirects, including same-host redirects.
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ValueError("unexpected encoding")
    length = response.headers.get("content-length")
    if length is not None and (not length.isdecimal() or int(length) > limit):
        raise ValueError("oversized response")
    data = bytearray()
    async for chunk in response.aiter_raw(chunk_size=16384):
        if len(data) + len(chunk) > limit:
            raise ValueError("oversized response")
        data.extend(chunk)
    return bytes(data)


async def _fetch(url, host):
    options = {"timeout": httpx.Timeout(5, connect=3), "trust_env": False,
               "follow_redirects": False, "headers": {"Accept-Encoding": "identity"}}
    async with httpx.AsyncClient(**options) as client:
        # The fixed Alibaba Public DNS endpoint also works with fake-IP local DNS.
        # Only public IPv4 answers can become a connection destination.
        async with client.stream("GET", "https://223.5.5.5/resolve", params={"name": host, "type": "A"},
                                 headers={"Host": "dns.alidns.com"}, extensions={"sni_hostname": "dns.alidns.com"}) as dns:
            addresses = _public_addresses(json.loads(await _body(dns, 16384)))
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
                    if content_type.split(";")[0].strip() not in {"text/html", "application/xhtml+xml", "text/plain"}:
                        raise ValueError("not an HTML or text page")
                    return await _body(page, _MAX_PAGE), content_type
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if index + 1 >= min(2, len(addresses)):
                    raise


class _Article(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.sections = [[], [], []]

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        hidden, level = self.stack[-1][1:] if self.stack else (False, 0)
        role = (attrs.get("role") or "").lower()
        hidden = (hidden or tag in _SKIP or "hidden" in attrs or attrs.get("aria-hidden") == "true"
                  or role in {"navigation", "banner", "contentinfo", "complementary"}
                  or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", attrs.get("style") or "", re.I))
        if tag in {"article", "main"} or role in {"article", "main"}:
            level = 2
        elif tag in _PROSE:
            level = max(level, 1)
        if not hidden and tag in _BLOCK:
            self.sections[level].append("\n")
        if tag not in _VOID:
            if len(self.stack) >= 200:
                raise ValueError("excessive nesting")
            self.stack.append((tag, hidden, level))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                _, hidden, level = self.stack[i]
                if not hidden and tag in _BLOCK:
                    self.sections[level].append("\n")
                del self.stack[i:]
                return

    def handle_data(self, data):
        hidden, level = self.stack[-1][1:] if self.stack else (False, 0)
        if not hidden:
            self.sections[level].append(data)


def _excerpt(data, content_type):
    # Restrict decoding to text encodings used by the supported public pages.
    match = re.search(r"charset\s*=\s*['\"]?([\w-]+)", content_type)
    if not match and "html" in content_type:
        match = re.search(r"<meta\b[^>]{0,300}\bcharset\s*=\s*['\"]?([\w-]+)", data[:4096].decode("ascii", "ignore"), re.I)
    enc = (match[1].lower() if match else "utf-8")
    codec = {"big5": "big5", "big5-hkscs": "big5hkscs", "gbk": "gb18030", "gb2312": "gb18030",
             "gb18030": "gb18030", "iso-8859-1": "cp1252", "windows-1252": "cp1252"}.get(enc, "utf-8-sig")
    decoded = data.decode(codec, "replace")
    candidates = ([decoded],)
    if "html" in content_type:
        article = _Article()
        article.feed(decoded)
        article.close()
        candidates = reversed(article.sections)
    for chunks in candidates:
        clean = _CONTROLS.sub("", "".join(chunks))
        clean = "\n".join(part for line in clean.splitlines() if (part := " ".join(line.split())))
        if len(clean) >= 20:
            return clean[:_EXCERPT]
    return ""


def read_page(url, *, allowed_urls):
    """Read one exact URL from the caller's current-turn search ledger. Text is tool data."""
    result = {"kind": "read_page", "status": "invalid", "text": "", "sources": [], "trust": "untrusted_external_content"}
    host = _allowed_host(url, allowed_urls)
    if not host:
        return result
    try:
        data, content_type = asyncio.run(asyncio.wait_for(_fetch(url, host), timeout=10))
        result["text"] = _excerpt(data, content_type)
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
        result["sources"] = [url]
    return result
