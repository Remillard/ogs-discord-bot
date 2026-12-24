"""A small async client for the parts of the OGS API the bot uses.

OAuth2 endpoints are documented at https://docs.online-go.com/oauth2.html.
The REST paths match what the OGS web client calls.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlencode

import aiohttp

log = logging.getLogger(__name__)

SCOPES = "read write"


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: str
    expires_at: float

    @classmethod
    def from_response(cls, data: Dict[str, Any]) -> "TokenSet":
        return cls(
            access_token=data["access_token"],
            refresh_token=data.get("refresh_token", ""),
            expires_at=time.time() + float(data.get("expires_in", 0)),
        )


class OGSError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"OGS returned {status}: {message}")
        self.status = status
        self.message = message


def parse_challenge_response(data: Dict[str, Any]) -> Tuple[Optional[int], Optional[int]]:
    """Return (challenge_id, game_id) from a challenge POST response."""
    challenge_id = data.get("challenge")
    game = data.get("game")
    game_id = game.get("id") if isinstance(game, dict) else game
    return (
        int(challenge_id) if challenge_id is not None else None,
        int(game_id) if game_id is not None else None,
    )


class OGSClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        client_id: str = "",
        client_secret: str = "",
        redirect_uri: str = "",
    ) -> None:
        self.session = session
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri

    # OAuth2

    def authorize_url(self, state: str) -> str:
        query = urlencode(
            {
                "client_id": self.client_id,
                "response_type": "code",
                "redirect_uri": self.redirect_uri,
                "scope": SCOPES,
                "state": state,
            }
        )
        return f"{self.base_url}/oauth2/authorize/?{query}"

    async def exchange_code(self, code: str) -> TokenSet:
        return await self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
            }
        )

    async def refresh(self, refresh_token: str) -> TokenSet:
        return await self._token_request(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}
        )

    async def revoke(self, token: str) -> None:
        auth = aiohttp.BasicAuth(self.client_id, self.client_secret)
        async with self.session.post(
            f"{self.base_url}/oauth2/revoke_token/", data={"token": token}, auth=auth
        ) as resp:
            await self._read(resp)

    async def revoke_tokens(self, *tokens: str) -> None:
        """Revoke each token. Failures are logged, and don't stop the others."""
        for token in tokens:
            if not token:
                continue
            try:
                await self.revoke(token)
            except Exception:
                log.warning("Could not revoke an OGS token", exc_info=True)

    async def _token_request(self, data: Dict[str, str]) -> TokenSet:
        auth = aiohttp.BasicAuth(self.client_id, self.client_secret)
        async with self.session.post(
            f"{self.base_url}/oauth2/token/", data=data, auth=auth
        ) as resp:
            body = await self._read(resp)
        return TokenSet.from_response(body)

    # REST API

    async def me(self, token: str) -> Dict[str, Any]:
        return await self._api("GET", "me/", token)

    async def find_player(self, username: str) -> Optional[Dict[str, Any]]:
        data = await self._api("GET", "players", params={"username": username})
        for player in data.get("results", []):
            if str(player.get("username", "")).lower() == username.lower():
                return player
        return None

    async def challenge_player(
        self, token: str, player_id: int, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        return await self._api("POST", f"players/{int(player_id)}/challenge", token, body)

    async def close_challenge(self, token: str, challenge_id: int) -> None:
        """Cancel a challenge the token's owner sent, or decline one they received."""
        await self._api("DELETE", f"me/challenges/{int(challenge_id)}", token)

    async def accept_challenge(self, token: str, challenge_id: int) -> Dict[str, Any]:
        """Accept a challenge the token's owner received (as the OGS web client does)."""
        return await self._api("POST", f"me/challenges/{int(challenge_id)}/accept", token, {})

    async def get_game(self, game_id: int) -> Dict[str, Any]:
        """Fetch a game. Works without signing in, even before the challenge is accepted."""
        return await self._api("GET", f"games/{int(game_id)}")

    async def get_challenge(self, token: str, challenge_id: int) -> Dict[str, Any]:
        """Fetch a challenge the token's owner sent or received. 404 once it's closed."""
        return await self._api("GET", f"me/challenges/{int(challenge_id)}", token)

    def game_url(self, game_id: int) -> str:
        return f"{self.base_url}/game/{game_id}"

    async def _api(
        self,
        method: str,
        path: str,
        token: Optional[str] = None,
        body: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with self.session.request(
            method,
            f"{self.base_url}/api/v1/{path}",
            headers=headers,
            json=body,
            params=params,
        ) as resp:
            return await self._read(resp)

    @staticmethod
    async def _read(resp: aiohttp.ClientResponse) -> Dict[str, Any]:
        text = await resp.text()
        if resp.status >= 400:
            raise OGSError(resp.status, text[:500])
        if not text.strip():
            return {}
        try:
            data = json.loads(text)
        except ValueError:
            raise OGSError(resp.status, f"expected JSON, got: {text[:200]}")
        return data if isinstance(data, dict) else {"results": data}
