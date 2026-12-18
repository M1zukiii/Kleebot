"""Outbound-only game links. Each Discord player has a separate short-lived mailbox."""

import asyncio
import hashlib
import logging
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import aiohttp

HOME = "https://klee-arcade.m1zukiii.chatgpt.site"
ENABLED = os.getenv("KLEE_WEB_GAMES", "1").lower() not in ("0", "off", "false", "no")
log = logging.getLogger(__name__)


class ArcadeError(Exception):
    """The web client is unavailable. Native game controls can still be used."""


@dataclass(frozen=True)
class Seat:
    game: int
    channel: int
    actor: int
    key: str = field(repr=False)
    expires: int

    def url(self, kind):
        # Only the weaker player capability travels to the browser. Fragments
        # are not part of the URL sent by normal HTTP GETs or link previews.
        ticket = hashlib.sha256(("klee-seat:" + self.key).encode()).hexdigest()
        return f"{HOME}/#play/{kind}/{ticket}"


class GameAdapter(Protocol):
    kind: str

    async def snapshot(self, seat: Seat, after: int) -> dict | None:
        """Return a player-specific snapshot on change. Never include Discord IDs."""
        ...

    async def execute(self, seat: Seat, revision: int, data: dict) -> dict:
        """Recheck this player's rights, validate input, and return private feedback."""
        ...


class Arcade:
    def __init__(self, directory: Path, adapter: GameAdapter):
        self.adapter = adapter
        self.path = directory / "arcade.sqlite3"
        self.tasks: dict[tuple[int, int], asyncio.Task] = {}
        self._http = None
        self._started = False
        self._lock = asyncio.Lock()

    def _db(self):
        return sqlite3.connect(self.path)

    def _init(self):
        with closing(self._db()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS web_seats(
                kind TEXT, game INTEGER, channel INTEGER, actor INTEGER, key TEXT,
                expires INTEGER, PRIMARY KEY(kind,game,actor))""")
            db.execute("DELETE FROM web_seats WHERE expires<=?", (time.time(),))
            return [
                Seat(*row)
                for row in db.execute(
                    "SELECT game,channel,actor,key,expires FROM web_seats WHERE kind=?",
                    (self.adapter.kind,),
                )
            ]

    def restore(self):
        if not ENABLED or self._started:
            return
        self._started = True
        for seat in self._init():
            self._launch(seat, 0)

    def _launch(self, seat, revision):
        pair = (seat.game, seat.actor)
        old = self.tasks.get(pair)
        if old:
            old.cancel()
        self.tasks[pair] = asyncio.create_task(self._run(seat, revision))

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._http:
            await self._http.close()
        self.tasks.clear()
        self._started = False

    async def _send(self, seat, payload):
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=9))
        async with self._http.post(
            HOME + "/api/arcade/host",
            headers={"X-Klee-Key": seat.key},
            json=payload,
            allow_redirects=False,
        ) as response:
            if response.status != 200 or response.content_type != "application/json":
                raise ArcadeError()
            result = await response.json()
        if (
            not isinstance(result, dict)
            or type(result.get("idle")) is not int
            or type(result.get("version")) is not int
        ):
            raise ArcadeError()
        return result

    async def open(self, game, channel, actor) -> str:
        link, _ = await self._issue(game, channel, actor, activity=False)
        return link

    async def open_activity(self, game, channel, actor) -> tuple[str, str]:
        """Issue one web fallback and a single-use Discord launch code for the same seat."""
        return await self._issue(game, channel, actor, activity=True)

    async def _issue(self, game, channel, actor, *, activity) -> tuple[str, str]:
        if not ENABLED:
            raise ArcadeError()
        self.restore()
        async with self._lock:
            seat = Seat(game, channel, actor, secrets.token_hex(32), int(time.time()) + 7200)
            view = await self.adapter.snapshot(seat, 0)
            payload = {"game": self.adapter.kind, "snapshot": view}
            if activity:
                payload["activity"] = True
            try:
                result = await self._send(seat, payload)
                code = result.get("code") if activity else ""
                if activity and (not isinstance(code, str) or not re.fullmatch("[a-f0-9]{16}", code)):
                    raise ArcadeError()
            except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
                raise ArcadeError() from exc
            with closing(self._db()) as db, db:
                db.execute(
                    "INSERT OR REPLACE INTO web_seats VALUES (?,?,?,?,?,?)",
                    (self.adapter.kind, game, channel, actor, seat.key, seat.expires),
                )
            self._launch(seat, view["revision"])
            return seat.url(self.adapter.kind), code

    async def _handle(self, seat, cmd):
        if (
            not isinstance(cmd, dict)
            or not isinstance(cmd.get("id"), str)
            or not re.fullmatch("[0-9a-f]{32}", cmd["id"])
            or type(cmd.get("revision")) is not int
            or not isinstance(cmd.get("input"), dict)
        ):
            raise ArcadeError()
        try:
            feedback = await self.adapter.execute(seat, cmd["revision"], cmd["input"])
        except ValueError:
            return {"id": cmd["id"], "accepted": False, "feedback": {}}
        return {"id": cmd["id"], "accepted": True, "feedback": feedback}

    async def _run(self, seat, revision):
        pair = (seat.game, seat.actor)
        reply = None
        delay = 1
        try:
            while time.time() < seat.expires:
                try:
                    payload = {"game": self.adapter.kind}
                    view = await self.adapter.snapshot(seat, revision)
                    if view:
                        payload["snapshot"] = view
                    if reply:
                        payload["reply"] = reply
                    result = await self._send(seat, payload)
                    # A freshly issued link supersedes the old one. Never dispatch
                    # queued input after a seat has expired or been replaced.
                    if self.tasks.get(pair) is not asyncio.current_task() or time.time() >= seat.expires:
                        break
                    if result["idle"] >= 300:
                        break
                    revision = result["version"]
                    reply = None
                    delay = 1
                    if result.get("pending"):
                        reply = await self._handle(seat, result["pending"])
                        continue
                    await asyncio.sleep(1.25 if result["idle"] < 40 else 4)
                except (aiohttp.ClientError, TimeoutError, ArcadeError):
                    await asyncio.sleep(delay)
                    delay = min(30, delay * 2)
        except asyncio.CancelledError:
            # Keep unexpired seats across a normal bot restart.
            raise
        except Exception as exc:  # noqa: BLE001 - isolate a single game and omit sensitive exception details
            log.warning("Arcade session ended (%s)", type(exc).__name__)
        finally:
            if self.tasks.get(pair) is asyncio.current_task():
                self.tasks.pop(pair, None)
        with closing(self._db()) as db, db:
            db.execute("DELETE FROM web_seats WHERE kind=? AND key=?", (self.adapter.kind, seat.key))
