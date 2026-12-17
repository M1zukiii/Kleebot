"""One ruleset for Discord components and the embedded board."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from functools import cached_property

import chess
import chess.pgn

from .engine import choose_move

INVITE_SECONDS = 300
LEVELS = ("轻松", "标准", "挑战")
NAMES = dict(zip("pnbrqk", "兵马象车后王"))
PROMOTIONS = {letter: NAMES[letter] for letter in "qrbn"}


class GameError(Exception):
    """A user-facing rejection. Callers discard the uncommitted snapshot."""


@dataclass
class Game:
    id: int
    guild: int
    channel: int
    white: int
    black: int = 0
    level: str = "轻松"
    message: int = 0
    revision: int = 0
    moves: list[str] = field(default_factory=list)
    created: float = field(default_factory=time.time)
    status: str = "playing"
    result: str = "*"
    reason: str = ""
    draw_by: int = 0

    @classmethod
    def new(cls, id, guild, channel, white, black=0, level="轻松"):
        if not white or white == black:
            raise GameError("请选择另一位群友，或者留空和 Klee 练习。")
        if level not in LEVELS:
            raise GameError("请选择轻松、标准或挑战。")
        return cls(id, guild, channel, white, black, level, status="invited" if black else "playing")

    @property
    def expired(self):
        return self.status == "invited" and time.time() >= self.created + INVITE_SECONDS

    @property
    def url(self):
        return f"https://discord.com/channels/{self.guild}/{self.channel}/{self.message}"

    @cached_property
    def board(self) -> chess.Board:
        board = chess.Board()
        for move in self.moves:
            board.push_uci(move)
        return board

    @property
    def player(self):
        return self.white if self.board.turn else self.black

    def require(self, actor: int, revision: int | None = None):
        if not actor or actor not in (self.white, self.black):
            raise GameError("这盘可以旁观。想自己下，输入 /国象 就能开一局。")
        if self.expired:
            raise GameError("邀请已经过期，请重新发起对局。")
        if revision is not None and self.revision != revision:
            raise GameError("棋盘已经更新，请在最新的棋盘上重新选择。")

    def require_turn(self, actor):
        self.require(actor)
        if self.status != "playing":
            raise GameError("这盘棋当前不能走子。")
        if actor != self.player:
            raise GameError("现在轮到对方啦。")

    def play(self, move: chess.Move):
        self.board.push(move)
        self.moves.append(move.uci())
        outcome = self.board.outcome()
        if outcome:
            self.status, self.result = "finished", outcome.result()
            self.reason = {
                chess.Termination.CHECKMATE: "将死",
                chess.Termination.STALEMATE: "逼和",
                chess.Termination.INSUFFICIENT_MATERIAL: "子力不足",
                chess.Termination.FIVEFOLD_REPETITION: "重复局面",
                chess.Termination.SEVENTYFIVE_MOVES: "七十五回合规则",
            }.get(outcome.termination, "终局")
        elif self.board.is_repetition(3) or self.board.is_fifty_moves():
            self.status, self.result = "finished", "1/2-1/2"
            self.reason = "五十回合规则" if self.board.is_fifty_moves() else "三次重复局面"

    def act(self, actor: int, action: str, uci: str = "") -> str:
        self.require(actor)
        if self.status == "invited":
            if actor == self.black and action == "accept":
                self.status = "playing"
                return "已应战，白方先行。"
            if (actor, action) in ((self.black, "decline"), (self.white, "cancel")):
                self.status = "closed"
                self.reason = "已婉拒邀请" if action == "decline" else "已撤回邀请"
                return self.reason
            raise GameError("只有被邀请的人能应战或婉拒，发起人可以撤回。")

        if action == "undo" and not self.black and self.moves and self.status in ("playing", "finished"):
            for _ in range(2 if self.board.turn else 1):
                self.board.pop()
                self.moves.pop()
            self.status, self.result, self.reason = "playing", "*", ""
            return "已退回你上一次走棋前，可以换个思路。"
        if self.status != "playing":
            raise GameError("这盘棋已经结束了。")
        if action == "resign":
            self.status = "resigned"
            self.result = "0-1" if actor == self.white else "1-0"
            self.reason = "白方认输" if actor == self.white else "黑方认输"
            return self.reason
        if action == "draw" and self.black:
            if self.draw_by and actor != self.draw_by:
                self.status, self.result, self.reason = "finished", "1/2-1/2", "双方同意和棋"
                return self.reason
            self.draw_by = 0 if self.draw_by else actor
            return "已提出和棋，对方继续走子即视为拒绝。" if self.draw_by else "已撤回和棋请求。"

        self.require_turn(actor)
        if action == "hint" and not self.black:
            return choose_move(self.board, "挑战").uci()
        if action != "move":
            raise GameError("提示和悔棋仅在 Klee 陪练时可用。")
        try:
            move = self.board.parse_uci(uci)
        except ValueError:
            raise GameError("这步走不了，请重新选一个落点。") from None
        # parse_uci accepts a null move and some non-standard castling encodings.
        if not move or move.uci() != uci:
            raise GameError("请从棋盘上的合法走法中选择。")
        self.draw_by = 0
        note = self.board.san(move)
        self.play(move)
        if not self.black and self.status == "playing":
            reply = choose_move(self.board, self.level)
            note += " · Klee 走了 " + self.board.san(reply)
            self.play(reply)
        return note

    def pgn(self):
        record = chess.pgn.Game.from_board(self.board)
        record.headers.update(
            {
                "Event": "Kleebot · Friendly" if self.black else f"Kleebot · {self.level}",
                "Site": "Discord",
                "Date": time.strftime("%Y.%m.%d", time.gmtime(self.created)),
                "White": str(self.white),
                "Black": str(self.black or "Kleebot"),
                "Result": self.result,
            }
        )
        return str(record)

    def history(self):
        board = chess.Board()
        return [board.san_and_push(chess.Move.from_uci(move)) for move in self.moves]

    def state(self, actor):
        self.require(actor)
        board = self.board
        return {
            "revision": self.revision,
            "pieces": {chess.square_name(sq): piece.symbol() for sq, piece in board.piece_map().items()},
            "white": actor == self.white,
            "bot": not self.black,
            "level": self.level if not self.black else "",
            "turn": "white" if board.turn else "black",
            "legal": [move.uci() for move in board.legal_moves]
            if self.status == "playing" and self.player == actor
            else [],
            "check": chess.square_name(board.king(board.turn)) if board.is_check() else "",
            "last": self.moves[-1] if self.moves else "",
            "history": self.history(),
            "status": self.status,
            "reason": self.reason,
            "result": self.result,
            "draw": ("mine" if self.draw_by == actor else "theirs") if self.draw_by else "",
        }
