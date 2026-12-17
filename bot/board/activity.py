"""Optional same-origin Discord Activity. No listener is opened in native mode."""

import asyncio
import json
import os
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass

import aiohttp
from aiohttp import web

from .game import GameError
from .panel import FRONTEND


@dataclass(frozen=True)
class Seat:
    actor: int
    channel: int
    game_id: int
    expires: float


def failure(message, status=400):
    return web.json_response({"error": message}, status=status)


@web.middleware
async def api_errors(request, handler):
    try:
        response = await handler(request)
    except GameError as exc:
        response = failure(str(exc), 409)
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


async def body(request):
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        data = await request.json()
    except (UnicodeError, ValueError):
        raise web.HTTPBadRequest() from None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest()
    return data


class Activity:
    def __init__(self, cog, directory):
        self.cog = cog
        self.app_id = str(cog.bot.application_id)
        self.secret = os.environ.get("KLEE_CHESS_CLIENT_SECRET")
        self.sdk = directory / "chess-sdk.js"
        if not self.sdk.is_file():
            self.sdk = FRONTEND / "sdk.js"
        self.sessions = OrderedDict()
        self.logins = asyncio.Semaphore(4)
        self.app = web.Application(middlewares=[api_errors], client_max_size=4096)
        self.app.add_routes(
            [
                web.get("/api/config", self.config),
                web.post("/api/session", self.login),
                web.get("/api/state", self.state),
                web.post("/api/action", self.action),
                web.get("/", self.asset),
                web.get(r"/{asset:game\.js|sdk\.js|pieces\.png|style\.css}", self.asset),
            ]
        )
        self.runner = web.AppRunner(self.app, access_log=None)

    async def start(self):
        if not self.secret or not self.sdk.is_file() or not self.app_id.isdigit():
            raise RuntimeError("Missing Discord Activity configuration")
        host = os.getenv("KLEE_CHESS_HOST") or "127.0.0.1"
        port = int(os.getenv("KLEE_CHESS_PORT") or "8787")
        await self.runner.setup()
        try:
            await web.TCPSite(self.runner, host, port).start()
        except Exception:
            await self.close()
            raise

    async def close(self):
        await self.runner.cleanup()
        self.sessions.clear()

    async def asset(self, request):
        name = request.match_info.get("asset", "index.html")
        return web.FileResponse(self.sdk if name == "sdk.js" else FRONTEND / name)

    async def config(self, request):
        return web.json_response({"clientId": self.app_id})

    async def identify(self, code):
        # Resolve the OAuth code on the bot. Never accept a player ID from the browser.
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as http:
            async with http.post(
                "https://discord.com/api/oauth2/token",
                data={
                    "client_id": self.app_id,
                    "client_secret": self.secret,
                    "grant_type": "authorization_code",
                    "code": code,
                },
            ) as res:
                res.raise_for_status()
                token = (await res.json())["access_token"]
            async with http.get(
                "https://discord.com/api/v10/users/@me", headers={"Authorization": f"Bearer {token}"}
            ) as res:
                res.raise_for_status()
                return int((await res.json())["id"]), token

    async def login(self, request):
        data = await body(request)
        code, channel = data.get("code"), data.get("channel")
        if (
            not isinstance(channel, str)
            or not channel.isascii()
            or not channel.isdigit()
            or len(channel) > 19
            or int(channel) >= 2**63
            or not isinstance(code, str)
            or not 0 < len(code) <= 512
        ):
            return failure("请从 Discord 对局所在的频道打开棋盘。")
        if self.logins.locked():
            return failure("稍等一下，再连接棋盘。", 429)
        try:
            async with self.logins:
                actor, access = await self.identify(code)
        except (TimeoutError, aiohttp.ClientError, KeyError, ValueError, TypeError):
            return failure("Discord 授权失败，请重新打开棋盘。", 401)
        game = self.cog.store.active(int(channel), actor)
        if not game or game.status != "playing":
            return failure("请在本频道用 /国象 开局或先接受邀请，再打开棋盘。", 403)
        now = time.monotonic()
        while self.sessions and (
            len(self.sessions) >= 2048 or next(iter(self.sessions.values())).expires <= now
        ):
            self.sessions.popitem(last=False)
        session = secrets.token_urlsafe(32)
        self.sessions[session] = Seat(actor, game.channel, game.id, now + 7200)
        return web.json_response({"session": session, "access": access})

    def seat(self, request):
        seat = self.sessions.get(request.headers.get("X-Chess-Session"))
        if not seat or seat.expires <= time.monotonic():
            raise web.HTTPUnauthorized(
                text=json.dumps({"error": "请重新打开棋盘以继续。"}), content_type="application/json"
            )
        return seat

    async def state(self, request):
        seat = self.seat(request)
        game = self.cog.load(seat.game_id, seat.channel, seat.actor)
        if request.query.get("after") == str(game.revision):
            return web.json_response({"unchanged": True})
        return web.json_response(await asyncio.to_thread(game.state, seat.actor))

    async def action(self, request):
        seat = self.seat(request)
        data = await body(request)
        verb, revision, move = data.get("action"), data.get("revision"), data.get("move", "")
        if (
            verb not in ("move", "hint", "undo", "resign", "draw")
            or type(revision) is not int
            or not isinstance(move, str)
            or len(move) > 5
        ):
            return failure("请重新选择操作。")
        game, note = await self.cog.apply(seat.game_id, seat.channel, seat.actor, revision, verb, move)
        result = await asyncio.to_thread(game.state, seat.actor)
        if verb == "hint":
            result["hint"] = note
        return web.json_response(result)
