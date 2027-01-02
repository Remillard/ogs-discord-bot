"""The /ogs-admin slash commands: per-server setup, for people with Manage Server.

They're a separate top-level group because Discord can only hide whole commands
by permission, not single subcommands of /ogs. Server admins can change who sees
them in Server Settings > Integrations.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, List, Optional, Union

import discord
from discord import app_commands
from discord.ext import commands

from .help_text import ADMIN_STEPS, help_embed, list_commands

if TYPE_CHECKING:
    from .bot import OGSBot

log = logging.getLogger(__name__)

# Where the bot can post. A post in a forum channel is a thread; the forum channel
# itself can't take messages.
PostChannel = Union[discord.TextChannel, discord.Thread]

FEATURE_CHOICES = [
    app_commands.Choice(name="Game board", value="board"),
    app_commands.Choice(name="Game results", value="results"),
]


def missing_permissions(channel: PostChannel, me: discord.Member) -> List[str]:
    """Name the permissions the bot lacks to post and edit embeds in a channel or thread."""
    perms = channel.permissions_for(me)
    needed = {
        "View Channel": perms.view_channel,
        "Embed Links": perms.embed_links,
    }
    if isinstance(channel, discord.Thread):
        # Threads take their permissions from the parent channel.
        needed["Send Messages in Threads"] = perms.send_messages_in_threads
        if channel.locked:
            needed["Manage Threads"] = perms.manage_threads
    else:
        needed["Send Messages"] = perms.send_messages
    return [name for name, granted in needed.items() if not granted]


def everyone_can_post(channel: PostChannel) -> bool:
    perms = channel.permissions_for(channel.guild.default_role)
    if isinstance(channel, discord.Thread):
        return perms.send_messages_in_threads and not channel.locked
    return perms.send_messages


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class AdminCog(
    commands.GroupCog, group_name="ogs-admin", group_description="Set up the OGS bot on this server"
):
    def __init__(self, bot: "OGSBot") -> None:
        self.bot = bot
        super().__init__()

    @property
    def db(self):
        return self.bot.db

    async def _check_channel(
        self, interaction: discord.Interaction, channel: Optional[PostChannel]
    ) -> Optional[PostChannel]:
        """Return the channel to use, by default the one the command was run in.

        Discord's channel list may leave out threads, so running the command inside
        one is the dependable way to pick it. Replies and returns None if the bot
        can't post there.
        """
        channel = channel or interaction.channel
        if not isinstance(channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message(
                "The bot can only post in a text channel or a thread. Run this in one, or "
                "pick one in `channel`.",
                ephemeral=True,
            )
            return None
        missing = missing_permissions(channel, interaction.guild.me)
        if not missing:
            return channel
        await interaction.response.send_message(
            f"The bot needs {', '.join(missing)} in {channel.mention}. Change that in the "
            "channel's permissions (for a thread, the channel it's in), then try again.",
            ephemeral=True,
        )
        return None

    async def _describe_place(self, guild: discord.Guild, channel_id: Optional[int]) -> str:
        """Name a place the bot posts in, and say what stops it posting there."""
        if not channel_id:
            return "off"
        where = f"<#{channel_id}>"
        channel = guild.get_channel_or_thread(channel_id)
        try:
            if channel is None:  # archived threads aren't cached
                channel = await self.bot.fetch_channel(channel_id)
            missing = missing_permissions(channel, guild.me)
        except discord.DiscordException:
            return f"{where} (⚠️ the bot can't see it)"
        if missing:
            return f"{where} (⚠️ the bot needs {', '.join(missing)})"
        return where

    async def _describe_settings(self, guild: discord.Guild) -> str:
        settings = self.db.get_guild_settings(guild.id)
        return (
            f"Game board: {await self._describe_place(guild, settings.board_channel_id)}\n"
            f"Game results: {await self._describe_place(guild, settings.results_channel_id)}"
        )

    @app_commands.command(name="help", description="Show how to set up the bot, and check its settings")
    async def help(self, interaction: discord.Interaction) -> None:
        # Looking up an archived thread may take longer than Discord's 3 seconds.
        await interaction.response.defer(ephemeral=True)
        embed = help_embed(
            "Setting up the OGS bot",
            ADMIN_STEPS,
            list_commands("ogs-admin", self.walk_app_commands()),
        )
        embed.insert_field_at(
            0, name="Current settings", value=await self._describe_settings(interaction.guild), inline=False
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="board", description="Post the game board in a channel or thread, and keep it up to date")
    @app_commands.describe(channel="Where to post it; leave out to use the channel or thread you're in")
    async def board(
        self, interaction: discord.Interaction, channel: Optional[PostChannel] = None
    ) -> None:
        channel = await self._check_channel(interaction, channel)
        if channel is None:
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await self.bot.boards.post(interaction.guild_id, channel)
        except discord.HTTPException as exc:
            log.warning("Posting a board on server %s failed: %s", interaction.guild_id, exc)
            await interaction.followup.send(
                f"Couldn't post in {channel.mention}. Check the bot's permissions there.",
                ephemeral=True,
            )
            return
        text = (
            f"The game board is now in {channel.mention}. It lists games underway and "
            "challenges waiting for an answer, and updates as they change."
        )
        if everyone_can_post(channel):
            if isinstance(channel, discord.Thread):
                fix = "give the bot Manage Threads, then lock the thread"
            else:
                fix = "deny Send Messages to @everyone in that channel"
            text += (
                "\n\n**Members can post there**, so the board will scroll out of sight. To "
                f"keep it in view, {fix}. The bot won't post challenges there either way."
            )
        await interaction.followup.send(text, ephemeral=True)

    @app_commands.command(name="results", description="Post game results in a channel or thread")
    @app_commands.describe(channel="Where to post them; leave out to use the channel or thread you're in")
    async def results(
        self, interaction: discord.Interaction, channel: Optional[PostChannel] = None
    ) -> None:
        channel = await self._check_channel(interaction, channel)
        if channel is None:
            return
        self.db.set_results_channel(interaction.guild_id, channel.id)
        await interaction.response.send_message(
            f"Results of games sent with `/ogs challenge` will be posted in {channel.mention}.",
            ephemeral=True,
        )

    @app_commands.command(name="off", description="Turn off the game board or result posts")
    @app_commands.describe(feature="What to turn off")
    @app_commands.choices(feature=FEATURE_CHOICES)
    async def off(self, interaction: discord.Interaction, feature: app_commands.Choice[str]) -> None:
        if feature.value == "board":
            await self.bot.boards.remove(interaction.guild_id)
            text = "The game board is off, and its message is deleted."
        else:
            self.db.set_results_channel(interaction.guild_id, None)
            text = "Results won't be posted any more."
        await interaction.response.send_message(text, ephemeral=True)

    @app_commands.command(name="settings", description="Show where the bot posts on this server, and any missing permissions")
    async def settings(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        await interaction.followup.send(await self._describe_settings(interaction.guild), ephemeral=True)

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild) -> None:
        self.db.delete_guild(guild.id)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        self.db.forget_channel(channel.id)

    @commands.Cog.listener()
    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) -> None:
        # The raw event also covers archived threads, which discord.py doesn't cache.
        self.db.forget_channel(payload.thread_id)
