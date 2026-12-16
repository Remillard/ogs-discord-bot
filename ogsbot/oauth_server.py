"""The small web server for the OGS sign-in redirect and the bot's status.

Signing in doesn't link anything by itself. The callback shows which OGS and
Discord accounts would be linked, and only a click on that page saves the link.
Otherwise someone could send their own /ogs link URL to another person and get
that person's OGS account linked to their Discord account.
"""

from __future__ import annotations

import html
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Awaitable, Callable, Dict, Optional

from aiohttp import web

from .db import Database
from .ogs import OGSClient, OGSError, TokenSet

log = logging.getLogger(__name__)

CALLBACK_PATH = "/oauth/callback"
STATUS_PATH = "/status"

# How long someone has to confirm after signing in.
CONFIRM_MAX_AGE = 10 * 60

LinkedCallback = Callable[[int, str], Awaitable[None]]
DescribeUser = Callable[[int], Awaitable[str]]

PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    # No scripts, and no showing the page in a frame (which could disguise the button).
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Frame-Options": "DENY",
}


@dataclass(frozen=True)
class PendingLink:
    """A finished OGS sign-in waiting for its owner to confirm the link."""

    discord_id: int
    guild_id: Optional[int]  # the server /ogs link was run on, if any
    ogs_id: int
    ogs_username: str
    tokens: TokenSet
    expires_at: float


def _page(title: str, message: str, status: int = 200, extra_html: str = "") -> web.Response:
    """Build a page. title and message are escaped; extra_html is not."""
    body = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title></head>"
        "<body style='font-family: sans-serif; max-width: 32em; margin: 4em auto'>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p>{extra_html}</body></html>"
    )
    return web.Response(
        text=body, content_type="text/html", status=status, headers=PAGE_HEADERS
    )


def _confirm_page(discord_name: str, ogs_username: str, token: str) -> web.Response:
    form = (
        f"<p>OGS account: <strong>{html.escape(ogs_username)}</strong><br>"
        f"Discord account: <strong>{html.escape(discord_name)}</strong></p>"
        "<p>If that isn't your Discord account, or someone else sent you this link, "
        "choose Cancel. Linking lets that Discord user send challenges from your "
        "OGS account.</p>"
        f"<form method='post' action='{CALLBACK_PATH}'>"
        f"<input type='hidden' name='token' value='{html.escape(token)}'>"
        "<button name='action' value='confirm'>Link these accounts</button> "
        "<button name='action' value='cancel'>Cancel</button></form>"
    )
    return _page("Link these accounts?", "Check that both accounts are yours.", extra_html=form)


class OAuthServer:
    def __init__(
        self,
        db: Database,
        ogs: OGSClient,
        host: str,
        port: int,
        describe_user: DescribeUser,
        on_linked: Optional[LinkedCallback] = None,
        is_online: Callable[[], bool] = lambda: False,
    ) -> None:
        self.db = db
        self.ogs = ogs
        self.host = host
        self.port = port
        self.describe_user = describe_user
        self.on_linked = on_linked
        self.is_online = is_online
        # In memory only, so unconfirmed tokens are never written to disk.
        self._pending: Dict[str, PendingLink] = {}
        self._runner: Optional[web.AppRunner] = None

    def make_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/", self.health)
        app.router.add_get(STATUS_PATH, self.status)
        # allow_head=False: a HEAD request must not use up a sign-in.
        app.router.add_get(CALLBACK_PATH, self.callback, allow_head=False)
        # Same path as the callback, so a web server in front needs only one rule.
        app.router.add_post(CALLBACK_PATH, self.confirm)
        return app

    async def start(self) -> None:
        # No request log: the callback URL contains the OAuth code.
        self._runner = web.AppRunner(self.make_app(), access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, self.host, self.port).start()
        log.info("OAuth callback server listening on %s:%s", self.host, self.port)

    async def stop(self) -> None:
        if self._runner:
            await self._runner.cleanup()

    async def health(self, request: web.Request) -> web.Response:
        return web.Response(text="ok")

    async def status(self, request: web.Request) -> web.Response:
        """Tell the help page whether the bot is connected to Discord."""
        return web.json_response(
            {"online": self.is_online()}, headers={"Cache-Control": "no-store"}
        )

    def _take_pending(self, token: str) -> Optional[PendingLink]:
        """Remove and return a pending link, or None if unknown or expired."""
        self._drop_expired()
        return self._pending.pop(token, None)

    def _drop_expired(self) -> None:
        now = time.time()
        self._pending = {t: p for t, p in self._pending.items() if p.expires_at > now}

    async def callback(self, request: web.Request) -> web.Response:
        """Finish the OGS sign-in and ask for confirmation. Saves nothing."""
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

        request_info = self.db.consume_oauth_state(state)
        if request_info is None:
            return _page(
                "This link has expired",
                "Run /ogs link in Discord to get a fresh link.",
                400,
            )

        discord_id, guild_id = request_info

        try:
            discord_name = await self.describe_user(discord_id)
        except Exception:
            # Without the name, the person can't tell whose account this is.
            log.exception("Could not look up a Discord user")
            return _page(
                "Something went wrong",
                "Discord didn't respond. Run /ogs link in Discord to try again.",
                502,
            )

        try:
            tokens = await self.ogs.exchange_code(code)
            me = await self.ogs.me(tokens.access_token)
        except OGSError:
            log.exception("OGS sign-in failed")
            return _page(
                "Something went wrong",
                "OGS sign-in failed. Run /ogs link in Discord to try again.",
                502,
            )

        username = str(me["username"])
        self._drop_expired()
        token = secrets.token_urlsafe(32)
        self._pending[token] = PendingLink(
            discord_id, guild_id, int(me["id"]), username, tokens, time.time() + CONFIRM_MAX_AGE
        )
        return _confirm_page(discord_name, username, token)

    async def confirm(self, request: web.Request) -> web.Response:
        """Handle the confirmation page's buttons."""
        form = await request.post()
        pending = self._take_pending(str(form.get("token", "")))
        if pending is None:
            return _page(
                "This page has expired",
                "Run /ogs status in Discord to see whether your account is linked, "
                "or /ogs link to get a fresh link.",
                400,
            )
        if form.get("action") != "confirm":
            await self.ogs.revoke_tokens(
                pending.tokens.access_token, pending.tokens.refresh_token
            )
            return _page("Linking cancelled", "Nothing was linked. You can close this tab.")

        discord_id, username = pending.discord_id, pending.ogs_username
        first_link = self.db.get_account(discord_id) is None
        self.db.save_account(discord_id, pending.ogs_id, username, pending.tokens)
        # Signing in again must not change who can challenge them.
        if first_link and pending.guild_id is not None:
            self.db.opt_in(discord_id, pending.guild_id)
        # No names or IDs in the log: /ogs unlink couldn't remove them.
        log.info("Linked an account")

        if self.on_linked:
            try:
                await self.on_linked(discord_id, username)
            except Exception:
                log.exception("Could not notify a user that they were linked")

        return _page(
            "Account linked",
            f"Your Discord account is now linked to OGS player {username}. "
            "You can close this tab.",
        )
