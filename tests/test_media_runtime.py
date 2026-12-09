import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yt_dlp
from yt_dlp.utils import DownloadError

from bot.diagnostics import DiagnosticStore, explanation, scrub
from bot.media_runtime import media_options, source_error_message
from bot.moderation import ModerationError
from bot.resolver import Resolver


class MediaRuntimeTests(unittest.TestCase):
    def test_auto_enables_available_node_and_disables_remote_scripts(self):
        with patch.dict(os.environ, {}, clear=True), patch('bot.media_runtime.shutil.which',side_effect=lambda name: '/node' if name=='node' else None):
            options = media_options({'format':'bestaudio/best','ignoreerrors':False})
        self.assertEqual(options['js_runtimes'], {'node':{}})
        self.assertEqual(options['remote_components'], set())
        self.assertFalse(options['ignoreerrors'])
        self.assertEqual(options['socket_timeout'],12)
        self.assertEqual(options['extractor_retries'],0)
        with yt_dlp.YoutubeDL(options) as client:
            self.assertIn('node',client.params['js_runtimes'])

    def test_deno_preferred_and_explicit_paths_and_disable_respected(self):
        with patch.dict(os.environ, {}, clear=True), patch('bot.media_runtime.shutil.which',return_value='/runtime'):
            self.assertEqual(media_options({})['js_runtimes'], {'deno':{}})
        with patch.dict(os.environ, {'YTDLP_JS_RUNTIME':'node','YTDLP_JS_RUNTIME_PATH':r'C:\Node With Space\node.exe'},clear=True):
            self.assertEqual(media_options({})['js_runtimes'], {'node':{'path':r'C:\Node With Space\node.exe'}})
        with patch.dict(os.environ, {'YTDLP_JS_RUNTIME':'none'},clear=True):
            self.assertEqual(media_options({})['js_runtimes'], {})
        with patch.dict(os.environ, {'YTDLP_JS_RUNTIME':'unknown'},clear=True):
            with self.assertRaises(ValueError):
                media_options({})

    def test_search_and_metadata_receive_runtime_options_and_keep_source(self):
        resolver = Resolver()
        resolver.bilibili_resolver = "yt-dlp"
        resolver.download_streams = False
        with patch.dict(os.environ,{'YTDLP_JS_RUNTIME':'node'},clear=True), patch('bot.resolver.yt_dlp.YoutubeDL') as factory:
            extract = factory.return_value.__enter__.return_value.extract_info
            extract.return_value = {'title':'test','url':'https://example.test/audio'}
            resolver._resolve_sync('song name','user')
            self.assertEqual(extract.call_args.args[0],'ytsearch1:song name')
            self.assertEqual(factory.call_args.args[0]['js_runtimes'],{'node':{}})
            resolver._resolve_sync('B站搜索测试','user')
            self.assertEqual(extract.call_args.args[0],'bilisearch1:测试')
            resolver._video_metadata_sync('https://example.test/video')
            self.assertEqual(factory.call_args.args[0]['js_runtimes'],{'node':{}})

    def test_slash_source_errors_are_classified_without_exposing_raw_details(self):
        for error, expected in [('Sign in to confirm you are not a bot','YouTube'),
                ('No supported JavaScript runtime could be found','JavaScript'),
                ('HTTP Error 429: Too Many Requests','频率'),
                ('getaddrinfo failed','网络'),('HTTP Error 403: Forbidden','403'),
                ('Private video','私密')]:
            with self.subTest(error=error):
                self.assertIn(expected,explanation(DownloadError(error)))
        self.assertIn('B站',source_error_message(DownloadError('HTTP Error 412'),bilibili=True))
        self.assertIn('B站音频来源',explanation(DownloadError('B站音频下载阶段失败：HTTP Error 403')))

    def test_wrapped_source_cause_is_preserved_and_sensitive_headers_urls_redacted(self):
        with tempfile.TemporaryDirectory() as directory:
            store = DiagnosticStore(Path(directory)/'diagnostics.db')
            try:
                try:
                    raise DownloadError('Sign in to confirm not a bot https://example.test/watch?secret=private-value\nCookie: session=private-cookie\nAuthorization: Bearer private-auth')
                except DownloadError as cause:
                    raise ModerationError('音乐来源暂时无法解析') from cause
            except ModerationError as error:
                incident = store.record('点播',error,guild=1)
            detail = store.recent(1,incident)[0]['detail']
        self.assertIn('DownloadError',detail)
        self.assertIn('Sign in',detail)
        for value in ('private-value','private-cookie','private-auth'):
            self.assertNotIn(value,detail)
        self.assertNotIn('password',scrub('https://user:password@example.test/video?x=private'))
