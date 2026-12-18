"""Stateless Discord components. Only committed moves appear on the public board."""

import io
from functools import lru_cache
from pathlib import Path

import chess
import discord
from PIL import Image, ImageDraw, ImageFont

from ..arcade import ENABLED
from .game import INVITE_SECONDS, NAMES, PROMOTIONS, Game, GameError

FRONTEND = Path(__file__).with_name("frontend")
SIZE, BORDER = 96, 33
EDGE = SIZE * 8 + BORDER * 2
GREEN = 0x5FB59F


@lru_cache(maxsize=12)
def _piece(symbol):
    x = "pnbrqk".index(symbol.lower()) * 144
    y = 144 if symbol.islower() else 0
    with Image.open(FRONTEND / "pieces.png") as sheet:
        piece = sheet.crop((x, y, x + 144, y + 144)).convert("RGBA")
    return piece.resize((88, 88), Image.Resampling.LANCZOS)


@lru_cache(maxsize=1)
def _font():
    from matplotlib import get_data_path

    return ImageFont.truetype(str(Path(get_data_path()) / "fonts/ttf/DejaVuSans-Bold.ttf"), 21)


def render(game: Game, selected="", flip=False) -> bytes:
    board = game.board
    image = Image.new("RGB", (EDGE, EDGE), "#162c29")
    pen = ImageDraw.Draw(image)
    latest = game.moves[-1] if game.moves else ""
    targets = {m.to_square for m in board.legal_moves if chess.square_name(m.from_square) == selected}
    for row in range(8):
        for col in range(8):
            sq = chess.square(7 - col if flip else col, row if flip else 7 - row)
            name = chess.square_name(sq)
            x, y = BORDER + col * SIZE, BORDER + row * SIZE
            bounds = (x, y, x + SIZE - 1, y + SIZE - 1)
            fill = "#719387" if (row + col) % 2 else "#e5ecdc"
            if name in (latest[:2], latest[2:4]):
                fill = "#dbbc68" if (row + col) % 2 else "#f7e59b"
            if selected == name:
                fill = "#f8d27e"
            pen.rectangle(bounds, fill)
            if name == selected or (board.is_check() and board.king(board.turn) == sq):
                pen.rectangle(bounds, outline="#b8412e" if name != selected else "#133d38", width=6)
            if piece := board.piece_at(sq):
                image.paste(_piece(piece.symbol()), (x + 4, y + 4), _piece(piece.symbol()))
            if sq in targets:
                if piece:
                    pen.ellipse((x + 2, y + 2, x + 93, y + 93), outline="#153e37", width=6)
                else:
                    pen.ellipse(
                        (x + 33, y + 33, x + 63, y + 63), fill="#204a41", outline="white", width=2
                    )
            if row == 0:
                for cy in (BORDER // 2, EDGE - BORDER // 2):
                    pen.text((x + 48, cy), name[0], fill="#dce6de", font=_font(), anchor="mm")
            if col == 0:
                for cx in (BORDER // 2, EDGE - BORDER // 2):
                    pen.text((cx, y + 48), name[1], fill="#dce6de", font=_font(), anchor="mm")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def picture(game, selected="", flip=False):
    return discord.File(
        io.BytesIO(render(game, selected, flip)),
        filename="board.png",
        description=f"国际象棋，{'黑' if flip else '白'}方在下。选择棋子后可查看合法落点。",
    )


class ChessItem(discord.ui.DynamicItem, template=r"kch:(?P<game>\d+):(?P<rev>\d+):(?P<verb>[a-z0-9]+)"):
    @classmethod
    async def from_custom_id(cls, interaction, item, match, /):
        return cls(item)

    async def callback(self, interaction):
        _, game, revision, verb = self.custom_id.split(":")
        values = interaction.data.get("values") or [""]
        await interaction.client.get_cog("ChessCog").handle(
            interaction, int(game), int(revision), verb, values[0]
        )


def _key(game, action):
    return f"kch:{game.id}:{game.revision}:{action}"


def _button(view, game, verb, label, style=discord.ButtonStyle.secondary, row=0):
    view.add_item(
        ChessItem(discord.ui.Button(label=label, style=style, row=row, custom_id=_key(game, verb)))
    )


def _select(view, game, verb, title, options, row=0):
    view.add_item(
        ChessItem(
            discord.ui.Select(placeholder=title, options=options, row=row, custom_id=_key(game, verb))
        )
    )


def activity_invite(game, app_id, code, web_url):
    """Return only as an ephemeral response. No player ticket in the Activity URL."""
    view = discord.ui.View(timeout=180)
    url = f"https://discord.com/activities/{app_id}?custom_id=klee-{code}"
    view.add_item(discord.ui.Button(label="进入对局", url=url))
    _button(view, game, "launch", "频道内启动", discord.ButtonStyle.primary)
    view.add_item(discord.ui.Button(label="网页棋盘", url=web_url))
    return view


def actions(game, activity=False, hosted=False):
    view = discord.ui.View(timeout=None)
    if game.status == "invited":
        _button(view, game, "accept", "应战", discord.ButtonStyle.success)
        _button(view, game, "decline", "婉拒")
        _button(view, game, "cancel", "撤回邀请")
        return view
    if game.status == "closed":
        return None
    if game.status == "playing":
        squares = sorted({m.from_square for m in game.board.legal_moves}, key=chess.square_name)
        options = [
            discord.SelectOption(
                label=f"{NAMES[game.board.piece_at(sq).symbol().lower()]} · {chess.square_name(sq)}",
                value=chess.square_name(sq),
            )
            for sq in squares
        ]
        _select(view, game, "select", "选择棋子，再点落点", options)
        if ENABLED and hosted:
            _button(view, game, "mini", "小活动", discord.ButtonStyle.success, row=1)
            _button(view, game, "web", "网页棋盘", row=2)
        elif ENABLED:
            _button(view, game, "web", "网页棋盘", discord.ButtonStyle.success, row=1)
        if activity:
            _button(view, game, "open", "内嵌棋盘", discord.ButtonStyle.primary, row=2 if ENABLED else 1)
        if game.black:
            _button(view, game, "draw", "回应和棋" if game.draw_by else "提和", row=1)
        else:
            _button(view, game, "hint", "提示", row=1)
        _button(view, game, "ask", "认输", row=1)
    if not game.black and game.moves and game.status in ("playing", "finished"):
        _button(view, game, "undo", "悔棋", row=1)
    _button(view, game, "pgn", "导出棋谱", row=1)
    return view


def destinations(game, source):
    moves = sorted(m.uci() for m in game.board.legal_moves if chess.square_name(m.from_square) == source)
    if not moves:
        raise GameError("这枚棋子现在不能动。")

    def label(uci):
        move = chess.Move.from_uci(uci)
        if game.board.is_castling(move):
            return "易位 " + game.board.san(move)
        text = ("吃 " if game.board.is_capture(move) else "") + uci[2:4]
        if len(uci) == 5:
            text += " 升" + PROMOTIONS[uci[-1]]
        return text

    view = discord.ui.View(timeout=None)
    if len(moves) <= 15:
        for index, uci in enumerate(moves):
            _button(view, game, "play" + uci, label(uci), discord.ButtonStyle.primary, index // 4)
    else:
        # A queen can have 27 legal destinations. Each select takes at most 25.
        for index in range(0, len(moves), 25):
            options = [discord.SelectOption(label=label(m), value=m) for m in moves[index : index + 25]]
            _select(
                view,
                game,
                "moves" + str(index),
                "选择落点" if not index else "更多落点",
                options,
                row=index // 25,
            )
    return view


def confirmation(game, actor, action):
    view = discord.ui.View(timeout=None)
    if action == "resign":
        _button(view, game, "resign", "确认认输", discord.ButtonStyle.danger)
    else:
        _button(
            view,
            game,
            "agree",
            "撤回提和" if actor == game.draw_by else "同意和棋",
            discord.ButtonStyle.primary,
        )
    _button(view, game, "dismiss", "取消")
    return view


def panel(game, activity=False, hosted=False):
    """Build a fresh embed for both sends and edits, without triggering extra mentions."""
    black = f"<@{game.black}>" if game.black else f"Klee · {game.level}"
    players = f"白　<@{game.white}>　 **vs**　黑　{black}"
    card = discord.Embed(
        title="国际象棋  ·  朋友对局" if game.black else "国际象棋  ·  Klee 陪练", colour=GREEN
    )
    files = []
    if game.status == "invited":
        card.description = (
            f"{players}\n\n等黑方应战，邀请 <t:{int(game.created + INVITE_SECONDS)}:R> 失效。"
        )
    elif game.status == "closed":
        card.description = f"{players}\n\n{game.reason}"
    else:
        if game.status == "playing":
            status = f"第 {game.board.fullmove_number} 回合　·　{'白' if game.board.turn else '黑'}方走棋"
            if game.board.is_check():
                status += "　·　将军！"
            if game.draw_by:
                status += f"\n<@{game.draw_by}> 提出和棋，点「回应和棋」处理。"
        else:
            winner = {"1-0": "白方胜", "0-1": "黑方胜", "1/2-1/2": "和棋"}[game.result]
            status = f"{winner}　·　{game.reason}　{game.result}"
        history = game.history()
        tail = "　".join(
            f"{i // 2 + 1}. " + " ".join(history[i : i + 2])
            for i in range(max(0, (len(history) - 1) // 2 * 2 - 4), len(history), 2)
        )
        card.description = f"{players}\n\n**{status}**\n" + (
            f"\x60{tail}\x60" if tail else "白方先行，点下方菜单选择棋子。"
        )
        card.set_image(url="attachment://board.png")
        card.set_footer(
            text="不计分 · 不限时  /  白方在下，落点仅自己可见"
            if game.black
            else "不计分 · 不限时  /  慢慢想，随时可以点提示"
        )
        if ENABLED and hosted and game.status == "playing":
            card.set_footer(text="不计分 · 不限时  /  各自点「小活动」，在 Discord 里下棋")
        elif ENABLED and game.status == "playing":
            card.set_footer(text="不计分 · 不限时  /  点「网页棋盘」会同步棋局，链接仅自己可见")
        files.append(picture(game))
    return card, files, actions(game, activity, hosted)
