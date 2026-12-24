"""Open challenges: games offered to anyone on a server, until someone accepts.

They stay in the bot, not on OGS. Accepting sends a normal direct challenge from
the offerer's account and accepts it with the acceptor's.
"""

from __future__ import annotations

from typing import Any, Optional

import discord

from .db import OpenChallenge
from .settings import describe_prefs, time_params

# Most open challenges one person can have on a server at once.
MAX_OPEN_PER_PLAYER = 3

# Offers are withdrawn by themselves after this long, in seconds.
OPEN_MAX_AGE = 24 * 3600
OPEN_MAX_AGE_CORRESPONDENCE = 7 * 24 * 3600


def is_expired(item: OpenChallenge, now: float) -> bool:
    correspondence = time_params(item.prefs)["speed"] == "correspondence"
    max_age = OPEN_MAX_AGE_CORRESPONDENCE if correspondence else OPEN_MAX_AGE
    return now - item.created_at > max_age


def open_text(item: OpenChallenge, ogs_username: Optional[str], note: Optional[str] = None) -> str:
    """The posted offer. A note (taken, withdrawn, expired) is added once it's closed."""
    who = f"<@{item.challenger_id}>" + (f" (**{ogs_username}**)" if ogs_username else "")
    text = (
        f"**Open challenge #{item.open_id}:** {who} is looking for a game on OGS. "
        "Anyone here who has linked OGS can take it.\n"
        f"{describe_prefs(item.prefs)}"
    )
    if note:
        return f"{text}\n**{note}**"
    return f"{text}\nTake it with **Accept**, or `/ogs accept {item.open_id}`."


class OpenButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"ogs:open:(?P<action>accept|withdraw):(?P<open_id>[0-9]+)",
):
    """Accept and Withdraw on an open challenge. Like CloseButton, survives restarts."""

    def __init__(self, open_id: int, action: str, disabled: bool = False) -> None:
        accept = action == "accept"
        super().__init__(
            discord.ui.Button(
                label="Accept" if accept else "Withdraw",
                style=discord.ButtonStyle.success if accept else discord.ButtonStyle.secondary,
                custom_id=f"ogs:open:{action}:{open_id}",
                disabled=disabled,
            )
        )
        self.open_id = open_id
        self.action = action

    @classmethod
    async def from_custom_id(
        cls, interaction: discord.Interaction, item: discord.ui.Item, match: Any
    ) -> "OpenButton":
        return cls(int(match["open_id"]), match["action"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("OGSCog")
        if self.action == "accept":
            await cog.accept_open(interaction, self.open_id)
        else:
            await cog.withdraw_open(interaction, self.open_id)


def open_view(open_id: int, closed: bool = False) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(OpenButton(open_id, "accept", disabled=closed))
    view.add_item(OpenButton(open_id, "withdraw", disabled=closed))
    return view
