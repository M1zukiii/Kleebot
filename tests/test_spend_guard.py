import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from bot.chat_model import ChatConfig, ChatModel
from bot.budget_controls import BudgetControls
from bot.model_budget import BasicModeError, ModelBudget
from bot.model_controls import ModelSelection
from bot.spend_guard import SpendGuard


class SpendTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'KLEE_DATA_DIR': self.tmp.name,
            'KLEE_AI_DAILY_USD':'1.5', 'KLEE_AI_TOTAL_USD':'60',
            'KLEE_AI_INPUT_USD_PER_MILLION':'2', 'KLEE_AI_OUTPUT_USD_PER_MILLION':'10',
            'KLEE_AI_SEARCH_USD':'.01'}, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_concurrent_reservations_are_atomic_and_survive_restart(self):
        guard = SpendGuard.from_env()
        guard.daily = .09
        def reserve(_):
            try:
                return guard.reserve({'max_output_tokens':8192})
            except BasicModeError:
                return None
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(reserve, range(4)))
        self.assertEqual(sum(value is not None for value in results), 1)
        restarted = SpendGuard.from_env()
        restarted.daily = .09
        with self.assertRaises(BasicModeError):
            restarted.reserve({'max_output_tokens':8192})

    def test_actual_usage_settles_and_missing_usage_keeps_reserve(self):
        guard = SpendGuard.from_env()
        reservation = guard.reserve({'max_output_tokens':3200})
        before = guard.summary()
        guard.settle(reservation, NS())
        self.assertEqual(before, guard.summary())
        guard.settle(reservation, NS(usage=NS(input_tokens=4000, output_tokens=1000)))
        self.assertIn('$0.018/', guard.summary())

    def test_daily_reset_does_not_reset_total_or_owner_pause(self):
        guard = SpendGuard.from_env()
        reservation = guard.reserve({'max_output_tokens':3200})
        with guard.connect() as db:
            db.execute("UPDATE spend_reservations SET day='2000-01-01',usd=59.99 WHERE id=?", (reservation,))
        with self.assertRaises(BasicModeError):
            guard.reserve({'max_output_tokens':3200})
        self.assertIn('今日 UTC $0.000/', guard.summary())
        budget = ModelBudget()
        budget.set_basic(False)
        with self.assertRaises(BasicModeError):
            guard.reserve({'max_output_tokens':3200})

    def test_input_output_and_config_reject_invalid_values(self):
        guard = SpendGuard.from_env()
        for payload in ({'input':'x'*96001}, {'max_output_tokens':8193}):
            with self.assertRaises(BasicModeError):
                guard.reserve(payload)
        for value in ('NaN', '-1', '0', 'inf'):
            with patch.dict(os.environ, {'KLEE_AI_TOTAL_USD':value}):
                with self.assertRaises(ValueError):
                    SpendGuard.from_env()

    def test_manual_daily_reset_keeps_lifetime_cost_and_late_settlement(self):
        guard = SpendGuard.from_env()
        guard.daily = .09
        request = {'max_output_tokens': 8192}
        first = guard.reserve(request)
        with self.assertRaisesRegex(BasicModeError, '今日 AI 预算'):
            guard.reserve(request)
        self.assertTrue(guard.reset_daily(100))
        guard.reserve(request)
        guard.settle(first, NS(usage=NS(input_tokens=0, output_tokens=1000)))
        restarted = SpendGuard.from_env()
        restarted.daily = .09
        self.assertFalse(restarted.reset_daily(100))
        with self.assertRaisesRegex(BasicModeError, '今日 AI 预算'):
            restarted.reserve(request)
        self.assertIn('今日 UTC 合计 $0.094；重置后已用 $0.084/', restarted.summary())
        restarted.total = .10
        self.assertTrue(restarted.reset_daily(101))
        with self.assertRaisesRegex(BasicModeError, '累计 AI 预算'):
            restarted.reserve(request)

    async def test_only_configured_owner_can_reset_daily_allowance(self):
        guard = SpendGuard.from_env()
        guard.reserve({'max_output_tokens': 3200})
        before = guard.summary()
        cog = BudgetControls(ModelBudget(), guard)
        ctx = NS(author=NS(id=8), interaction=NS(id=100), send=AsyncMock())
        with patch.dict(os.environ, {'KLEE_OWNER_IDS': '7'}):
            await cog.reset_daily.callback(cog, ctx)
            self.assertEqual(before, guard.summary())
            ctx.author.id = 7
            await cog.reset_daily.callback(cog, ctx)
            self.assertIn('重置后已用 $0.000/', guard.summary())
            self.assertTrue(ctx.send.await_args.kwargs['ephemeral'])

    async def test_failed_call_keeps_reservation_and_blocked_call_never_reaches_api(self):
        chat = ChatModel(ChatConfig('openai','fake','gpt-6.2-sol',None,60))
        chat.spend.daily = .05
        create = AsyncMock(side_effect=TimeoutError())
        chat._client = NS(responses=NS(create=create))
        with self.assertRaises(TimeoutError):
            await chat.response(model=chat.config.model,input='hi',max_output_tokens=3200)
        with self.assertRaises(BasicModeError):
            await chat.response(model=chat.config.model,input='hi',max_output_tokens=3200)
        create.assert_awaited_once()

    async def test_sol_switch_uses_low_reasoning_shared_budget_and_no_secret_in_state(self):
        chat = ChatModel(ChatConfig('openai','fake-secret','gpt-6-luna',None,60))
        service = ModelSelection(chat, self.tmp.name)
        create = AsyncMock(return_value=NS(status='completed',output_text='OK',
            usage=NS(input_tokens=20,output_tokens=30)))
        with patch.object(ChatModel, '_get_client', return_value=NS(responses=NS(create=create))):
            await service.select('sol')
        self.assertEqual(chat.config.model, 'gpt-6.2-sol')
        self.assertEqual(create.await_args.kwargs['reasoning'], {'effort':'low'})
        self.assertNotIn('fake-secret', service.path.read_text())
        self.assertIs(chat.snapshot().spend, chat.spend)
        self.assertIn('$0.000/', chat.spend.summary())

    def test_dedicated_credentials_and_deepseek_base_are_respected(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY':'image','OPENAI_CHAT_API_KEY':'chat',
                'OPENAI_CHAT_BASE_URL':'https://chat.example/v1'}):
            config = ChatConfig.from_env()
            self.assertEqual((config.api_key, config.base_url), ('chat','https://chat.example/v1'))
        with patch.dict(os.environ, {'CHAT_PROVIDER':'deepseek','DEEPSEEK_BASE_URL':'https://ds.example/v1'}):
            self.assertEqual(ChatConfig.from_env().base_url, 'https://ds.example/v1')
