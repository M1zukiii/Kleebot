import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

import discord

from bot.ambient_chat import AmbientReplies, AmbientStore
from bot.chat_model import ChatConfig, ChatModel
from bot.model_budget import BasicModeError


class AmbientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.temp.cleanup)
        self.now = 1800000000.
        self.chat = NS(enabled=True, generate=AsyncMock(return_value='嘿嘿，Klee也想来一口！'))
        self.ai = NS(chat_model=self.chat, _system_prompt=Mock(return_value='你是Klee，保持当前人设。'))
        self.service = AmbientReplies(self.ai, self.temp.name, clock=lambda:self.now, roll=lambda:0)

    def message(self, identifier, actor=1, text='今天晚饭真好吃哈哈', channel_id=10, guild_id=1):
        guild = NS(id=guild_id, default_role=object(), me=object())
        channel = Mock(spec=discord.TextChannel)
        channel.id = channel_id
        channel.permissions_for.return_value = NS(view_channel=True, send_messages=True)
        return NS(id=identifier, guild=guild, channel=channel, author=NS(id=actor,bot=False),
            content=text, type=discord.MessageType.default, reference=None, mentions=[],
            role_mentions=[], mention_everyone=False, attachments=[], embeds=[], webhook_id=None,
            created_at=datetime.fromtimestamp(self.now,timezone.utc), reply=AsyncMock())

    async def seed(self):
        await self.service.observe(self.message(1,1), 9, '!')
        await self.service.observe(self.message(2,2), 9, '!')

    async def test_local_selection_then_one_short_persona_call_without_tools_or_memory(self):
        await self.seed()
        self.chat.generate.assert_not_awaited()
        message = self.message(3)
        self.assertTrue(await self.service.observe(message,9,'!'))
        self.chat.generate.assert_awaited_once()
        args = self.chat.generate.await_args.kwargs
        self.ai._system_prompt.assert_called_once_with(1)
        self.assertIn('保持当前人设', args['instructions'])
        self.assertFalse(args['web_search'])
        self.assertEqual(args['max_tokens'],800)
        self.assertIn('A：',args['text'])
        self.assertNotIn('ID:',args['text'])
        self.assertFalse(message.reply.await_args.kwargs['mention_author'])
        self.assertFalse(message.reply.await_args.kwargs['allowed_mentions'].everyone)

    async def test_probability_and_single_speaker_do_not_call_api(self):
        self.service.roll = lambda:.15
        await self.seed()
        await self.service.observe(self.message(3),9,'!')
        self.chat.generate.assert_not_awaited()
        self.service.roll = lambda:0
        self.service.buffers.clear()
        for identifier in range(4,8):
            await self.service.observe(self.message(identifier,1),9,'!')
        self.chat.generate.assert_not_awaited()

    async def test_commands_replies_private_channels_and_sensitive_messages_are_skipped(self):
        cases = []
        for text in ('!晚饭好吃','/晚饭好吃','哈哈，帮我删除频道','今天很抑郁，哈哈','晚饭好吃 https://x.example','晚饭密码哈哈','不要回复哈哈'):
            cases.append(self.message(3,text=text))
        for attribute,value in [('guild',None),('reference',object()),('mentions',[NS(id=2)]),
                ('attachments',[object()]),('webhook_id',1),('embeds',[object()])]:
            message = self.message(3)
            setattr(message,attribute,value)
            cases.append(message)
        private = self.message(3)
        private.channel.permissions_for.return_value.view_channel = False
        cases.append(private)
        thread = self.message(3)
        thread.channel = Mock(spec=discord.Thread)
        thread.channel.id = 10
        cases.append(thread)
        bot = self.message(3)
        bot.author.bot = True
        cases.append(bot)
        for message in cases:
            with self.subTest(text=message.content):
                await self.seed()
                self.assertFalse(await self.service.observe(message,9,'!'))
        self.chat.generate.assert_not_awaited()

    async def test_direct_attention_and_sensitive_topic_clear_context_and_cool_down(self):
        await self.seed()
        self.service.note_direct(self.message(3))
        self.assertNotIn(10,self.service.buffers)
        for identifier in range(4,7):
            await self.service.observe(self.message(identifier,identifier%2+1),9,'!')
        self.chat.generate.assert_not_awaited()

    async def test_silence_errors_and_overlong_outputs_never_post_or_retry(self):
        for response in ('[SILENT]','x'*121,'@everyone 哈哈','https://x.example',''):
            self.service = AmbientReplies(self.ai, Path(self.temp.name)/str(len(response)), clock=lambda:self.now, roll=lambda:0)
            self.chat.generate.return_value = response
            await self.seed()
            message = self.message(3)
            self.assertFalse(await self.service.observe(message,9,'!'))
            message.reply.assert_not_awaited()
        self.service = AmbientReplies(self.ai, Path(self.temp.name)/'failed',clock=lambda:self.now,roll=lambda:0)
        self.chat.generate.side_effect = BasicModeError('budget exceeded')
        await self.seed()
        message = self.message(3)
        self.assertFalse(await self.service.observe(message,9,'!'))
        count = self.chat.generate.await_count
        await self.service.observe(self.message(4,2),9,'!')
        self.assertEqual(self.chat.generate.await_count,count)
        message.reply.assert_not_awaited()

    async def test_inflight_reply_is_dropped_after_direct_message_or_disable_or_new_message(self):
        for action in ('direct','disable','new'):
            self.service = AmbientReplies(self.ai,Path(self.temp.name)/action,clock=lambda:self.now,roll=lambda:0)
            entered, release = asyncio.Event(), asyncio.Event()
            async def generate(**kwargs):
                entered.set()
                await release.wait()
                return 'Klee也想吃！'
            self.chat.generate.side_effect = generate
            await self.seed()
            message = self.message(3)
            task = asyncio.create_task(self.service.observe(message,9,'!'))
            await entered.wait()
            if action == 'direct':
                self.service.note_direct(message)
            elif action == 'disable':
                self.service.store.configure(1,False)
            else:
                await self.service.observe(self.message(4,2),9,'!')
            release.set()
            self.assertFalse(await task)
            message.reply.assert_not_awaited()

    async def test_real_model_uses_shared_spend_and_basic_mode_blocks_calls(self):
        with patch.dict(os.environ,{'KLEE_DATA_DIR':self.temp.name}):
            model = ChatModel(ChatConfig('openai','test','gpt-6.2-sol',None,60))
        create = AsyncMock(return_value=NS(status='completed',output_text='Klee也想吃！',usage=NS(input_tokens=1000,output_tokens=100)))
        model._client = NS(responses=NS(create=create))
        self.ai.chat_model = model
        await self.seed()
        self.assertTrue(await self.service.observe(self.message(3),9,'!'))
        self.assertIn('$0.003/', model.spend.summary())
        model.budget.set_basic(True)
        self.now += 3601
        for identifier in range(4,7):
            await self.service.observe(self.message(identifier,identifier%2+1),9,'!')
        create.assert_awaited_once()

    async def test_server_switch_requires_fresh_admin_permission_and_persists(self):
        guild = NS(id=1,owner_id=99,fetch_member=AsyncMock(return_value=NS(guild_permissions=NS(administrator=False))))
        ctx = NS(guild=guild,author=NS(id=2),interaction=None,send=AsyncMock())
        await self.service.configure.callback(self.service,ctx,False)
        self.assertTrue(self.service.store.enabled(1,True))
        guild.fetch_member.return_value.guild_permissions.administrator = True
        await self.service.configure.callback(self.service,ctx,False)
        self.assertFalse(AmbientStore(self.service.store.path).enabled(1,True))
        await self.seed()
        await self.service.observe(self.message(3),9,'!')
        self.chat.generate.assert_not_awaited()


