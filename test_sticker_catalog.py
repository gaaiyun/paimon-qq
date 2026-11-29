"""Offline checks for source-aware selection and the QQ image delivery cache."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).parent / "release" / "paimon-travel"))
from stickers import catalog, matcher


class StickerCatalogTests(unittest.TestCase):
    def test_replay_or_change_only_for_direct_sticker_followups(self):
        for query in ("派蒙，再發剛才那張表情包", "剛才那張貼圖我沒保存，再發一次吧"):
            self.assertEqual(matcher.sticker_followup(query), "@previous")
        for query in ("換個表情包", "没看到啊别的表情包继续吧"):
            self.assertEqual(matcher.sticker_followup(query), "@different")
        for query in ("她说「再发刚才那张表情包」", "別發圖片", "再发刚才那张照片", "換個吃瓜表情包"):
            self.assertIsNone(matcher.sticker_followup(query))

    def test_fluent_mirror_uses_pinned_bytes_only_after_transient_failure(self):
        data = (catalog._ROOT / "fluent/assets/f_1f389.png").read_bytes()
        row = dict(path="example face.png", size=len(data), sha=sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest())
        with patch.dict(catalog._REACTIONS, {"f_test": row}), TemporaryDirectory() as folder:
            with patch.object(catalog, "urlopen", side_effect=[URLError("timeout"), BytesIO(data)]) as download:
                self.assertEqual(catalog.resolve_sticker("f_test", folder).read_bytes(), data)
                self.assertEqual(download.call_args.args[0], catalog._MIRROR + "example%20face.png")
        with patch.dict(catalog._REACTIONS, {"f_test": row}), TemporaryDirectory() as folder:
            denial = HTTPError("https://example.invalid/", 404, "missing", {}, None)
            with patch.object(catalog, "urlopen", side_effect=denial) as download, self.assertRaises(HTTPError):
                catalog.resolve_sticker("f_test", folder)
            self.assertEqual(download.call_count, 1)

    def test_sticker_recovery_in_ordinary_chat(self):
        for message in ("没看到啊别的表情包继续吧", "沒收到，再來個表情包", "换个表情包"):
            self.assertTrue(matcher.is_sticker_request(message))
            self.assertTrue(matcher.pick_sticker(message)[1].startswith("q_"))
        text = "瓜切好啦，派蒙來張 QQ 吃瓜表情包"
        self.assertTrue(matcher.is_sticker_request(text))
        self.assertEqual(matcher.pick_sticker(text)[1], "q_271")
        for message in ("别发表情包", "朋友说「再来张表情包」", "换个表情包，但先只回文字"):
            self.assertFalse(matcher.is_sticker_request(message))

    def test_qq_and_paimon_sources(self):
        for text, expected in [
            ("我想要QQ自帶的吃瓜表情", "q_271"), ("来张派蒙的吃瓜贴图", "gossip"),
            ("幫我找一張翻白眼的表情包", "q_22"), ("给我发个狗头表情", "q_277"),
            ("QQ表情 捂脸", "q_264"), ("來個表情包", "greeting"),
            ("表情 吃饼干", "snack"), ("QQ表情 霸王珍珠奶茶", None),
            ("发我的收藏表情", None), ("別發圖片，只要文字", None),
        ]:
            with self.subTest(text=text):
                self.assertEqual(matcher.pick_sticker(text)[1], expected)
        for text, expected in [("我當場裂開", "q_357"), ("尷尬", "q_10"), ("偷笑", "q_20"),
                               ("吃瓜", "q_271"), ("派蒙的吃瓜", "gossip")]:
            self.assertEqual(matcher.reaction_candidates(text, 1)[0][0], expected)
        self.assertIn("QQ 系统表情", matcher.reaction_candidates("狗头保命")[0][1])
        self.assertEqual(matcher.reaction_candidates("只发文字，不要贴图"), [])

    def test_address_keeps_the_intended_sticker_source(self):
        for message, expected in [
            ("派蒙，给我发个QQ自带的吃瓜表情", "q_271"),
            ("小派蒙來個QQ白眼", "q_22"),
            ("派蒙的吃瓜", "gossip"),
            ("派蒙抱瓜贴图", "gossip"),
            ("派蒙，来张派蒙的吃瓜贴图", "gossip"),
            ("在QQ里我想看派蒙的吃瓜", "gossip"),
        ]:
            with self.subTest(message=message):
                self.assertEqual(matcher.reaction_candidates(message, 1)[0][0], expected)
                if message.startswith(("派蒙", "小派蒙")):
                    self.assertTrue(matcher.is_sticker_request(message))
                    self.assertEqual(matcher.pick_sticker(message)[1], expected)

    def test_extensible_catalog_and_offline_bundle(self):
        self.assertGreater(len(catalog._QQ), 300)
        self.assertGreater(len(catalog._REACTIONS), 1500)
        self.assertEqual(matcher.pick_sticker("找个珍珠奶茶的贴图")[1], "f_1f9cb")
        with TemporaryDirectory() as folder, patch.object(catalog, "urlopen", side_effect=AssertionError):
            self.assertTrue(catalog.resolve_sticker("snack", folder).is_file())
            self.assertTrue(catalog.resolve_sticker("f_1fae0", folder).is_file())
            with self.assertRaises(KeyError):
                catalog.resolve_sticker("../../file", folder)

    def test_qq_download_is_verified_and_atomic(self):
        data = (catalog._ROOT / "fluent/assets/f_1f389.png").read_bytes()
        digest = sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        row = dict(label="吃瓜", version="123", sha=digest, size=len(data))
        archive = BytesIO()
        with ZipFile(archive, "w") as members:
            members.writestr("271/png/271.png", data)
        frozen = archive.getvalue()
        expected_url = "https://wa.qq.com/qgif-web-permanent/sysemoji/v1/singleres/271_base_123.zip"

        def download(url, timeout):
            self.assertEqual(url, expected_url)
            return BytesIO(frozen)

        with TemporaryDirectory() as folder, patch.dict(catalog._QQ, {"q_271": row}):
            with patch.object(catalog, "urlopen", side_effect=download):
                with ThreadPoolExecutor(3) as workers:
                    paths = list(workers.map(lambda _: catalog.resolve_sticker("q_271", folder), range(3)))
                self.assertEqual(len(set(paths)), 1)
                self.assertEqual(paths[0].read_bytes(), data)
            with patch.object(catalog, "urlopen", side_effect=AssertionError):
                self.assertEqual(catalog.resolve_sticker("q_271", folder), paths[0])
            paths[0].write_bytes(b"Z" * len(data))
            with patch.object(catalog, "urlopen", side_effect=download):
                self.assertEqual(catalog.resolve_sticker("q_271", folder).read_bytes(), data)
            row["sha"] = "0" * 40
            with patch.object(catalog, "urlopen", side_effect=download), self.assertRaises(ValueError):
                catalog.resolve_sticker("q_271", folder)


if __name__ == "__main__":
    unittest.main()
