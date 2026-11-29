from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent / "release" / "paimon-travel"))
import daily_life
import public_feeds
import shadow_game
import workstation


class Outings(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "travel"
        self.enterContext(patch.dict("os.environ", QQ_ALLOWED_USERS="traveler"))
        self.card = {"title":"给营地画张地图","url":"https://www.bilibili.com/video/BV1abc234567","excerpt":"剪纸和手绘。"}

    def test_offline_and_unreadable_source_then_recall_across_calls(self):
        with patch.object(workstation, "online_cards", return_value=([], "offline")), patch.object(
            public_feeds,"fetch",side_effect=[([], "login_required"),([self.card], "ok")]
        ) as fetch:
            first = daily_life.browse(self.folder,"traveler","one","rednote")
            self.assertEqual(fetch.call_count, 2)
            self.assertIn("要登录", first)
            self.assertIn("云端", first)
            self.assertIn(self.card["url"], first)
            self.assertEqual(first,daily_life.browse(self.folder,"traveler","one","rednote"))
            recall = daily_life.browse(self.folder,"traveler","two","previous")
            self.assertIn(self.card["title"], recall)
            self.assertIn(self.card["url"], recall)
            self.assertEqual(fetch.call_count, 2)
        with self.assertRaises(ValueError):
            daily_life.browse(self.folder,"other","three","previous")

    def test_online_cards_and_negative_intent(self):
        with patch.object(workstation,"online_cards",return_value=([self.card],"ok")), patch.object(public_feeds,"fetch") as cloud:
            self.assertIn("电脑桥",daily_life.browse(self.folder,"traveler","one","bili"))
            cloud.assert_not_called()
        self.assertTrue(public_feeds.valid_card("bili",self.card))
        self.assertFalse(public_feeds.valid_card("zhihu",self.card))
        self.assertEqual(daily_life.browse_request("派蒙，去逛逛B站吧"), "bili")
        self.assertEqual(daily_life.browse_request("你今天刷到了什么？"), "previous")
        self.assertFalse(daily_life.invites_outing("先别刷B站，我只想说话"))
        self.assertFalse(shadow_game.intent("我猜你也饿了"))
        self.assertEqual(shadow_game.intent("我猜是雨伞"),"guess:雨伞")

    def test_edge_receipt_is_distinct_from_anonymous_fetch(self):
        with patch.object(workstation,"online_cards",return_value=([self.card],"edge")), patch.object(public_feeds,"fetch") as cloud:
            result = daily_life.browse(self.folder,"traveler","edge-event","bili")
            self.assertIn("电脑上的 Edge 推荐页",result)
            self.assertIn(self.card["url"],result)
            cloud.assert_not_called()

    def test_explicit_edge_request_never_reports_anonymous_content(self):
        request = daily_life.browse_request("派蒙，用我本地的Edge刷一下小红书吧")
        self.assertEqual(request,"edge/rednote")
        self.assertIsNone(daily_life.browse_request("不用Edge看小红书，我只想听你说"))
        with patch.object(workstation,"online_cards",return_value=([self.card],"ok")), patch.object(public_feeds,"fetch") as cloud:
            self.assertIn("没从你电脑上的 Edge 拿到",daily_life.browse(self.folder,"traveler","explicit",request))
            cloud.assert_not_called()


if __name__ == "__main__":
    unittest.main()