class AmbientStoreTests(unittest.TestCase):
    def test_message_entry_routes_unaddressed_chat_and_preserves_direct_conversation(self):
        script = '''
import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import bot.main as m
from bot.reply_context import ReplyContext

async def run():
    user = NS(id=9,mention='<@9>')
    m.bot._connection.user = user
    actor = NS(id=1,bot=False,display_name='A',name='A',global_name=None)
    def message(direct):
        return NS(id=1,author=actor,guild=NS(id=1),channel=NS(id=10),
            content='<@9> 你好呀' if direct else '今天晚饭真好吃哈哈',
            mentions=[user] if direct else [],attachments=[],reply=AsyncMock())
    with patch.object(m.afk_store,'clear_afk',return_value=False), \
         patch.object(m,'read_reply_context',new=AsyncMock(return_value=ReplyContext())), \
         patch.object(m.ambient,'observe',new=AsyncMock()) as observe, \
         patch.object(m.ambient,'note_direct') as direct, \
         patch.object(m.conversations,'reply',new=AsyncMock(return_value='你好！')) as reply, \
         patch.object(m,'send_math_reply',new=AsyncMock()), \
         patch.object(m.bot,'process_commands',new=AsyncMock()):
        await m.on_message(message(False))
        observe.assert_awaited_once()
        reply.assert_not_awaited()
        await m.on_message(message(True))
        observe.assert_awaited_once()
        reply.assert_awaited_once()
        assert direct.called

asyncio.run(run())
'''
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable,'-c',script],
                cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,
                encoding='utf-8',timeout=20,env={**os.environ,'DISCORD_TOKEN':'test-only',
                    'KLEE_DATA_DIR':directory,'PYTHONIOENCODING':'utf-8'})
        self.assertEqual(result.returncode,0,result.stderr)

    def test_thirty_six_attempts_then_stop_until_next_utc_day(self):
        with tempfile.TemporaryDirectory() as directory:
            store = AmbientStore(Path(directory)/'ambient.db')
            now = (1800000000//86400)*86400+60
            for index in range(36):
                self.assertTrue(store.reserve(1,10,index,now+index*601,
                    cooldown=600,guild_limit=36,global_limit=36))
            restarted = AmbientStore(store.path)
            self.assertFalse(restarted.reserve(1,10,99,now+36*601,
                cooldown=600,guild_limit=36,global_limit=36))
            self.assertFalse(restarted.reserve(2,20,99,now+36*601,
                cooldown=600,guild_limit=36,global_limit=36))
            self.assertTrue(restarted.reserve(1,10,99,now+86400,
                cooldown=600,guild_limit=36,global_limit=36))

    def test_atomic_global_reservation_and_daily_limit_survive_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            store = AmbientStore(Path(directory)/'ambient.db')
            now = 1800000000.
            def reserve(index):
                return store.reserve(index,index,index,now,cooldown=600,guild_limit=36,global_limit=36)
            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertEqual(sum(pool.map(reserve,range(4))),1)
            restarted = AmbientStore(store.path)
            self.assertFalse(restarted.reserve(5,5,5,now+10,cooldown=600,guild_limit=36,global_limit=36))
            self.assertFalse(restarted.reserve(5,5,5,now+601,cooldown=600,guild_limit=36,global_limit=1))
            self.assertTrue(restarted.reserve(5,5,5,now+86401,cooldown=600,guild_limit=36,global_limit=1))
