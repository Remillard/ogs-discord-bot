"""What the bot posts per server: the game board, edited in place, and game results."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import TYPE_CHECKING, Dict, Optional, Sequence

import discord

from .db import Challenge, OpenChallenge
from .games import LISTED, render_games
from .open_challenges import open_text

if TYPE_CHECKING:
    from .bot import OGSBot

log = logging.getLogger(__name__)

BOARD_TITLE = "Games on this server"
FOOTER = "Lists games sent with /ogs challenge."


def games_embed(
    challenges: Sequence[Challenge], game_url, open_challenges: Sequence[OpenChallenge] = ()
) -> discord.Embed:
    """The game list, used for both the board and /ogs games."""
    text = render_games(challenges, game_url, open_challenges=open_challenges)
    embed = discord.Embed(title=BOARD_TITLE, description=text)
    embed.set_footer(text=FOOTER)
    return embed


class Boards:
    """Keeps each server's board message in step with the challenges table.

    Only the database is read here, so updating a board makes no OGS requests.
    Logs name servers by ID only, never people.
    """

    def __init__(self, bot: "OGSBot") -> None:
        self.bot = bot
        # One update at a time per server, so two can't both repost a deleted board.
        self._locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        # What each board last showed, so unchanged boards aren't edited.
        self._shown: Dict[int, str] = {}

    def _embed(self, guild_id: int) -> discord.Embed:
        db = self.bot.db
        return games_embed(db.list_games(guild_id, LISTED), self.bot.ogs.game_url, db.list_open(guild_id))

    async def _channel(self, channel_id: Optional[int]):
        """Find a channel or thread to post in, reopening an archived thread.

        Discord archives quiet threads. discord.py then drops them from its cache, and
        messages in them can't be edited. Returns None if it can't be used.
        """
        if not channel_id:
            return None
        channel = self.bot.get_channel(channel_id)
        try:
            if channel is None:
                channel = await self.bot.fetch_channel(channel_id)
            if isinstance(channel, discord.Thread) and channel.archived:
                channel = await channel.edit(archived=False)
        except discord.NotFound:
            log.warning("Channel %s no longer exists, so it won't be used any more", channel_id)
            self.bot.db.forget_channel(channel_id)
            return None
        except discord.HTTPException as exc:
            log.warning("Channel %s can't be used: %s", channel_id, exc)
            return None
        return channel

    async def post(self, guild_id: int, channel: discord.abc.Messageable) -> None:
        """Post a new board in a channel, replacing the server's old one.

        Raises discord.HTTPException if it can't be posted; the old board is kept then.
        """
        async with self._locks[guild_id]:
            old = self.bot.db.get_guild_settings(guild_id)
            embed = self._embed(guild_id)
            message = await channel.send(embed=embed)
            self.bot.db.set_board(guild_id, channel.id, message.id)
            self._shown[guild_id] = embed.description
            if old.board_message_id:
                await self._delete(old.board_channel_id, old.board_message_id)

    async def remove(self, guild_id: int) -> None:
        """Turn the board off, deleting its message."""
        async with self._locks[guild_id]:
            old = self.bot.db.get_guild_settings(guild_id)
            self.bot.db.set_board(guild_id, None, None)
            self._shown.pop(guild_id, None)
            if old.board_message_id:
                await self._delete(old.board_channel_id, old.board_message_id)

    async def update(self, guild_id: Optional[int]) -> None:
        """Bring a server's board up to date, if it has one. Never raises."""
        if guild_id is None:
            return
        try:
            async with self._locks[guild_id]:
                await self._update(guild_id)
        except Exception:
            log.exception("Updating the board on server %s failed", guild_id)

    async def _update(self, guild_id: int) -> None:
        settings = self.bot.db.get_guild_settings(guild_id)
        if not settings.board_channel_id:
            return
        embed = self._embed(guild_id)
        if self._shown.get(guild_id) == embed.description:
            return
        channel = await self._channel(settings.board_channel_id)
        if channel is None:
            return
        try:
            if not await self._edit(channel, settings.board_message_id, embed):
                # Someone deleted the board, so post it again.
                message = await channel.send(embed=embed)
                self.bot.db.set_board(guild_id, channel.id, message.id)
                log.info("Reposted the board on server %s", guild_id)
        except discord.Forbidden:
            log.warning("No permission to update the board on server %s", guild_id)
            return
        self._shown[guild_id] = embed.description

    @staticmethod
    async def _edit(channel, message_id: Optional[int], embed: discord.Embed) -> bool:
        """Edit the board message. Return False if there isn't one any more."""
        if message_id is None:
            return False
        try:
            await channel.get_partial_message(message_id).edit(embed=embed)
        except discord.NotFound:
            return False
        return True

    async def post_result(self, guild_id: Optional[int], text: str) -> None:
        """Post a game result in the server's results channel, if it has one. Never raises."""
        if guild_id is None:
            return
        channel_id = self.bot.db.get_guild_settings(guild_id).results_channel_id
        channel = await self._channel(channel_id)
        if channel is None:
            return
        try:
            # Show the players' names without notifying them.
            await channel.send(text, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as exc:
            log.warning("Posting a result on server %s failed: %s", guild_id, exc)

    async def close_open_message(self, item: OpenChallenge, note: str) -> None:
        """Mark an open challenge's message as taken, withdrawn or expired. Never raises."""
        channel = self.bot.get_channel(item.channel_id) if item.channel_id else None
        if channel is None or item.message_id is None:
            return
        account = self.bot.db.get_account(item.challenger_id)
        text = open_text(item, account.ogs_username if account else None, note)
        try:
            # view=None also removes the buttons from offers posted with them.
            await channel.get_partial_message(item.message_id).edit(content=text, view=None)
        except discord.HTTPException as exc:
            log.warning("Closing open challenge %s's message failed: %s", item.open_id, exc)

    async def _delete(self, channel_id: Optional[int], message_id: int) -> None:
        channel = await self._channel(channel_id)
        if channel is None:
            return
        try:
            await channel.get_partial_message(message_id).delete()
        except discord.HTTPException:
            pass  # already gone, or no permission; nothing else to do
