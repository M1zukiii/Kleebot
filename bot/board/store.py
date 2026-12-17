"""Short SQLite transactions. Never hold a database lock while rendering or thinking."""

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict

from .game import INVITE_SECONDS, Game, GameError


class Store:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "chess.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS games (
                    id INTEGER PRIMARY KEY, channel INTEGER, white INTEGER, black INTEGER,
                    status TEXT, created REAL, revision INTEGER, payload TEXT
                );
                CREATE INDEX IF NOT EXISTS live ON games(channel, status);
            """)

    def get(self, game_id):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT payload FROM games WHERE id=?", (game_id,)).fetchone()
            if not row:
                raise GameError("没有找到这盘棋，请输入 /国象 重新开局。")
            return Game(**json.loads(row[0]))

    @staticmethod
    def _active(db, channel, actor, exclude=0):
        # A pending invite only reserves the challenger's seat.
        row = db.execute(
            """
            SELECT payload FROM games WHERE channel=? AND id!=? AND (
              (status='playing' AND (white=? OR black=?))
              OR (status='invited' AND white=? AND created>?)
            ) LIMIT 1
        """,
            (channel, exclude, actor, actor, actor, time.time() - INVITE_SECONDS),
        ).fetchone()
        return Game(**json.loads(row[0])) if row else None

    def active(self, channel, actor):
        with closing(sqlite3.connect(self.path)) as db:
            return self._active(db, channel, actor)

    def save(self, game):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT revision FROM games WHERE id=?", (game.id,)).fetchone()
            if game.revision != (previous[0] if previous else 0):
                raise GameError("这盘棋刚刚有了变化，请刷新棋盘。")
            if game.status in ("invited", "playing"):
                players = [game.white]
                if game.black and game.status == "playing":
                    players.append(game.black)
                if any(self._active(db, game.channel, p, game.id) for p in players):
                    raise GameError("同一频道里已有棋局，请先结束那盘棋。")
            revision = game.revision + 1
            payload = json.dumps(dict(asdict(game), revision=revision), ensure_ascii=False)
            db.execute(
                "INSERT OR REPLACE INTO games VALUES (?,?,?,?,?,?,?,?)",
                (
                    game.id,
                    game.channel,
                    game.white,
                    game.black,
                    game.status,
                    game.created,
                    revision,
                    payload,
                ),
            )
        game.revision = revision
        return game
