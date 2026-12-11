"""The small web server that receives the OGS sign-in redirect."""

from __future__ import annotations

import html
import logging
from typing import Awaitable, Callable, Optional

from aiohttp import web

from .db import Database
from .ogs import OGSClient, OGSError

log = logging.getLogger(__name__)

CALLBACK_PATH = "/oauth/callback"

LinkedCallback = Callable[[int, str], Awaitable[None]]


def _page(title: str, message: str, status: int = 200) -> web.Response:
    body = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title></head>"
        "<body style='font-family: sans-serif; max-width: 32em; margin: 4em auto'>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p></body></html>"
    )
    return web.Response(text=body, content_type="text/html", status=status)


class OAuthServer:
    def __init__(
        self,
        db: Database,
        ogs: OGSClient,
        host: str,
        port: int,
        on_linked: Optional[LinkedCallback] = None,
    ) -> None:
        self.db = db
        self.ogs = ogs
        self.host = host
        self.port = port
        self.on_linked = on_linked
        self._runner: Optional[web.AppRunner] = None

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/", self.health)
        app.router.add_get(CALLBACK_PATH, self.callback)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        await web.TCPSite(self._runner, self.host, self.port).start()
        log.info("OAuth callback server listening on %s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()

    async def health(self, request: web.Request) -> web.Response:
        return web.Response(text="ok")

    async def callback(self, request: web.Request) -> web.Response:
        query = request.query
        if "error" in query:
            return _page(
                "Linking cancelled",
                "OGS did not grant access. Run /ogs link in Discord to try again.",
            )

        state = query.get("state")
        code = query.get("code")
        if not state or not code:
            return _page("Invalid request", "This page is only for OGS sign-in.", 400)

        discord_id = self.db.consume_oauth_state(state)
        if discord_id is None:
            return _page(
                "This link has expired",
                "Run /ogs link in Discord to get a fresh link.",
                400,
            )

        try:
            tokens = await self.ogs.exchange_code(code)
            me = await self.ogs.me(tokens.access_token)
        except OGSError:
            log.exception("OGS sign-in failed for Discord user %s", discord_id)
            return _page(
                "Something went wrong",
                "OGS sign-in failed. Run /ogs link in Discord to try again.",
                502,
            )

        username = str(me["username"])
        self.db.save_account(discord_id, int(me["id"]), username, tokens)
        log.info("Linked Discord user %s to OGS player %s", discord_id, username)

        if self.on_linked:
            try:
                await self.on_linked(discord_id, username)
            except Exception:
                log.exception("Could not notify Discord user %s", discord_id)

        return _page(
            "Account linked",
            f"Your Discord account is now linked to OGS player {username}. "
            "You can close this tab.",
        )
