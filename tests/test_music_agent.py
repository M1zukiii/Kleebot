from collections import deque
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

from bot.player import GuildPlayer, ffmpeg_executable
from bot.resolver import Resolver, Track, ResolutionError
from yt_dlp.utils import DownloadError


class MusicTests(unittest.IsolatedAsyncioTestCase):
    def test_download_pins_selected_bilibili_video_instead_of_searching_again(self):
        resolver = Resolver()
        resolver.bilibili_resolver = "yt-dlp"
        selected = 'https://www.bilibili.com/video/BV18X4y1N7Yh/?p=2'
        result = {'title':'selected','url':'https://media.example/audio',
            'extractor_key':'BiliBili','webpage_url':selected}
        with patch('bot.resolver.yt_dlp.YoutubeDL') as factory, patch.object(resolver,'_download_media_sync',return_value='track') as download:
            extract = factory.return_value.__enter__.return_value.extract_info
            extract.return_value = {'entries':[result]}
            self.assertEqual(resolver._resolve_sync('B站搜索测试歌曲','user'),'track')
            extract.assert_called_once_with('bilisearch1:测试歌曲',download=False)
            self.assertEqual(download.call_args.args[0],selected)

    def test_bilibili_download_failure_records_platform_and_phase_without_queue_claim(self):
        resolver = Resolver()
        with tempfile.TemporaryDirectory() as directory, patch('bot.resolver.yt_dlp.YoutubeDL') as factory:
            resolver.cache_dir = Path(directory)
            extract = factory.return_value.__enter__.return_value.extract_info
            extract.side_effect = DownloadError('unable to download video data: HTTP Error 403: Forbidden')
            with self.assertRaisesRegex(DownloadError,'B站音频下载阶段') as caught:
                resolver._download_media_sync('https://www.bilibili.com/video/BV18X4y1N7Yh/','测试','user',{})
            self.assertIsInstance(caught.exception.__cause__,DownloadError)

    def test_missing_selected_video_link_does_not_repeat_a_search(self):
        resolver = Resolver()
        resolver.bilibili_resolver = "yt-dlp"
        with patch('bot.resolver.yt_dlp.YoutubeDL') as factory, patch.object(resolver,'_download_media_sync') as download:
            factory.return_value.__enter__.return_value.extract_info.return_value = {
                'entries':[{'title':'selected','url':'https://media.example/audio','extractor_key':'BiliBili'}]}
            with self.assertRaisesRegex(ResolutionError,'缺少具体视频链接'):
                resolver._resolve_sync('bilisearch1:测试','user')
            download.assert_not_called()

    def test_bilibili_search_pages_and_prefixes_normalize(self):
        resolver = Resolver()
        for query in ('https://search.bilibili.com/zh-Hans/all?keyword=%E9%9B%A8%E7%88%B1', 'B站搜索雨爱', 'bilisearch1:雨爱'):
            self.assertEqual(resolver._normalize_query(query), 'bilisearch1:雨爱')
        with self.assertRaises(ValueError):
            resolver._normalize_query('https://search.bilibili.com/all')

    def test_bili_search_does_not_become_youtube_search(self):
        resolver = Resolver()
        resolver.bilibili_resolver = "yt-dlp"
        resolver.download_streams = False
        with patch('bot.resolver.yt_dlp.YoutubeDL') as ydl:
            extract = ydl.return_value.__enter__.return_value.extract_info
            extract.return_value = {'title': '雨爱', 'url': 'https://example.org/audio'}
            resolver._resolve_sync('B站搜索雨爱', 'user')
            self.assertEqual(extract.call_args.args[0], 'bilisearch1:雨爱')

    def test_ffmpeg_fallback_and_explicit_bad_path(self):
        with patch('bot.player.shutil.which', return_value=None), patch.dict('os.environ', {}, clear=True), patch.dict('sys.modules', {'imageio_ffmpeg': NS(get_ffmpeg_exe=lambda: 'bundled.exe')}):
            self.assertEqual(ffmpeg_executable(), 'bundled.exe')
        with patch('bot.player.shutil.which', return_value=None), patch.dict('os.environ', {'FFMPEG_EXECUTABLE': 'missing.exe'}):
            with self.assertRaisesRegex(RuntimeError, '路径不存在'):
                ffmpeg_executable()

    def test_source_errors_are_not_swallowed_as_empty_search_results(self):
        resolver = Resolver()
        resolver.bilibili_resolver = "yt-dlp"
        with patch('bot.resolver.yt_dlp.YoutubeDL') as ydl:
            extract = ydl.return_value.__enter__.return_value.extract_info
            extract.side_effect = DownloadError('HTTP Error 412: Precondition Failed')
            with self.assertRaisesRegex(DownloadError, '412'):
                resolver._resolve_sync('bilisearch1:雨爱', 'user')
            self.assertFalse(ydl.call_args.args[0]['ignoreerrors'])
            extract.side_effect = None
            extract.return_value = {'entries': []}
            with self.assertRaisesRegex(ResolutionError, '没有返回可播放'):
                resolver._resolve_sync('bilisearch1:雨爱', 'user')

    async def test_failed_start_does_not_leave_queued_or_current_track(self):
        track = Track('雨爱', 'https://example.org/v', 'audio', None, 'user', {})
        resolver = NS(resolve=AsyncMock(return_value=track))
        player = GuildPlayer(NS(), 1, resolver)
        async def fail(instance, interaction):
            player.current = player.queue.popleft()
            raise RuntimeError('play failed')
        with patch('bot.player.ffmpeg_executable', return_value='ffmpeg'), patch.object(GuildPlayer, 'ensure_playing', fail):
            with self.assertRaises(RuntimeError):
                await player.enqueue(NS(user=NS(display_name='user')), '雨爱')
        self.assertEqual(len(player.queue), 0)
        self.assertIsNone(player.current)


if __name__ == '__main__':
    unittest.main()
