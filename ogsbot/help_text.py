"""Text for /ogs help and /ogs-admin help.

The command lists are built from the commands themselves, so they can't go stale.
"""

from __future__ import annotations

from typing import Iterable

import discord
from discord import app_commands

HELP_URL = "https://nigiri.cc/"

PLAYER_STEPS = (
    "1. Run `/ogs link`, sign in to OGS and confirm.\n"
    "2. Run `/ogs challenge` and pick another linked player, or `/ogs open` to offer "
    "a game to anyone here.\n"
    "3. Play on OGS. `/ogs games` lists this server's games.\n\n"
    "Set your usual board size, time and rules with `/ogs prefs`. If you linked on "
    "another server, run `/ogs available` so people here can challenge you."
)

ADMIN_STEPS = (
    "Players can already use `/ogs`; everything here is optional.\n"
    "1. Go to the channel, thread or forum post where you want the game board, and run "
    "`/ogs-admin board` there. Best is a channel where only the bot can post.\n"
    "2. Do the same with `/ogs-admin results` for game results.\n\n"
    "Leave `channel` empty to use the place you're in. Discord's channel list may not "
    "offer threads and forum posts."
)


def list_commands(group: str, commands: Iterable[app_commands.Command]) -> str:
    return "\n".join(f"`/{group} {command.name}`: {command.description}" for command in commands)


def help_embed(title: str, steps: str, commands: str) -> discord.Embed:
    embed = discord.Embed(title=title, description=f"{steps}\n\n**Commands**\n{commands}")
    embed.add_field(name="More help", value=HELP_URL, inline=False)
    return embed
