import asyncio
import io
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

import chess
import chess.pgn
import discord
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from bot.board.activity import Activity
from bot.board.cog import ChessCog
from bot.board.engine import choose_move
from bot.board.game import INVITE_SECONDS, Game, GameError
from bot.board.panel import ChessItem, actions, destinations, panel, render
from bot.board.store import Store
from bot.help_panel import HelpMenu, categories


def match():
    game = Game.new(99, 10, 50, 11, 22)
    game.act(22, "accept")
    return game


def play(game, line):
    for move in line.split():
        game.act(game.player, "move", move)


class ChessRulesTests(unittest.TestCase):
    def test_invitation_requires_the_intended_opponent(self):
        with self.assertRaises(GameError):
            Game.new(99, 10, 50, 11, 11)
        game = Game.new(99, 10, 50, 11, 22)
        for actor, verb in ((11, "accept"), (11, "move"), (22, "cancel"), (33, "accept")):
            with self.assertRaises(GameError):
                game.act(actor, verb, "e2e4")
        game.act(22, "decline")
        self.assertEqual(game.status, "closed")
        with self.assertRaises(GameError):
            game.act(22, "accept")

    def test_seats_turns_and_invalid_moves(self):
        game = match()
        for actor, move in ((11, "0000"), (11, "e2e5"), (33, "e2e4"), (22, "e2e4"), (0, "e2e4")):
            with self.assertRaises(GameError):
                game.act(actor, "move", move)
        self.assertFalse(game.moves)
        self.assertFalse(game.state(22)["legal"])
        self.assertFalse(game.state(22)["white"])
        game.act(11, "move", "e2e4")
        for actor, verb in ((11, "move"), (22, "hint"), (22, "undo")):
            with self.assertRaises(GameError):
                game.act(actor, verb, "e7e5")
        self.assertEqual(game.moves, ["e2e4"])

    def test_mate_and_pgn_roundtrip(self):
        game = match()
        play(game, "f2f3 e7e5 g2g4 d8h4")
        self.assertEqual((game.result, game.reason), ("0-1", "将死"))
        self.assertEqual(game.history()[-1], "Qh4#")
        record = chess.pgn.read_game(io.StringIO(game.pgn()))
        self.assertEqual(record.headers["Result"], "0-1")
        self.assertEqual(record.end().board().fen(), game.board.fen())
        with self.assertRaises(GameError):
            game.act(11, "move", "e2e4")

    def test_castling_and_en_passant(self):
        game = match()
        play(game, "e2e4 e7e5 g1f3 b8c6 f1b5 a7a6 e1g1")
        self.assertEqual(game.board.piece_at(chess.F1).piece_type, chess.ROOK)
        game = match()
        play(game, "e2e4 a7a6 e4e5 d7d5 e5d6")
        self.assertIsNone(game.board.piece_at(chess.D5))
        self.assertEqual(game.history()[-1], "exd6")

    def test_repetition_claim_only_after_third_position(self):
        game = match()
        shuffle = "g1f3 g8f6 f3g1 f6g8"
        play(game, shuffle)
        play(game, "g1f3 g8f6 f3g1")
        self.assertEqual(game.status, "playing")
        play(game, "f6g8")
        self.assertEqual(game.result, "1/2-1/2")

    def test_offer_withdraw_move_and_accept_draw(self):
        game = match()
        game.act(11, "draw")
        self.assertEqual(game.state(22)["draw"], "theirs")
        game.act(11, "draw")
        self.assertEqual(game.draw_by, 0)
        game.act(22, "draw")
        play(game, "e2e4")
        self.assertEqual(game.draw_by, 0)
        game.act(11, "draw")
        game.act(22, "draw")
        self.assertEqual(game.reason, "双方同意和棋")

    @patch.dict(os.environ, {"KLEE_STOCKFISH": "/missing/chess/engine"})
    def test_play_without_an_installed_engine(self):
        with self.assertLogs("bot.board.engine", level="WARNING"):
            for level in ("轻松", "标准", "挑战"):
                game = Game.new(99, 10, 50, 11, level=level)
                position = game.board.fen()
                hint = game.act(11, "hint")
                self.assertIn(chess.Move.from_uci(hint), game.board.legal_moves)
                self.assertEqual(game.board.fen(), position)
                game.act(11, "move", "e2e4")
                self.assertEqual(len(game.moves), 2)
                self.assertEqual(game.player, 11)
                game.act(11, "undo")
                self.assertEqual(game.board.fen(), position)
                self.assertFalse(game.moves)

    @patch.dict(os.environ, {"KLEE_STOCKFISH": "stockfish"})
    @patch("chess.engine.SimpleEngine.popen_uci")
    def test_engine_skill_and_move_validation(self, start):
        engine = start.return_value.__enter__.return_value
        engine.options = {"Skill Level": object()}
        engine.play.return_value = NS(move=chess.Move.from_uci("e2e4"))
        self.assertEqual(choose_move(chess.Board(), "标准").uci(), "e2e4")
        engine.configure.assert_called_once_with({"Skill Level": 6})
        engine.play.return_value = NS(move=chess.Move.from_uci("e2e5"))
        self.assertIn(choose_move(chess.Board(), "挑战"), chess.Board().legal_moves)

    def test_undo_after_white_mate_is_a_single_ply(self):
        game = Game.new(99, 10, 50, 11)
        game.moves = ["e2e4", "e7e5", "f1c4", "b8c6", "d1h5", "g8f6"]
        play(game, "h5f7")
        self.assertEqual(game.result, "1-0")
        game.act(11, "undo")
        self.assertEqual(len(game.moves), 6)
        self.assertEqual(game.result, "*")
        self.assertEqual(game.player, 11)


class ChessIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.message = NS(id=777, edit=AsyncMock())
        self.channel = NS(
            id=50,
            send=AsyncMock(return_value=self.message),
            get_partial_message=lambda _: self.message,
            permissions_for=lambda _: NS(view_channel=True),
        )
        self.bot = NS(application_id=42, user=NS(id=1000), get_channel=lambda _: self.channel)
        self.cog = ChessCog(self.bot, self.path)
        self.store = self.cog.store

    def interaction(self, uid, private=False):
        return NS(
            id=99,
            channel_id=50,
            channel=self.channel,
            user=NS(id=uid),
            guild_id=10,
            response=NS(defer=AsyncMock(), launch_activity=AsyncMock()),
            app_permissions=NS(embed_links=True, attach_files=True),
            message=NS(flags=NS(ephemeral=private)),
            edit_original_response=AsyncMock(),
        )

    def test_save_restart_and_stale_snapshot(self):
        game = self.store.save(match())
        old = self.store.get(game.id)
        play(game, "e2e4")
        self.store.save(game)
        with self.assertRaises(GameError):
            self.store.save(old)
        other = Store(self.path)
        self.assertEqual(other.active(50, 22).board.fen(), game.board.fen())
        self.assertIsNone(other.active(51, 22))
        game.act(22, "resign")
        self.store.save(game)
        self.assertIsNone(other.active(50, 11))

    def test_invitation_cannot_lock_another_player(self):
        invitation = self.store.save(Game.new(99, 10, 50, 11, 22))
        self.assertIsNone(self.store.active(50, 22))
        self.store.save(Game.new(98, 10, 50, 22))
        invitation.act(22, "accept")
        with self.assertRaises(GameError):
            self.store.save(invitation)
        with patch("time.time", return_value=time.time() + INVITE_SECONDS + 1):
            self.assertIsNone(self.store.active(50, 11))
            with self.assertRaises(GameError):
                self.store.get(99).act(22, "accept")

    async def test_component_flow_and_private_prompt(self):
        start = self.interaction(11)
        await self.cog.start_game(start, NS(id=22, bot=False, mention="<@22>"), "轻松")
        self.channel.send.assert_awaited_once()
        self.assertEqual(self.channel.send.call_args.kwargs["allowed_mentions"].users[0].id, 22)
        self.assertIsInstance(self.channel.send.call_args.kwargs["view"].children[0], ChessItem)
        await self.cog.handle(self.interaction(22), 99, 1, "accept", "")
        count = self.message.edit.await_count
        pick = self.interaction(11)
        await self.cog.handle(pick, 99, 2, "select", "e2")
        prompt = pick.edit_original_response.call_args.kwargs
        self.assertEqual(self.message.edit.await_count, count)
        self.assertEqual([btn.item.label for btn in prompt["view"].children], ["e3", "e4"])
        self.assertEqual(prompt["attachments"][0].filename, "board.png")
        move = self.interaction(11, True)
        await self.cog.handle(move, 99, 2, "playe2e4", "")
        move.response.defer.assert_awaited_once_with(thinking=False, ephemeral=True)
        self.assertEqual(self.store.get(99).moves, ["e2e4"])
        self.assertIsNone(move.edit_original_response.call_args.kwargs["view"])
        self.assertEqual(self.message.edit.await_count, count + 1)
        await self.cog.start_game(self.interaction(22), None, "标准")
        self.channel.send.assert_awaited_once()
        self.assertEqual(self.store.get(99).moves, ["e2e4"])

    async def test_duplicate_move_and_foreign_channel(self):
        self.store.save(match())
        with self.assertRaises(GameError):
            await self.cog.apply(99, 51, 11, 1, "move", "e2e4")
        outcomes = await asyncio.gather(
            *(self.cog.apply(99, 50, 11, 1, "move", m) for m in ("e2e4", "d2d4")), return_exceptions=True
        )
        self.assertEqual(sum(isinstance(s, GameError) for s in outcomes), 1)
        self.assertEqual(len(self.store.get(99).moves), 1)

    async def test_deleted_panel_is_recreated_without_ping(self):
        game = self.store.save(match())
        self.message.edit.side_effect = discord.NotFound(NS(status=404, reason="gone"), "gone")
        await self.cog.publish(game)
        self.assertEqual(self.store.get(99).message, 777)
        self.assertEqual(self.channel.send.call_args.kwargs["allowed_mentions"].users, False)

    def test_human_promotion_buttons_and_component_limits(self):
        game = match()
        play(game, "a2a4 h7h5 a4a5 h5h4 a5a6 h4h3 a6b7 h3g2")
        options = destinations(game, "b7")
        self.assertEqual(len(options.children), 8)
        self.assertTrue(all(len(row["components"]) <= 5 for row in options.to_components()))
        with self.assertRaises(GameError):
            play(game, "b7a8")
        play(game, "b7a8n")
        self.assertEqual(game.board.piece_at(chess.A8).piece_type, chess.KNIGHT)
        self.assertNotIn("悔棋", [getattr(item.item, "label", "") for item in actions(game).children])

    def test_queen_destinations_and_card_shapes(self):
        game = match()
        game.board = chess.Board("7k/8/8/8/3Q4/8/8/1K6 w - - 0 1")
        options = destinations(game, "d4").to_components()
        self.assertEqual(len(options), 2)
        self.assertTrue(all(len(row["components"][0]["options"]) <= 25 for row in options))
        game = Game.new(99, 10, 50, 11)
        game.moves = ["e2e4", "e7e5"]
        card, files, view = panel(game, True)
        self.assertTrue(all(len(row["components"]) <= 5 for row in view.to_components()))
        self.assertEqual(card.image.url, "attachment://board.png")
        self.assertEqual(Image.open(files[0].fp).format, "PNG")
        self.assertNotEqual(render(game), render(game, "g1", flip=True))

    def test_help_menu_is_bounded_and_custom_text_falls_back(self):
        text = (Path(__file__).resolve().parents[1] / "help.txt").read_text(encoding="utf8")
        topics = categories(text)
        self.assertTrue(topics)
        self.assertEqual(categories("custom help"), [])
        menu = HelpMenu(topics)
        self.assertIn("国象", menu.card().description)
        for i in range(len(topics)):
            self.assertLess(len(menu.card(str(i)).description), 4096)

    async def test_native_mode_needs_no_web_credentials(self):
        with patch.dict(os.environ, {"KLEE_CHESS_ACTIVITY": "0"}):
            await self.cog.on_ready()
        self.assertIsNone(self.cog.activity)
        await self.cog.start_game(self.interaction(11), None, "轻松")
        self.assertEqual(self.store.get(99).level, "轻松")
        buttons = self.channel.send.call_args.kwargs["view"].children
        self.assertFalse(any(btn.custom_id.endswith(":open") for btn in buttons))

    async def test_http_session_is_bound_to_a_discord_seat(self):
        self.store.save(match())
        service = Activity(self.cog, self.path)
        service.identify = AsyncMock(side_effect=[(33, "anon"), (22, "black"), (11, "white")])
        async with TestClient(TestServer(service.app)) as client:
            self.assertEqual((await client.get("/")).status, 200)
            self.assertEqual((await client.get("/.env")).status, 404)
            self.assertEqual((await client.get("/api/state")).status, 401)
            self.assertEqual((await client.get("/game.js")).status, 200)
            self.assertEqual(await (await client.get("/api/config")).json(), {"clientId": "42"})
            data = {"channel": "50", "actor": 11, "code": "test"}
            self.assertEqual((await client.post("/api/session", json=data)).status, 403)

            async def login():
                auth = await client.post("/api/session", json=data)
                self.assertEqual(auth.headers["Cache-Control"], "no-store")
                return {"X-Chess-Session": (await auth.json())["session"]}

            black, white = await login(), await login()
            query = {"revision": 1, "action": "move", "actor": 11, "move": "e2e4"}

            async def send(headers, command):
                return await client.post("/api/action", json=command, headers=headers)

            self.assertEqual((await send(black, query)).status, 409)
            self.assertEqual((await send(white, dict(query, action="hint"))).status, 409)
            self.assertEqual((await send(white, query)).status, 200)
            self.assertEqual((await send(white, query)).status, 409)
            state = await (await client.get("/api/state", headers=black)).json()
            self.assertFalse(state["white"])
            self.assertEqual(state["last"], "e2e4")
            self.assertIn("e7e5", state["legal"])
            self.assertEqual(
                await (await client.get("/api/state?after=2", headers=black)).json(), {"unchanged": True}
            )
            self.assertEqual((await send(black, dict(query, action="accept"))).status, 400)
            from dataclasses import replace

            key = black["X-Chess-Session"]
            service.sessions[key] = replace(service.sessions[key], expires=0)
            self.assertEqual((await client.get("/api/state", headers=black)).status, 401)
