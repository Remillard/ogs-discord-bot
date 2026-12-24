"""The Discord bot: wires the database, OGS client, web server and commands together."""

from __future__ import annotations

import logging

import aiohttp
import discord
from discord.ext import commands

from .admin import AdminCog
from .board import Boards
from .commands import CloseButton, OGSCog
from .config import Config
from .db import Database
from .oauth_server import OAuthServer
from .open_challenges import OpenButton
from .ogs import OGSClient
from .poller import GamePoller
from .token_cipher import TokenCipher

log = logging.getLogger(__name__)


class OGSBot(commands.Bot):
    def __init__(self, config: Config) -> None:
        super().__init__(command_prefix=commands.when_mentioned, intents=discord.Intents.default())
        self.config = config
        self.online = False  # connected to Discord; is_ready() stays True after a drop

    async def setup_hook(self) -> None:
        cfg = self.config
        self.http_session = aiohttp.ClientSession(headers={"User-Agent": "discord-ogs-bot"})
        cipher = TokenCipher(cfg.token_encryption_key)
        self.db = Database(cfg.database_path, cipher, cfg.guild_id)
        log.info("Token encryption is %s", "on" if cipher.enabled else "off")
        self.ogs = OGSClient(
            self.http_session,
            cfg.ogs_base_url,
            cfg.ogs_client_id,
            cfg.ogs_client_secret,
            cfg.ogs_redirect_uri,
        )
        self.boards = Boards(self)
        ogs_cog = OGSCog(self)
        await self.add_cog(ogs_cog)
        await self.add_cog(AdminCog(self))
        self.poller = GamePoller(
            self.db, self.ogs, ogs_cog.token_for, self.boards, wait_ready=self.wait_until_ready
        )
        self.poller.start()
        self.add_dynamic_items(CloseButton, OpenButton)  # buttons posted before a restart

        self.oauth_server = OAuthServer(
            self.db,
            self.ogs,
            cfg.web_host,
            cfg.web_port,
            describe_user=self.describe_user,
            on_linked=self.notify_linked,
            is_online=lambda: self.online,
        )
        await self.oauth_server.start()

        if cfg.guild_id:
            # Guild commands show up immediately; global ones can take a while.
            guild = discord.Object(id=cfg.guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
        else:
            synced = await self.tree.sync()
        log.info("Synced %d command(s)", len(synced))

    async def describe_user(self, discord_id: int) -> str:
        """Name a user for the link confirmation page."""
        user = self.get_user(discord_id) or await self.fetch_user(discord_id)
        # Lead with the username: it's unique, while anyone can copy a display name.
        if user.global_name and user.global_name != user.name:
            return f"@{user.name} (display name: {user.global_name})"
        return f"@{user.name}"

    async def notify_linked(self, discord_id: int, username: str) -> None:
        user = self.get_user(discord_id) or await self.fetch_user(discord_id)
        await user.send(f"Your OGS account **{username}** is now linked.")

    async def on_ready(self) -> None:
        self.online = True
        log.info("Logged in as %s", self.user)

    async def on_resumed(self) -> None:
        self.online = True

    async def on_disconnect(self) -> None:
        self.online = False

    async def close(self) -> None:
        if hasattr(self, "poller"):
            await self.poller.stop()
        if hasattr(self, "oauth_server"):
            await self.oauth_server.stop()
        if hasattr(self, "http_session"):
            await self.http_session.close()
        if hasattr(self, "db"):
            self.db.close()
        await super().close()
