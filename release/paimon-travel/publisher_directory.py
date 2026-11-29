"""Find candidate project homepages from the public DBpedia directory."""

import json
import re
from time import monotonic
from urllib.parse import quote, urlsplit

import httpx

from . import public_pages, research_tools


_ENDPOINT = "https://dbpedia.org/sparql"
_NAME = re.compile(r"[A-Za-z\u3400-\u9fff][A-Za-z0-9\u3400-\u9fff.+# -]{0,46}[A-Za-z0-9\u3400-\u9fff+#]")
_PRIVATE = re.compile(r"password|secret|bearer|api.?key|token|(?:sk|ghp|eyJ)[_-]|私[钥鑰]|密[码碼]|"
                      r"令牌|验[证證][码碼]|(?:我|本人)的|身份[证證]|\d{7}", re.I)
_LABEL_SUFFIXES = ("", " (software)", " (company)", " (organization)", " (website)", " (project)")


def _subjects(name):
    titles = dict.fromkeys((name, name[0].upper() + name[1:]))
    return {"http://dbpedia.org/resource/" + quote((title + suffix).replace(" ", "_"), safe="()_-"): title + suffix
            for title in titles for suffix in _LABEL_SUFFIXES}


def _query(name):
    subjects = " ".join("<" + uri + ">" for uri in _subjects(name))
    return ("SELECT DISTINCT ?resource ?site WHERE { VALUES ?resource { " + subjects + " } "
            "?resource <http://xmlns.com/foaf/0.1/homepage> ?site } LIMIT 12")


def _origin(site):
    if not isinstance(site, str) or len(site) > 1024 or re.search(r"[\s\\<>]", site):
        return ""
    try:
        parts = urlsplit(site)
        host = parts.hostname
        if not host or parts.scheme not in {"http", "https"} or parts.netloc.lower() not in {host, host + ":443", host + ":80"}:
            return ""
        origin = "https://" + host + "/"
        return origin if public_pages._allowed_host(origin, [origin]) else ""
    except ValueError:
        return ""


def _candidates(name, data):
    found = {}
    subjects = _subjects(name)
    for row in data["results"]["bindings"][:12]:
        entity, site = (row[k]["value"] for k in ("resource", "site"))
        if not isinstance(entity, str) or entity not in subjects:
            continue
        url = _origin(site)
        if url:
            directory = entity.replace("http://", "https://", 1)
            found[url] = {"url": url, "title": subjects[entity], "source_type": "publisher_candidate",
                          "source_basis": "DBpedia 条目关联的主页，待核对站点正文：" + directory,
                          "directory_url": directory}
    # One ambiguous name can legitimately point at unrelated projects. Let normal search resolve it.
    return tuple(found.values()) if len(found) == 1 else ()


def lookup(name, *, timeout=2.0):
    """Return one unverified candidate or empty, without retaining a lookup history."""
    if (not isinstance(name, str) or not _NAME.fullmatch(name) or len(name.split()) > 5
            or _PRIVATE.search(name) or research_tools._PRIVATE_TOPIC.search(name.translate(research_tools._VERBS))):
        return ()
    if not isinstance(timeout, (int, float)) or not 0 < timeout <= 60:
        return ()
    limit = min(3.0, timeout)
    deadline = monotonic() + limit
    params = {"query": _query(name), "format": "application/sparql-results+json", "timeout": max(1, int(limit * 850))}
    try:
        with httpx.Client(timeout=limit, follow_redirects=False, trust_env=False) as client:
            with client.stream("GET", _ENDPOINT, params=params, headers={"Accept-Encoding": "identity",
                               "User-Agent": "PaimonResearch/1.0"}) as reply:
                reply.raise_for_status()
                if reply.headers.get("content-encoding", "identity").lower() != "identity":
                    return ()
                raw = bytearray()
                for chunk in reply.iter_bytes():
                    if len(raw) + len(chunk) > 32768 or monotonic() >= deadline:
                        return ()
                    raw.extend(chunk)
                return _candidates(name, json.loads(raw))
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        return ()
