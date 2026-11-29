"""Read-only index snapshots from Tencent Securities for QQ market queries."""

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx


# Symbols, exchange time zones and timestamp formats for Tencent's full quote feed.
_MARKETS = {
    "CN": ("Asia/Shanghai", "北京", "%Y%m%d%H%M%S", time(15)),
    "HK": ("Asia/Hong_Kong", "香港", "%Y/%m/%d %H:%M:%S", time(16, 10)),
    "US": ("America/New_York", "美东", "%Y-%m-%d %H:%M:%S", time(16)),
}
_INDEXES = {
    "sh000001": ("上证指数", "000001", "CN"),
    "sz399001": ("深证成指", "399001", "CN"),
    "hkHSI": ("恒生指数", "HSI", "HK"),
    "usDJI": ("道琼斯工业平均指数", ".DJI", "US"),
    "usINX": ("标普500指数", ".INX", "US"),
    "usIXIC": ("纳斯达克综合指数", ".IXIC", "US"),
}
_ROW = re.compile(r'v_([A-Za-z0-9]+)="([^"\r\n]*)";')
_NUMBER = re.compile(r"[+-]?\d{1,12}(?:\.\d{1,9})?")


def _quote_kind(stamp, market, now):
    """Classify the update time; Tencent's snapshot has no final-close flag."""
    close = _MARKETS[market][3]
    month_day = stamp.month, stamp.day
    if market == "US":
        # NYSE and Nasdaq close at 13:00 the Friday after the fourth Thursday
        # in November, and on trading days falling on July 3 or December 24.
        thanksgiving_friday = stamp.month == 11 and stamp.weekday() == 4 and 23 <= stamp.day <= 29
        if thanksgiving_friday or month_day in ((7, 3), (12, 24)):
            close = time(13)
    elif market == "HK" and month_day in ((12, 24), (12, 31)):
        close = time(12, 10)

    after_close = stamp.time() >= close
    age = now - stamp
    if age > timedelta(days=4):
        return "historical_post_close_quote" if after_close else "historical_quote"
    if after_close:
        return "post_close_quote"
    if age > timedelta(hours=1):
        return "historical_quote"
    return "quote"


_LABELS = {
    "post_close_quote": "收市后更新的最近报价，可能延时",
    "quote": "最近报价，可能延时",
    "historical_post_close_quote": "较早交易日收市后更新的报价",
    "historical_quote": "较早报价",
}


def _parse_row(symbol, raw, now):
    name, expected_code, market = _INDEXES[symbol]
    zone, zone_label, fmt, _ = _MARKETS[market]
    # Full QQ quote: 2=code, 3/4=level/previous close, 30=source timestamp, 31/32=change/%.
    fields = raw.split("~")
    if len(fields) < 33 or fields[2] != expected_code:
        return None
    values = (fields[3], fields[4], fields[31], fields[32])
    if not all(_NUMBER.fullmatch(value) for value in values):
        return None
    try:
        price, previous_close, change, percent = (Decimal(value) for value in values)
        stamp = datetime.strptime(fields[30], fmt).replace(tzinfo=ZoneInfo(zone))
    except (ValueError, InvalidOperation, ZoneInfoNotFoundError):
        return None
    if min(price, previous_close) <= 0 or stamp > now + timedelta(minutes=2) or stamp.weekday() >= 5:
        return None
    kind = _quote_kind(stamp, market, now)
    return {
        "symbol": symbol, "name": name, "price": f"{price:.2f}", "previous_close": f"{previous_close:.2f}",
        "change": f"{change:+.2f}",
        "change_percent": f"{percent:+.2f}", "as_of": stamp.isoformat(), "timezone": zone,
        "time_label": f"{stamp:%Y-%m-%d %H:%M:%S} {zone_label}", "quote_kind": kind,
        "source_url": f"https://gu.qq.com/{symbol}",
    }


def _fetch_rows(symbols):
    # Only local whitelist entries may enter this path, never the QQ message.
    url = "https://qt.gtimg.cn/q=" + ",".join(symbols)
    with httpx.Client(timeout=httpx.Timeout(8, connect=4), follow_redirects=False, trust_env=False) as client:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            data = bytearray()
            for block in response.iter_bytes():
                data.extend(block)
                if len(data) > 64_000:
                    raise ValueError("unexpectedly large quote feed")
    return data.decode("gb18030")


def fetch_market_quotes(symbols=None):
    """Fetch the requested whitelist entries, defaulting to all six in market order."""
    result = {"kind": "market_quotes", "status": "invalid", "text": "", "sources": [], "quotes": []}
    if symbols is None:
        symbols = tuple(_INDEXES)
    elif isinstance(symbols, str):
        symbols = (symbols,)
    try:
        symbols = tuple(dict.fromkeys(symbols))
        valid = bool(symbols) and all(symbol in _INDEXES for symbol in symbols)
    except TypeError:
        valid = False
    if not valid:
        result["text"] = "可以查询上证指数、深证成指、恒生指数、道指、标普500和纳斯达克综合指数。"
        return result
    try:
        rows = dict(_ROW.findall(_fetch_rows(symbols)))
    except (httpx.HTTPError, ValueError):
        rows = {}
    now = datetime.now(timezone.utc)
    lines = []
    for symbol in symbols:
        quote = _parse_row(symbol, rows.get(symbol, ""), now)
        if not quote:
            lines.append(f"{_INDEXES[symbol][0]}：暂未取得可核验的行情。")
            continue
        result["quotes"].append(quote)
        result["sources"].append(quote["source_url"])
        lines.append(f"{quote['name']} {quote['price']} 点（{quote['change_percent']}%）"
                     f"｜{_LABELS[quote['quote_kind']]}\n{quote['time_label']}  {quote['source_url']}")
    count = len(result["quotes"])
    result["status"] = "ok" if count == len(symbols) else "partial" if count else "unavailable"
    result["text"] = ("腾讯证券指数行情（时间为来源更新时间）\n" if count else "") + "\n".join(lines)
    return result
