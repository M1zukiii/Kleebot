"""Translate a private web seat into the same operations as native chess controls."""

import asyncio
import re

from .game import GameError


class ChessAdapter:
    kind = "chess"

    def __init__(self, cog):
        self.cog = cog

    async def snapshot(self, seat, after):
        game = self.cog.load(seat.game, seat.channel, seat.actor)
        if game.revision == after:
            return None
        return await asyncio.to_thread(game.state, seat.actor)

    async def execute(self, seat, revision, data):
        verb, move = data.get("action"), data.get("move", "")
        if (
            verb not in ("move", "hint", "resign", "draw", "undo")
            or not isinstance(move, str)
            or (verb == "move" and not re.fullmatch("[a-h][1-8][a-h][1-8][qrbn]?", move))
            or (verb != "move" and move)
        ):
            raise ValueError("invalid chess operation")
        try:
            _, note = await self.cog.apply(seat.game, seat.channel, seat.actor, revision, verb, move)
        except GameError as exc:
            raise ValueError("invalid action or stale position") from exc
        return {"hint": note} if verb == "hint" else {}
