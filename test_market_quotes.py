"""Tencent quote contract tests; set PAIMON_TEST_MARKET_QUOTES=1 for the live feed."""

from datetime import datetime, timezone
from decimal import Decimal
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent / "release" / "paimon-travel"))
import market_quotes as market


def row(symbol, stamp, price="4321.25", change="-1.50", percent="-0.03", code=None):
    fields = [""] * 33
    fields[2] = code if code is not None else market._INDEXES[symbol][1]
    fields[4] = "4322.75"
    fields[3], fields[30], fields[31], fields[32] = price, stamp, change, percent
    return f'v_{symbol}="{"~".join(fields)}";'


class MarketQuoteTest(unittest.TestCase):
    def test_partial_response_order_identity_links_and_timezones(self):
        feed = "\n".join([
            row("usDJI", "2026-11-27 13:38:45"),
            row("sh000001", "20261127161427"),
            row("hkHSI", "2026/11/27 18:30:57", code="HSCEI"),
        ])
        with patch.object(market, "_fetch_rows", return_value=feed) as fetch:
            result = market.fetch_market_quotes(["hkHSI", "sh000001", "usDJI", "usDJI"])
        fetch.assert_called_once_with(("hkHSI", "sh000001", "usDJI"))
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["sources"], ["https://gu.qq.com/sh000001", "https://gu.qq.com/usDJI"])
        cn, us = result["quotes"]
        self.assertEqual(cn["as_of"], "2026-11-27T16:14:27+08:00")
        self.assertEqual(us["as_of"], "2026-11-27T13:38:45-05:00")
        self.assertEqual(cn["change_percent"], "-0.03")
        self.assertIn("恒生指数：暂未取得", result["text"])
        self.assertIn(us["source_url"], result["text"])

    def test_source_time_distinguishes_intraday_post_close_stale_and_short_session(self):
        cases = [
            ("usINX", "2026-11-27 13:38:45", "2026-11-29T01:00:00", "post_close_quote", "-05:00"),
            ("usINX", "2026-11-25 13:38:45", "2026-11-25T18:40:00", "quote", "-05:00"),
            ("usINX", "2026-11-25 13:38:45", "2026-11-25T23:40:00", "historical_quote", "-05:00"),
            ("usIXIC", "2026-06-03 16:14:00", "2026-06-03T20:15:00", "post_close_quote", "-04:00"),
            ("hkHSI", "2026/11/27 16:04:10", "2026-11-27T08:05:00", "quote", "+08:00"),
            ("hkHSI", "2026/11/27 18:30:00", "2026-12-05T12:00:00", "historical_post_close_quote", "+08:00"),
        ]
        for symbol, stamp, now, kind, offset in cases:
            with self.subTest(symbol=symbol, stamp=stamp, now=now):
                raw = market._ROW.fullmatch(row(symbol, stamp))[2]
                parsed = market._parse_row(symbol, raw, datetime.fromisoformat(now).replace(tzinfo=timezone.utc))
                self.assertEqual(parsed["quote_kind"], kind)
                self.assertTrue(parsed["as_of"].endswith(offset))
                self.assertIn("报价", market._LABELS[kind])
                self.assertNotIn("收盘", market._LABELS[kind])

    def test_invalid_input_and_bad_or_unreachable_feed(self):
        with patch.object(market, "_fetch_rows") as fetch:
            for invalid in ([], ["sh000001,usDJI"], ["https://example.org"], [[]], 42):
                self.assertEqual(market.fetch_market_quotes(invalid)["status"], "invalid")
            fetch.assert_not_called()
        for tick in [row("usDJI", "bad"), row("usDJI", "2040-01-03 16:00:00"),
                     row("usDJI", "2026-11-27 13:40:00", price="0"),
                     row("usDJI", "2026-11-27 13:40:00", percent="NaN"), 'v_usDJI="";']:
            with self.subTest(tick=tick), patch.object(market, "_fetch_rows", return_value=tick):
                result = market.fetch_market_quotes("usDJI")
                self.assertEqual((result["status"], result["quotes"]), ("unavailable", []))
        with patch.object(market, "_fetch_rows", side_effect=httpx.ConnectTimeout("upstream timeout")):
            result = market.fetch_market_quotes()
            self.assertEqual(result["status"], "unavailable")
            self.assertEqual(result["sources"], [])

    @unittest.skipUnless(os.environ.get("PAIMON_TEST_MARKET_QUOTES") == "1", "external HTTPS opt-in")
    def test_live_six_indices(self):
        result = market.fetch_market_quotes()
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual([q["symbol"] for q in result["quotes"]], list(market._INDEXES))
        for quote in result["quotes"]:
            price, yesterday = Decimal(quote["price"]), Decimal(quote["previous_close"])
            self.assertGreater(price, 0)
            change = price - yesterday
            self.assertLessEqual(abs(Decimal(quote["change"]) - change), Decimal("0.01"))
            self.assertLessEqual(abs(Decimal(quote["change_percent"]) - 100 * change / yesterday), Decimal("0.01"))
            self.assertTrue(datetime.fromisoformat(quote["as_of"]).tzinfo)


if __name__ == "__main__":
    unittest.main()
