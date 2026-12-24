"""The /ogs-admin slash commands: per-server setup, for people with Manage Server.

They're a separate top-level group because Discord can only hide whole commands
by permission, not single subcommands of /ogs. Server admins can change who sees
them in Server Settings > Integrations.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, List

import discord
from discord import app_commands
from discord.ext import commands

if TYPE_CHECKING:
    from .bot import OGSBot

log = logging.getLogger(__name__)

FEATURE_CHOICES = [
    app_commands.Choice(name="Game board", value="board"),
    app_commands.Choice(name="Game results", value="results"),
]


def missing_permissions(channel: discord.abc.GuildChannel, me: discord.Member) -> List[str]:
    """Name the permissions the bot lacks to post and edit embeds in a channel."""
    perms = channel.permissions_for(me)
    needed = {
        "View Channel": perms.view_channel,
        "Send Messages": perms.send_messages,
        "Embed Links": perms.embed_links,
    }
    return [name for name, granted in needed.items() if not granted]


def everyone_can_post(channel: discord.abc.GuildChannel) -> bool:
    return channel.permissions_for(channel.guild.default_role).send_messages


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
        self, interaction: discord.Interaction, channel: discord.TextChannel
    ) -> bool:
        """Reply and return False if the bot can't post in the channel."""
        missing = missing_permissions(channel, interaction.guild.me)
        if not missing:
            return True
        await interaction.response.send_message(
            f"The bot needs {', '.join(missing)} in {channel.mention}. Change that in the "
            "channel's permissions, then try again.",
            ephemeral=True,
        )
        return False

    @app_commands.command(name="board", description="Post the game board in a channel, and keep it up to date")
    @app_commands.describe(channel="Where to post it. Best a channel where only the bot can post.")
    async def board(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        if not await self._check_channel(interaction, channel):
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
            text += (
                "\n\n**Members can post there**, so the board will scroll out of sight. To "
                "keep it in view, deny Send Messages to @everyone in that channel. The bot "
                "won't post challenges there either way."
            )
        await interaction.followup.send(text, ephemeral=True)

    @app_commands.command(name="results", description="Post game results in a channel")
    @app_commands.describe(channel="Where to post them")
    async def results(self, interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        if not await self._check_channel(interaction, channel):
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

    @app_commands.command(name="settings", description="Show where the bot posts on this server")
    async def settings(self, interaction: discord.Interaction) -> None:
        settings = self.db.get_guild_settings(interaction.guild_id)

        def where(channel_id):
            return f"<#{channel_id}>" if channel_id else "off"

        await interaction.response.send_message(
            f"Game board: {where(settings.board_channel_id)}\n"
            f"Game results: {where(settings.results_channel_id)}",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_guild_remove(self, guild: discord.Guild) -> None:
        self.db.delete_guild(guild.id)

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        self.db.forget_channel(channel.id)
