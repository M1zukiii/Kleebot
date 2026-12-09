import unittest
from unittest.mock import patch

import httpx

from bot.resolver import ResolutionError, Resolver


BV = "BV18X4y1N7Yh"


class BiliPlaybackTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.media = {"dash": {"audio": [
            {"base_url": "https://cdn.example/quiet", "bandwidth": 64000},
            {"baseUrl": "https://cdn.example/song", "bandwidth": 128000},
        ]}}
        self.media_status = 200
        self.short_target = f"https://www.bilibili.com/video/{BV}/?p=2"
        client = httpx.Client(transport=httpx.MockTransport(self.respond))
        self.enterContext(patch("bot.bilibili_playback.httpx.Client", return_value=client))
        self.enterContext(patch("bot.resolver.yt_dlp.YoutubeDL", side_effect=AssertionError("unexpected yt-dlp call")))
        self.resolver = Resolver()
        self.resolver.bilibili_resolver = "web"

    def respond(self, request):
        url = request.url
        self.calls.append(url)
        if url.host == "b23.tv":
            return httpx.Response(302, headers={"Location": self.short_target})
        self.assertEqual(url.host, "api.bilibili.com")
        if url.path.endswith("/type"):
            data = {"result": [{"bvid": BV}]}
        elif url.path.endswith("/view"):
            data = {"bvid": BV, "title": "Song", "pages": [
                {"cid": 123, "duration": 100, "part": "A"},
                {"cid": 234, "duration": 90, "part": "B"}]}
        else:
            self.assertEqual(url.path, "/x/player/playurl")
            return httpx.Response(self.media_status, json={"code": 0, "data": self.media})
        return httpx.Response(200, json={"code": 0, "data": data})

    def test_short_link_plays_selected_part_and_uses_audio_only(self):
        track = self.resolver._resolve_sync("https://b23.tv/abc", "user")
        self.assertEqual(self.calls[-1].params["cid"], "234")
        self.assertEqual(track.stream_url, "https://cdn.example/song")
        self.assertEqual(track.http_headers["Referer"], self.short_target)
        self.assertEqual((track.resolver_name, track.duration, track.local_path), ("B站网页接口", 90, None))

    def test_search_resolves_first_video_once(self):
        self.resolver._resolve_sync("B站搜索雨爱", "user")
        self.assertEqual(self.calls[0].params["keyword"], "雨爱")
        self.assertEqual(self.calls[-1].params["cid"], "123")
        self.assertEqual(len(self.calls), 3)

    def test_denied_request_does_not_retry_or_change_source(self):
        self.media_status = 403
        with self.assertRaisesRegex(ResolutionError, "音轨解析失败（HTTP 403"):
            self.resolver._resolve_sync(BV, "user")
        self.assertEqual(len(self.calls), 2)

    def test_video_only_result_is_not_queued(self):
        self.media = {"dash": {"video": [{"baseUrl": "https://cdn.example/video"}]}}
        with self.assertRaisesRegex(ResolutionError, "独立音轨"):
            self.resolver._resolve_sync(BV, "user")

    def test_external_short_link_target_is_not_requested(self):
        self.short_target = f"https://example.org/video/{BV}/"
        with self.assertRaisesRegex(ResolutionError, "普通视频"):
            self.resolver._resolve_sync("https://b23.tv/abc", "user")
        self.assertEqual(len(self.calls), 1)
