import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import discord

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

    def activity_click(self, actor=111):
        return NS(
            user=NS(id=actor),
            channel_id=55,
            message=NS(flags=NS(ephemeral=False)),
            response=NS(
                defer=AsyncMock(),
                launch_activity=AsyncMock(),
                send_message=AsyncMock(),
                is_done=lambda: False,
            ),
            edit_original_response=AsyncMock(),
        )

    async def test_activity_launch_and_website_fallback(self):
        click = self.activity_click()
        await self.cog.lobby.callback(self.cog, click)
        click.response.launch_activity.assert_not_awaited()
        self.assertEqual(click.response.send_message.call_args.kwargs["view"].children[0].url, HOME)
        self.cog.bot.application = NS(flags=NS(embedded=True))
        click = self.activity_click()
        await self.cog.lobby.callback(self.cog, click)
        click.response.launch_activity.assert_awaited_once()
        click.response.defer.assert_not_awaited()
        click.response.send_message.assert_not_awaited()
        click.response.launch_activity.side_effect = discord.HTTPException(
            NS(status=403, reason="Denied"), "Denied"
        )
        await self.cog.lobby.callback(self.cog, click)
        self.assertTrue(click.response.send_message.call_args.kwargs["ephemeral"])
        self.assertEqual(click.response.send_message.call_args.kwargs["view"].children[0].url, HOME)
        with patch.dict("os.environ", KLEE_CHESS_ACTIVITY="1"):
            self.assertFalse(self.cog.hosted_enabled)
        self.arcade._send.assert_not_awaited()

    async def test_only_owner_sees_portal_shortcuts_in_private_lobby(self):
        self.cog.bot.application = NS(flags=NS(embedded=False), owner=NS(id=111))
        with patch.dict("os.environ", KLEE_OWNER_IDS=""):
            for actor, count in ((111, 3), (222, 1)):
                click = self.activity_click(actor)
                await self.cog.lobby.callback(self.cog, click)
                message = click.response.send_message.call_args.kwargs
                self.assertTrue(message["ephemeral"])
                self.assertEqual(len(message["view"].children), count)
                if actor == 111:
                    self.assertTrue(message["view"].children[1].url.endswith("/33/embedded/url-mappings"))
                    self.assertTrue(message["view"].children[2].url.endswith("/33/embedded/settings"))

    async def test_activity_only_issues_private_code_to_player(self):
        self.cog.bot.application = NS(flags=NS(embedded=True))
        buttons = actions(self.game, hosted=self.cog.hosted_enabled).to_components()
        self.assertIn(":mini", str(buttons))
        self.assertNotIn("https://", str(buttons))
        guest = self.activity_click(333)
        await self.cog.handle(guest, 214, 1, "mini", "")
        self.arcade._send.assert_not_awaited()
        code = "123456789abcdef0"
        self.arcade._send.return_value["code"] = code
        click = self.activity_click()
        await self.cog.handle(click, 214, 1, "mini", "")
        click.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
        output = click.edit_original_response.call_args.kwargs
        seat, body = self.arcade._send.await_args_list[0].args
        self.assertIs(body["activity"], True)
        self.assertNotIn(code, str(body))
        self.assertIn(code, output["content"])
        buttons = [x for row in output["view"].to_components() for x in row["components"]]
        self.assertEqual(buttons[0]["url"], "https://discord.com/activities/33?custom_id=klee-" + code)
        self.assertNotIn(seat.key, str(output))
        self.assertEqual(buttons[2]["url"], seat.url("chess"))
        self.assertTrue(buttons[1]["custom_id"].endswith(":launch"))
        launch = self.activity_click()
        await self.cog.handle(launch, 214, 0, "launch", "")
        launch.response.launch_activity.assert_awaited_once()
        launch.response.defer.assert_not_awaited()
        await self.cog.handle(guest, 214, 1, "launch", "")
        guest.response.launch_activity.assert_not_awaited()
        self.cog.publish.assert_not_awaited()

    async def test_bad_activity_codes_cannot_become_links(self):
        for invalid in [None, "", 33, "a" * 64, "1234567890&x=foo"]:
            self.arcade._send.return_value["code"] = invalid
            with self.assertRaises(ArcadeError):
                await self.arcade.open_activity(214, 55, 111)
            self.assertFalse(self.arcade.tasks)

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
        for local, hosted in [(True, False), (False, True)]:
            for row in actions(bot, local, hosted).to_components():
                self.assertLessEqual(len(row["components"]), 5)
        with patch("bot.board.panel.ENABLED", False):
            self.assertNotIn(":web", str(actions(bot).to_components()))
