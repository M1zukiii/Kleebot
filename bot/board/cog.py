"""Discord entry points for native play and the optional Activity."""

import asyncio
import io
import logging
import os
from dataclasses import replace
from typing import Literal

import chess
import discord
from discord import app_commands
from discord.ext import commands

from ..arcade import ENABLED, HOME, Arcade, ArcadeError
from ..maintenance import is_owner
from .activity import Activity
from .game import NAMES, Game, GameError
from .panel import (
    ChessItem,
    activity_invite,
    confirmation,
    destinations,
    panel,
    picture,
)
from .store import Store
from .web import ChessAdapter

log = logging.getLogger(__name__)
Difficulty = Literal["轻松", "标准", "挑战"]
NO_PINGS = discord.AllowedMentions.none()


class ChessCog(commands.Cog):
    def __init__(self, bot, directory):
        self.bot = bot
        self.store = Store(directory)
        self.directory = directory
        self.activity = None
        self.arcade = Arcade(directory, ChessAdapter(self))
        self._locks = [asyncio.Lock() for _ in range(128)]
        self._workers = asyncio.Semaphore(3)

    def lock(self, channel):
        return self._locks[(channel ^ (channel >> 22)) % len(self._locks)]

    async def cog_load(self):
        self.bot.add_dynamic_items(ChessItem)

    async def cog_unload(self):
        self.bot.remove_dynamic_items(ChessItem)
        await self.arcade.close()
        if self.activity:
            await self.activity.close()

    @property
    def self_hosted(self):
        return os.getenv("KLEE_CHESS_ACTIVITY", "").lower() in ("1", "true", "yes")

    @property
    def hosted_enabled(self):
        flags = getattr(getattr(self.bot, "application", None), "flags", None)
        return bool(
            ENABLED
            and not self.self_hosted
            and not self.activity
            and getattr(flags, "embedded", False)
            and self.bot.application_id
        )

    @commands.Cog.listener()
    async def on_ready(self):
        self.arcade.restore()
        if self.activity or not self.self_hosted:
            return
        try:
            service = Activity(self, self.directory)
            await service.start()
            self.activity = service
        except (OSError, ValueError, RuntimeError, OverflowError) as exc:
            log.warning(
                "Chess Activity could not start (%s). Native controls remain available. See CHESS.md.",
                type(exc).__name__,
            )

    @app_commands.command(name="游戏厅", description="打开 Klee 游戏厅，查看小游戏和开局方式")
    async def lobby(self, interaction: discord.Interaction):
        if not ENABLED:
            await interaction.response.send_message(
                "此机器人已关闭网页游戏。仍可用 /国象 在频道里下棋。", ephemeral=True
            )
            return
        if self.hosted_enabled:
            try:
                # LAUNCH_ACTIVITY must be the initial interaction response.
                await interaction.response.launch_activity()
                return
            except discord.HTTPException:
                if interaction.response.is_done():
                    return
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="打开游戏厅", url=HOME))
        text = "用 `/国象` 和 Klee 练习，或选择群友应战。开局后各自点「网页棋盘」，就能在同一盘棋上走子。"
        app = getattr(self.bot, "application", None)
        owner = getattr(getattr(app, "owner", None), "id", None)
        if self.hosted_enabled:
            text = "当前频道无法启动小活动。你可以打开网页版练习，或在 `/国象` 对局下点「网页棋盘」。"
        elif not self.self_hosted and (owner == interaction.user.id or is_owner(interaction.user.id)):
            portal = f"https://discord.com/developers/applications/{self.bot.application_id}/embedded/"
            view.add_item(discord.ui.Button(label="1 · 设置网址", url=portal + "url-mappings"))
            view.add_item(discord.ui.Button(label="2 · 启用小活动", url=portal + "settings"))
            text += (
                "\n\n想直接在 Discord 里玩？点「设置网址」，Prefix 填 `/`，Target 填 "
                f"`{HOME.removeprefix('https://')}` 并保存。再开启 Enable Activities 和需要的手机平台，"
                "保存并重启 Klee。只需配置一次。"
            )
        await interaction.response.send_message(text, view=view, ephemeral=True)

    @app_commands.command(name="chess", description="和 Klee 练习国际象棋，或邀请一位群友应战")
    @app_commands.guild_only()
    @app_commands.describe(opponent="留空和 Klee 下棋，或者选一位群友", difficulty="陪练难度，默认轻松")
    @app_commands.checks.cooldown(2, 10, key=lambda i: i.user.id)
    async def chess_command(
        self,
        interaction: discord.Interaction,
        opponent: discord.Member | None = None,
        difficulty: Difficulty = "轻松",
    ):
        await self.start_game(interaction, opponent, difficulty)

    @app_commands.command(name="国象", description="开一盘国际象棋，留空和 Klee 下，选群友发起邀请")
    @app_commands.guild_only()
    @app_commands.rename(opponent="对手", difficulty="难度")
    @app_commands.describe(opponent="不填就和 Klee 练习", difficulty="陪练难度，默认轻松")
    @app_commands.checks.cooldown(2, 10, key=lambda i: i.user.id)
    async def chess_command_zh(
        self,
        interaction: discord.Interaction,
        opponent: discord.Member | None = None,
        difficulty: Difficulty = "轻松",
    ):
        await self.start_game(interaction, opponent, difficulty)

    async def start_game(self, interaction, opponent, difficulty):
        await interaction.response.defer(thinking=True, ephemeral=True)
        actor = interaction.user.id
        channel = interaction.channel
        try:
            if opponent and opponent.id == self.bot.user.id:
                opponent = None
            if opponent and (opponent.bot or not channel.permissions_for(opponent).view_channel):
                raise GameError("请选择能看到这个频道的群友。")
            if (
                not interaction.app_permissions.embed_links
                or not interaction.app_permissions.attach_files
            ):
                raise GameError("请给 Klee 开启「嵌入链接」和「添加附件」权限，才能显示棋盘。")
            async with self.lock(channel.id):
                game = self.store.active(channel.id, actor)
                if game:
                    await self.publish(game, channel)
                    text = f"你在这里还有一盘棋。[回到棋局]({game.url})"
                else:
                    game = Game.new(
                        interaction.id,
                        interaction.guild_id,
                        channel.id,
                        actor,
                        opponent.id if opponent else 0,
                        difficulty,
                    )
                    await self._send(game, channel, opponent)
                    text = f"[查看邀请]({game.url})" if opponent else f"[轮到你执白先行]({game.url})"
        except GameError as exc:
            text = str(exc)
        except discord.HTTPException:
            text = "棋盘发送失败。请检查 Klee 的频道发言、嵌入链接和附件权限。"
        await interaction.edit_original_response(content=text)

    async def _send(self, game, channel, opponent=None):
        # Post as a normal bot message so games outlive interaction tokens.
        # The view references the next committed revision. One send avoids a second
        # Discord edit and the channel lock prevents actions during publication.
        pending = replace(game, revision=game.revision + 1)
        card, files, view = await asyncio.to_thread(
            panel, pending, bool(self.activity), self.hosted_enabled
        )
        mentions = (
            discord.AllowedMentions(users=[opponent], roles=False, everyone=False)
            if opponent
            else NO_PINGS
        )
        msg = await channel.send(
            content=f"{opponent.mention} 来下盘棋吗？" if opponent else None,
            embed=card,
            files=files,
            view=view,
            allowed_mentions=mentions,
        )
        game.message = msg.id
        self.store.save(game)

    async def publish(self, game, channel=None):
        channel = (
            channel
            or self.bot.get_channel(game.channel)
            or self.bot.get_partial_messageable(game.channel)
        )
        card, files, view = await asyncio.to_thread(panel, game, bool(self.activity), self.hosted_enabled)
        try:
            await channel.get_partial_message(game.message).edit(
                content=None, embed=card, attachments=files, view=view, allowed_mentions=NO_PINGS
            )
        except discord.NotFound:
            # Re-create a deleted card without clearing moves or pinging anyone.
            await self._send(game, channel)

    def load(self, game_id, channel, actor, revision=None):
        game = self.store.get(game_id)
        if game.channel != channel:
            raise GameError("请回到开局的频道。")
        game.require(actor, revision)
        return game

    async def apply(self, game_id, channel, actor, revision, action, move=""):
        async with self.lock(channel):
            game = self.load(game_id, channel, actor, revision)
            async with self._workers:
                note = await asyncio.to_thread(game.act, actor, action, move)
            if action != "hint":
                self.store.save(game)
                try:
                    await self.publish(game)
                except discord.HTTPException:
                    log.warning("Failed to update chess message %s", game.message)
                    note += "。进度已保存，重新输入 /国象 可以刷新棋盘。"
            return game, note

    async def handle(self, interaction, game_id, revision, verb, value):
        actor, channel = interaction.user.id, interaction.channel_id
        if verb in ("open", "launch"):
            try:
                # The other player may have moved while this private prompt was open.
                game = self.load(game_id, channel, actor, revision if verb == "open" else None)
                enabled = self.activity if verb == "open" else self.hosted_enabled
                if enabled and game.status == "playing":
                    await interaction.response.launch_activity()
                    return
                raise GameError("暂时无法打开大棋盘，仍可用下方菜单走棋。")
            except (GameError, discord.HTTPException) as exc:
                text = (
                    str(exc)
                    if isinstance(exc, GameError)
                    else "此处暂时无法启动小活动，请用「网页棋盘」或原消息的菜单继续。"
                )
                if not interaction.response.is_done():
                    await interaction.response.send_message(text, ephemeral=True)
                return

        # A private destination or confirmation replaces only the player's own prompt.
        private = interaction.message.flags.ephemeral
        await interaction.response.defer(thinking=not private, ephemeral=True)
        output = {"view": None, "attachments": [], "allowed_mentions": NO_PINGS}
        try:
            game = self.load(game_id, channel, actor, revision)
            if verb == "mini":
                if not self.hosted_enabled or game.status != "playing":
                    raise GameError("此处暂时无法启动小活动，请用「网页棋盘」或原消息的菜单继续。")
                link, code = await self.arcade.open_activity(game.id, channel, actor)
                output["view"] = activity_invite(game, self.bot.application_id, code, link)
                text = (
                    "点「进入对局」在 Discord 里下棋。若只看到大厅，点「输入座位码」。\n"
                    f"你的座位码为 `{code}`，三分钟内有效，只能使用一次。请勿转发。\n"
                    "链接打不开时，点「频道内启动」并输入座位码，或用「网页棋盘」。"
                )
            elif verb == "web":
                if game.status != "playing":
                    raise GameError("请先开始一盘棋。")
                link = await self.arcade.open(game.id, channel, actor)
                view = discord.ui.View()
                view.add_item(discord.ui.Button(label="进入我的棋盘", url=link))
                output["view"] = view
                text = (
                    "这是你的专属座位，请勿转发链接。对手需要自己点「网页棋盘」。链接失效后可以重新领取。"
                )
            elif verb == "select":
                game.require_turn(actor)
                output["view"] = destinations(game, value)
                output["attachments"] = [
                    await asyncio.to_thread(picture, game, value, actor == game.black)
                ]
                name = NAMES[game.board.piece_at(chess.parse_square(value)).symbol().lower()]
                text = f"已选 **{name} · {value}**，点下面的落点。换棋子请回到[棋盘]({game.url})。"
            elif verb == "pgn":
                file = discord.File(io.BytesIO(game.pgn().encode()), filename=f"Kleebot-{game.id}.pgn")
                output["attachments"] = [file]
                text = "棋谱可以导入分析棋盘复盘。"
            elif verb == "ask" or (verb == "draw" and game.draw_by):
                output["view"] = confirmation(game, actor, "resign" if verb == "ask" else "draw")
                text = "确定要认输吗？" if verb == "ask" else "和棋请求"
            elif verb == "dismiss":
                text = "已取消。"
            else:
                move = ""
                if verb.startswith("play"):
                    verb, move = "move", verb[4:]
                elif verb.startswith("moves"):
                    verb, move = "move", value
                elif verb == "agree":
                    verb = "draw"
                game, note = await self.apply(game_id, channel, actor, revision, verb, move)
                if verb == "hint":
                    san = game.board.san(chess.Move.from_uci(note))
                    note = f"可以试试 **{note[:2]} → {note[2:4]}**（{san}）。先看看对方能怎么回应。"
                text = f"{note}　[回到棋盘]({game.url})"
        except ArcadeError:
            text = "游戏厅暂时连不上，仍可通过原消息的菜单下棋。稍后再点「网页棋盘」即可。"
        except GameError as exc:
            text = str(exc)
        except Exception:
            log.exception("Chess component failed for game %s", game_id)
            text = "这一步没能确认，请输入 /国象 查看最新棋局。"
            output.update(view=None, attachments=[])
        await interaction.edit_original_response(content=text, **output)
