"""Open challenges: games offered to anyone on a server, until someone accepts.

They stay in the bot, not on OGS. Accepting sends a normal direct challenge from
the offerer's account and accepts it with the acceptor's.

Each offer is posted as one line, with no buttons: the board has the details,
and /ogs accept and /ogs withdraw take the number.
"""

from __future__ import annotations

from typing import Any, Optional

import discord

from .db import OpenChallenge
from .settings import VARIABLE, summarize_prefs, time_params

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
    """The one-line offer. A note (taken, withdrawn, expired) replaces the how-to once it's closed."""
    mention = f"<@{item.challenger_id}>"
    who = mention + (f" (**{ogs_username}**)" if ogs_username else "")
    text = (
        f"**Open challenge #{item.number}:** {who} offers "
        f"{summarize_prefs(item.prefs, mention)}."
    )
    if note:
        return f"{text} **{note}**"
    pick = " and pick the `handicap`" if item.prefs.handicap == VARIABLE else ""
    return f"{text} Take it with `/ogs accept {item.number}`{pick}."


class OpenButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"ogs:open:(?P<action>accept|withdraw):(?P<open_id>[0-9]+)",
):
    """Accept and Withdraw on offers posted before offers became one line, with no buttons.

    Kept registered so those buttons keep working until their offers close.
    """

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
        item = await cog.find_open(interaction, open_id=self.open_id)
        if item is None:
            return
        if self.action == "accept":
            await cog.accept_open(interaction, item)
        else:
            await cog.withdraw_open(interaction, item)

