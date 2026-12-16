"""The /ogs slash commands."""

from __future__ import annotations

import asyncio
import enum
import logging
import math
import time
from typing import TYPE_CHECKING, Any, Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from .cooldown import Cooldown
from .db import Account, Challenge
from .ogs import OGSError, parse_challenge_response
from .settings import (
    BOARD_SIZES,
    CHALLENGE_COOLDOWN,
    COLORS,
    CUSTOM,
    RULE_LABELS,
    TIME_CONTROLS,
    GamePrefs,
    build_challenge,
    describe_defaults,
    describe_prefs,
    describe_time_control,
    time_overrides,
)

if TYPE_CHECKING:
    from .bot import OGSBot

log = logging.getLogger(__name__)

# Renew a sign-in when it has less than this long left. OGS sign-ins last 30 days,
# so this renews at most daily, and anyone active once a month stays linked.
REFRESH_MARGIN = 29 * 24 * 3600


class CloseResult(enum.Enum):
    """How cancelling or declining went. Except for CLOSED, the value is the reply."""

    CLOSED = "closed"
    UNKNOWN = (
        "The bot has no record of this challenge any more. If it's still open, "
        "you can cancel or decline it on OGS."
    )
    GONE = "This challenge is no longer open on OGS."  # accepted, declined or cancelled
    NOT_LINKED = "Your OGS account is no longer linked, so use OGS to close this challenge."
    NEEDS_RELINK = "Your OGS sign-in has expired. Run `/ogs link` again, or use OGS instead."
    FAILED = "OGS couldn't close the challenge. Try again, or use OGS instead."


SIZE_CHOICES = [app_commands.Choice(name=f"{s}×{s}", value=s) for s in BOARD_SIZES]
RULES_CHOICES = [app_commands.Choice(name=label, value=key) for key, label in RULE_LABELS.items()]
TIME_CHOICES = [
    app_commands.Choice(name=f"{key.title()}: {describe_time_control(key)}", value=key)
    for key in TIME_CONTROLS
]
TIME_CHOICES.append(
    app_commands.Choice(name="Custom: your saved time, or fill in custom_time", value=CUSTOM)
)
COLOR_CHOICES = [app_commands.Choice(name=c.title(), value=c) for c in COLORS]
HANDICAP_CHOICES = [
    app_commands.Choice(name="Even game", value="none"),
    app_commands.Choice(name="Automatic (by rank)", value="auto"),
]

GAME_OPTION_DESCRIPTIONS = {
    "size": "Board size",
    "rules": "Rule set (decides how the game is scored)",
    "time_control": "Time control",
    "custom_time": "Your own time control, like 30m+10s, 20m+5x30s or 20m+10m/25",
    "ranked": "Whether the game counts toward ratings",
    "color": "Your stone color",
    "handicap": "Even game or automatic handicap",
}


def game_options(func: Any) -> Any:
    """Attach the shared game option choices and descriptions to a command."""
    func = app_commands.describe(**GAME_OPTION_DESCRIPTIONS)(func)
    return app_commands.choices(
        size=SIZE_CHOICES,
        rules=RULES_CHOICES,
        time_control=TIME_CHOICES,
        color=COLOR_CHOICES,
        handicap=HANDICAP_CHOICES,
    )(func)


def _value(choice: Optional[app_commands.Choice]) -> Any:
    return choice.value if choice is not None else None


class NeedsRelink(Exception):
    pass


