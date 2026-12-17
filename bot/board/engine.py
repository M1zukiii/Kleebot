"""Local practice opponent. The built-in player needs no executable or API key."""

import logging
import os
import random
import shutil
from pathlib import Path

import chess
import chess.engine

log = logging.getLogger(__name__)
VALUES = (0, 100, 310, 325, 500, 900, 0)
SKILL = {"轻松": 0, "标准": 6, "挑战": 14}


def _value(board, move):
    target = move.to_square
    capture = 100 if board.is_en_passant(move) else VALUES[board.piece_type_at(target) or 0]
    promotion = VALUES[move.promotion] - 100 if move.promotion else 0
    center = 3 - min(chess.square_distance(target, square) for square in chess.SquareSet(chess.BB_CENTER))
    return capture + promotion + center * 5 + 36 * board.is_castling(move)


def _score(board, move, level):
    points = _value(board, move)
    board.push(move)
    try:
        if board.is_checkmate():
            return 100_000
        if board.is_stalemate() or board.is_insufficient_material():
            return 0
        if board.is_check():
            points += 24
        if level == "挑战":
            # Consider the opponent's best immediate reply, including mate in one.
            loss = 0
            for reply in board.legal_moves:
                loss = max(loss, _value(board, reply))
                if board.gives_check(reply):
                    board.push(reply)
                    mate = board.is_checkmate()
                    board.pop()
                    if mate:
                        return -100_000
            points -= loss
        elif level == "标准" and board.is_attacked_by(board.turn, move.to_square):
            points -= 0.7 * VALUES[board.piece_type_at(move.to_square)]
        if (
            len(board.move_stack) <= 14
            and chess.square_rank(move.from_square) in (0, 7)
            and board.piece_type_at(move.to_square) in (chess.BISHOP, chess.KNIGHT)
        ):
            points += 18
        return points + random.uniform(0, {"轻松": 175, "标准": 42, "挑战": 12}[level])
    finally:
        board.pop()


def choose_move(board, level):
    binary = os.getenv("KLEE_STOCKFISH", "").strip() or shutil.which("stockfish")
    if not binary and Path("/usr/games/stockfish").is_file():
        binary = "/usr/games/stockfish"
    if binary:
        try:
            with chess.engine.SimpleEngine.popen_uci(binary, timeout=3) as engine:
                if "Skill Level" in engine.options:
                    engine.configure({"Skill Level": SKILL[level]})
                reply = engine.play(board, chess.engine.Limit(time=0.18)).move
                if reply and reply in board.legal_moves:
                    return reply
        except (OSError, TimeoutError, chess.engine.EngineError, ValueError) as exc:
            log.warning("Stockfish unavailable (%s), using local player", type(exc).__name__)
    return max(list(board.legal_moves), key=lambda move: _score(board, move, level))
