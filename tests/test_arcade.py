import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from bot.arcade import HOME, Arcade, ArcadeError, Seat
from bot.board.cog import ChessCog
from bot.board.game import Game, GameError
from bot.board.panel import actions
from bot.board.web import ChessAdapter


class WebGamesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.cog = ChessCog(NS(application_id=33), self.path)
        self.cog.publish = AsyncMock()
        self.arcade = self.cog.arcade
        self.addAsyncCleanup(self.arcade.close)
        game = Game.new(214, 33, 55, 111, 222)
        game.act(222, "accept")
        self.game = self.cog.store.save(game)
        self.arcade._send = AsyncMock(return_value={"idle": 0, "version": 1, "pending": None})

    async def test_only_one_ephemeral_link_per_authorized_seat(self):
        def click(actor):
            return NS(
                user=NS(id=actor),
                channel_id=55,
                message=NS(flags=NS(ephemeral=False)),
                response=NS(defer=AsyncMock()),
                edit_original_response=AsyncMock(),
            )

        guest = click(333)
        await self.cog.handle(guest, 214, 1, "web", "")
        self.arcade._send.assert_not_awaited()
        seats = []
        for actor in (111, 222):
            interaction = click(actor)
            await self.cog.handle(interaction, 214, 1, "web", "")
            interaction.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
            link = interaction.edit_original_response.call_args.kwargs["view"].children[0].url
            self.assertTrue(link.startswith(HOME + "/#play/chess/"))
            self.assertEqual(len(link.split("/")[-1]), 64)
            seats.append(link)
        self.assertNotEqual(*seats)
        self.cog.publish.assert_not_awaited()
        for call in self.arcade._send.await_args_list:
            seat, body = call.args
            self.assertNotIn(seat.key, seat.url("chess"))
            self.assertNotIn(seat.key, repr(seat))
            self.assertNotIn("111", json.dumps(body))
            self.assertNotIn("222", json.dumps(body))

    async def test_no_contact_until_click_and_native_fallback(self):
        await self.cog.on_ready()
        self.arcade._send.assert_not_awaited()
        with patch("bot.arcade.ENABLED", False), self.assertRaises(ArcadeError):
            await self.arcade.open(214, 55, 111)
        self.arcade._send.side_effect = TimeoutError
        with self.assertRaises(ArcadeError):
            await self.arcade.open(214, 55, 111)
        self.assertFalse(self.arcade.tasks)
        await self.cog.apply(214, 55, 111, 1, "move", "e2e4")
        self.assertEqual(self.cog.store.get(214).moves, ["e2e4"])

    async def test_server_derives_actor_and_checks_revision(self):
        seat = Seat(214, 55, 111, "f" * 64, int(time.time()) + 60)
        adapter = self.arcade.adapter
        with self.assertRaises(GameError):
            await self.arcade.open(214, 55, 444)
        with self.assertRaises(GameError):
            await self.arcade.open(214, 66, 111)
        for op in ("accept", "hint", "undo", "message"):
            with self.assertRaises(ValueError):
                await adapter.execute(seat, 1, {"action": op})
        action = {"action": "move", "move": "e2e4", "actor": 222}
        await adapter.execute(seat, 1, action)
        with self.assertRaises(ValueError):
            await adapter.execute(seat, 1, action)
        self.assertIsNone(await adapter.snapshot(seat, 2))
        self.assertEqual((await adapter.snapshot(seat, 1))["history"], ["e4"])
        self.assertEqual(self.cog.publish.await_count, 1)

    async def test_restore_active_link_and_isolate_other_player(self):
        url = await self.arcade.open(214, 55, 222)
        await self.arcade.close()
        later = Arcade(self.path, ChessAdapter(self.cog))
        self.addAsyncCleanup(later.close)
        later._send = AsyncMock(return_value={"idle": 0, "version": 1})
        later.restore()
        later.restore()
        await asyncio.sleep(0.05)
        self.assertEqual(len(later.tasks), 1)
        seat, body = later._send.await_args.args
        self.assertEqual(seat.url("chess"), url)
        self.assertFalse(body["snapshot"]["white"])
        self.assertEqual(body["snapshot"]["legal"], [])
        with self.assertRaises(ValueError):
            await later.adapter.execute(seat, 1, {"action": "move", "move": "e2e4"})

    async def test_private_hint_and_component_limits(self):
        bot = self.cog.store.save(Game.new(331, 33, 78, 333))
        seat = Seat(331, 78, 333, "b" * 64, int(time.time()) + 60)
        cmd = {"id": "a" * 32, "revision": 1, "input": {"action": "hint", "move": ""}}
        with patch("bot.board.game.choose_move", return_value=next(iter(bot.board.legal_moves))):
            answer = await self.arcade._handle(seat, cmd)
        self.assertIn(answer["feedback"]["hint"], bot.state(333)["legal"])
        self.cog.publish.assert_not_awaited()
        bot.moves.extend(["e2e4", "e7e5"])
        for row in actions(bot, True).to_components():
            self.assertLessEqual(len(row["components"]), 5)
        with patch("bot.board.panel.ENABLED", False):
            self.assertNotIn(":web", str(actions(bot).to_components()))