class CloseButton(
    discord.ui.DynamicItem[discord.ui.Button], template=r"ogs:close:(?P<challenge_id>[0-9]+)"
):
    """The Cancel / decline button.

    The challenge ID is part of the button itself, and the rest comes from the
    database, so buttons keep working after the bot restarts. The bot registers
    this class at startup (add_dynamic_items in bot.py).
    """

    def __init__(self, challenge_id: int, disabled: bool = False) -> None:
        super().__init__(
            discord.ui.Button(
                label="Cancel / decline",
                style=discord.ButtonStyle.danger,
                custom_id=f"ogs:close:{challenge_id}",
                disabled=disabled,
            )
        )
        self.challenge_id = challenge_id

    @classmethod
    async def from_custom_id(
        cls, interaction: discord.Interaction, item: discord.ui.Item, match: Any
    ) -> "CloseButton":
        return cls(int(match["challenge_id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog(OGSCog.__cog_name__)
        await cog.handle_close(interaction, self.challenge_id)


def challenge_view(
    challenge_id: int, game_url: Optional[str], closed: bool = False
) -> discord.ui.View:
    """Build the buttons for a posted challenge."""
    view = discord.ui.View(timeout=None)
    view.add_item(CloseButton(challenge_id, disabled=closed))
    if game_url:
        view.add_item(discord.ui.Button(label="Open on OGS", url=game_url))
    return view


class OGSCog(commands.GroupCog, group_name="ogs", group_description="Play Go on online-go.com"):
    def __init__(self, bot: "OGSBot") -> None:
        self.bot = bot
        self.challenge_cooldown = Cooldown(CHALLENGE_COOLDOWN)
        self._refresh_lock = asyncio.Lock()
        super().__init__()

    @property
    def db(self):
        return self.bot.db

    @property
    def ogs(self):
        return self.bot.ogs

    async def token_for(self, account: Account) -> str:
        """Return a usable access token, renewing the sign-in first if it is due."""
        if account.expires_at - time.time() > REFRESH_MARGIN:
            return account.access_token
        # A refresh token may only work once, so two commands must not both use it.
        async with self._refresh_lock:
            current = self.db.get_account(account.discord_id)
            if current is None:
                raise NeedsRelink()
            if current.expires_at - time.time() > REFRESH_MARGIN:
                return current.access_token  # another command just renewed it
            try:
                tokens = await self.ogs.refresh(current.refresh_token)
            except (OGSError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                log.warning("Token refresh failed: %s", exc)
                if current.expires_at > time.time():
                    return current.access_token  # still good, so try again next time
                if isinstance(exc, OGSError):
                    raise NeedsRelink() from exc
                raise
            self.db.update_tokens(current.discord_id, tokens)
            return tokens.access_token

    @app_commands.command(name="link", description="Link your OGS account so the bot can send challenges for you")
    async def link(self, interaction: discord.Interaction) -> None:
        state = self.db.create_oauth_state(interaction.user.id, interaction.guild_id)
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Sign in to OGS", url=self.ogs.authorize_url(state)))
        await interaction.response.send_message(
            "Sign in to OGS and allow access so the bot can send challenges from your "
            "account, then confirm on the page that follows. This link is just for you, "
            "so don't share it. It works for 15 minutes.\n"
            "The first time you link, people on the server where you ran this can "
            "challenge you. On any other server, run `/ogs available` there.",
            view=view,
            ephemeral=True,
        )

    @app_commands.command(name="unlink", description="Unlink OGS and delete everything the bot has saved about you")
    async def unlink(self, interaction: discord.Interaction) -> None:
        account = self.db.get_account(interaction.user.id)
        self.db.delete_user(interaction.user.id)
        if not account:
            await interaction.response.send_message(
                "You don't have an OGS account linked. Anything else the bot had saved "
                "about you is deleted.",
                ephemeral=True,
            )
            return
        # OGS may take longer than the 3 seconds Discord allows for a first reply.
        await interaction.response.defer(ephemeral=True)
        await self.ogs.revoke_tokens(account.access_token, account.refresh_token)
        await interaction.followup.send(
            f"Unlinked OGS player **{account.ogs_username}** and deleted everything the bot "
            "had saved about you. Challenges that are still open stay open on OGS.",
            ephemeral=True,
        )

    @app_commands.command(name="status", description="Show your linked OGS account and game preferences")
    async def status(self, interaction: discord.Interaction) -> None:
        account = self.db.get_account(interaction.user.id)
        if not account and not self.db.has_prefs(interaction.user.id):
            # Showing the standard game here would look like something saved about them.
            await interaction.response.send_message(
                "No OGS account linked, and no settings saved. Run `/ogs link` to get started.",
                ephemeral=True,
            )
            return
        linked = f"Linked to OGS player **{account.ogs_username}**." if account else "No OGS account linked yet. Run `/ogs link`."
        prefs = self.db.get_prefs(interaction.user.id)
        lines = [linked]
        if account:
            lines.append(self._describe_availability(interaction))
        lines.append(f"Your default game: {describe_defaults(prefs)}")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    def _describe_availability(self, interaction: discord.Interaction) -> str:
        if interaction.guild_id is None:
            return "Run this on a server to see whether people there can challenge you."
        available = self.db.get_availability(interaction.user.id, interaction.guild_id)
        if available is None:
            return (
                "You haven't opted in on this server, so nobody here can challenge you. "
                "Run `/ogs available` to change that."
            )
        return f"You're **{'available' if available else 'unavailable'}** for challenges on this server."

    @app_commands.command(name="available", description="Let people challenge you on this server")
    @app_commands.describe(everywhere="Also apply to the other servers where you've opted in")
    async def available(self, interaction: discord.Interaction, everywhere: bool = False) -> None:
        if not await self._check_availability_command(interaction, everywhere):
            return
        user_id = interaction.user.id
        if interaction.guild_id is not None:
            self.db.opt_in(user_id, interaction.guild_id)
        if everywhere:
            self.db.set_availability(user_id, True)
            where = "every server where you've opted in"
        else:
            where = "this server"
        await interaction.response.send_message(
            f"You're now **available** for challenges on {where}.", ephemeral=True
        )

    @app_commands.command(name="unavailable", description="Stop people challenging you on this server")
    @app_commands.describe(everywhere="Also apply to the other servers where you've opted in")
    async def unavailable(self, interaction: discord.Interaction, everywhere: bool = False) -> None:
        if not await self._check_availability_command(interaction, everywhere):
            return
        # Without an opt-in there is nothing to change: nobody can challenge them anyway.
        self.db.set_availability(
            interaction.user.id, False, None if everywhere else interaction.guild_id
        )
        where = "any server" if everywhere else "this server"
        await interaction.response.send_message(
            f"You're now **unavailable** for challenges on {where}. You can still challenge "
            "others, and challenges already sent stay open.",
            ephemeral=True,
        )

    async def _check_availability_command(
        self, interaction: discord.Interaction, everywhere: bool
    ) -> bool:
        """Reply and return False if an availability command can't be used here."""
        if not self.db.get_account(interaction.user.id):
            message = "Link your OGS account first with `/ogs link`."
        elif interaction.guild_id is None and not everywhere:
            message = "Run this on a server, or set `everywhere` to True."
        else:
            return True
        await interaction.response.send_message(message, ephemeral=True)
        return False

    @app_commands.command(name="prefs", description="Set your default game settings")
    @game_options
    async def prefs(
        self,
        interaction: discord.Interaction,
        size: Optional[app_commands.Choice[int]] = None,
        rules: Optional[app_commands.Choice[str]] = None,
        time_control: Optional[app_commands.Choice[str]] = None,
        custom_time: Optional[str] = None,
        ranked: Optional[bool] = None,
        color: Optional[app_commands.Choice[str]] = None,
        handicap: Optional[app_commands.Choice[str]] = None,
    ) -> None:
        current = self.db.get_prefs(interaction.user.id)
        updated = current.with_overrides(
            size=_value(size),
            rules=_value(rules),
            **time_overrides(_value(time_control), custom_time),
            ranked=ranked,
            color=_value(color),
            handicap=_value(handicap),
        )
        if updated != current:
            self.db.save_prefs(interaction.user.id, updated)
            heading = "Saved. Your default game is now:"
        else:
            heading = "Your default game:"
        await interaction.response.send_message(
            f"{heading} {describe_defaults(updated)}", ephemeral=True
        )

    @app_commands.command(name="challenge", description="Challenge another player to a game on OGS")
    @app_commands.describe(opponent="Who to challenge", name="Game name shown on OGS")
    @game_options
    async def challenge(
        self,
        interaction: discord.Interaction,
        opponent: discord.Member,
        size: Optional[app_commands.Choice[int]] = None,
        rules: Optional[app_commands.Choice[str]] = None,
        time_control: Optional[app_commands.Choice[str]] = None,
        custom_time: Optional[str] = None,
        ranked: Optional[bool] = None,
        color: Optional[app_commands.Choice[str]] = None,
        handicap: Optional[app_commands.Choice[str]] = None,
        name: Optional[str] = None,
    ) -> None:
        user = interaction.user
        if opponent.id == user.id or opponent.bot:
            await interaction.response.send_message("Pick another player to challenge.", ephemeral=True)
            return

        account = self.db.get_account(user.id)
        if not account:
            await interaction.response.send_message(
                "Link your OGS account first with `/ogs link`.", ephemeral=True
            )
            return
        opponent_account = self.db.get_account(opponent.id)
        available = self.db.get_availability(opponent.id, interaction.guild_id)
        if not opponent_account or available is None:
            # One reply for both, so it doesn't reveal a link made on another server.
            await interaction.response.send_message(
                f"{opponent.display_name} can't be challenged on this server yet. They need to "
                "run `/ogs link`, or `/ogs available` here if they've already linked.",
                ephemeral=True,
            )
            return
        if not available:
            await interaction.response.send_message(
                f"{opponent.display_name} isn't taking challenges on this server right now.",
                ephemeral=True,
            )
            return

        prefs = self.db.get_prefs(user.id).with_overrides(
            size=_value(size),
            rules=_value(rules),
            **time_overrides(_value(time_control), custom_time),
            ranked=ranked,
            color=_value(color),
            handicap=_value(handicap),
        )
        # Start the wait before the first await, so two quick commands can't both pass.
        wait = self.challenge_cooldown.try_start(user.id)
        if wait:
            await interaction.response.send_message(
                f"You just sent a challenge. Try again in {math.ceil(wait)}s.", ephemeral=True
            )
            return
        await interaction.response.defer(thinking=True)

        try:
            token = await self.token_for(account)
        except NeedsRelink:
            self.challenge_cooldown.release(user.id)
            await interaction.followup.send(
                "Your OGS sign-in has expired. Run `/ogs link` again.", ephemeral=True
            )
            return

        body = build_challenge(prefs, name or f"{user.display_name} vs {opponent.display_name}")
        try:
            response = await self.ogs.challenge_player(token, opponent_account.ogs_id, body)
        except OGSError as exc:
            self.challenge_cooldown.release(user.id)
            log.warning("Challenge failed: %s", exc)
            await interaction.followup.send(
                f"OGS rejected the challenge ({exc.status}): {exc.message[:300]}",
                ephemeral=True,
            )
            return

        challenge_id, game_id = parse_challenge_response(response)
        log.info("Challenge response: %s", response)
        game_url = self.ogs.game_url(game_id) if game_id else None
        if challenge_id is not None:
            self.db.record_challenge(
                Challenge(
                    challenge_id,
                    game_id,
                    user.id,
                    opponent.id,
                    interaction.channel_id,
                    interaction.guild_id,
                )
            )

        text = (
            f"{user.mention} (**{account.ogs_username}**) challenged "
            f"{opponent.mention} (**{opponent_account.ogs_username}**) on OGS.\n"
            f"{describe_prefs(prefs)}\n"
            f"{opponent.display_name}, accept it from your OGS notifications"
            + (f" or at {game_url}" if game_url else "")
            + "."
        )
        view = (
            challenge_view(challenge_id, game_url)
            if challenge_id is not None
            else discord.utils.MISSING
        )
        await interaction.followup.send(text, view=view)

    async def handle_close(self, interaction: discord.Interaction, challenge_id: int) -> None:
        """Respond to a press of the Cancel / decline button."""
        user = interaction.user
        challenge = self.db.get_challenge(challenge_id)
        if challenge is None:
            await interaction.response.send_message(CloseResult.UNKNOWN.value, ephemeral=True)
            return
        if user.id not in (challenge.challenger_id, challenge.opponent_id):
            await interaction.response.send_message(
                "Only the two players can cancel or decline this challenge.", ephemeral=True
            )
            return
        await interaction.response.defer()
        result = await self.close_challenge(user.id, challenge_id)
        if result is CloseResult.CLOSED:
            verb = "Cancelled" if user.id == challenge.challenger_id else "Declined"
            note = f"{verb} by {user.display_name}."
        elif result is CloseResult.GONE:
            note = result.value
        else:
            await interaction.followup.send(result.value, ephemeral=True)
            return
        game_url = self.ogs.game_url(challenge.game_id) if challenge.game_id else None
        await interaction.edit_original_response(
            content=f"{interaction.message.content}\n**{note}**",
            view=challenge_view(challenge_id, game_url, closed=True),
        )

    async def close_challenge(self, discord_id: int, challenge_id: int) -> CloseResult:
        """Cancel or decline a challenge, using the OGS account of whoever asked."""
        account = self.db.get_account(discord_id)
        if not account:
            return CloseResult.NOT_LINKED
        try:
            token = await self.token_for(account)
            await self.ogs.close_challenge(token, challenge_id)
        except NeedsRelink:
            return CloseResult.NEEDS_RELINK
        except OGSError as exc:
            if exc.status != 404:
                log.warning("Closing challenge %s failed: %s", challenge_id, exc)
                return CloseResult.FAILED
            result = CloseResult.GONE
        else:
            result = CloseResult.CLOSED
        self.db.delete_challenge(challenge_id)
        return result

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        original = getattr(error, "original", error)
        if isinstance(original, ValueError):
            message = str(original)
        else:
            log.exception("Command failed", exc_info=original)
            message = "Something went wrong running that command."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
