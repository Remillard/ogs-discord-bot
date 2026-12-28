"""Check that the OGS challenge API works, with no Discord involved.

Uses the same OGS settings as the bot (.env). Steps:

  1. python scripts/try_challenge.py login
     Prints a sign-in link. After you allow access, your browser is sent to
     the redirect URI. Nothing needs to be listening there: copy the full URL
     from the address bar and paste it back here. The token is saved to
     .ogs_token.json (ignored by git).

  2. python scripts/try_challenge.py challenge SOME_OGS_USERNAME --dry-run
     Shows the request without sending it.

  3. python scripts/try_challenge.py challenge SOME_OGS_USERNAME --cancel
     Sends a real 9x9 unranked challenge, prints OGS's reply, then cancels it.
     Leave off --cancel to keep the challenge so the other player can accept it.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import aiohttp
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ogsbot.ogs import OGSClient, OGSError, TokenSet, parse_challenge_response  # noqa: E402
from ogsbot.settings import STONES, GamePrefs, build_challenge  # noqa: E402

TOKEN_FILE = Path(__file__).resolve().parent.parent / ".ogs_token.json"


def make_client(session: aiohttp.ClientSession) -> OGSClient:
    load_dotenv()
    missing = [n for n in ("OGS_CLIENT_ID", "OGS_CLIENT_SECRET", "OGS_REDIRECT_URI") if not os.environ.get(n)]
    if missing:
        raise SystemExit(f"Missing {', '.join(missing)} in .env")
    return OGSClient(
        session,
        os.environ.get("OGS_BASE_URL", "https://online-go.com"),
        os.environ["OGS_CLIENT_ID"],
        os.environ["OGS_CLIENT_SECRET"],
        os.environ["OGS_REDIRECT_URI"],
    )


async def login(ogs: OGSClient) -> None:
    state = secrets.token_urlsafe(16)
    print("Open this link and allow access:\n")
    print(ogs.authorize_url(state))
    redirected = input("\nPaste the full URL your browser was sent to: ").strip()
    query = parse_qs(urlparse(redirected).query)
    if query.get("state", [""])[0] != state:
        raise SystemExit("The state in that URL doesn't match. Start again.")
    if "code" not in query:
        raise SystemExit(f"No code in that URL: {query}")
    tokens = await ogs.exchange_code(query["code"][0])
    me = await ogs.me(tokens.access_token)
    TOKEN_FILE.write_text(json.dumps(tokens.__dict__))
    TOKEN_FILE.chmod(0o600)
    print(f"Signed in as {me.get('username')} (id {me.get('id')}). Token saved to {TOKEN_FILE}.")


async def challenge(ogs: OGSClient, args: argparse.Namespace) -> None:
    prefs = GamePrefs(size=args.size, time_control=args.time_control, handicap=args.handicap)
    body = build_challenge(prefs, "API test")

    if not TOKEN_FILE.exists():
        raise SystemExit("Run the login step first.")
    tokens = TokenSet(**json.loads(TOKEN_FILE.read_text()))

    player = await ogs.find_player(args.opponent)
    if not player:
        raise SystemExit(f"No OGS player named {args.opponent}")
    print(f"Found {player['username']} (id {player['id']}). Sending challenge...")

    response = await ogs.challenge_player(tokens.access_token, player["id"], body)
    print("OGS replied:")
    print(json.dumps(response, indent=2))
    challenge_id, game_id = parse_challenge_response(response)
    print(f"challenge id: {challenge_id}, game id: {game_id}")
    if game_id:
        print(f"Game page: {ogs.game_url(game_id)}")

    if challenge_id:
        # /ogs games counts on this: the challenge is there while open, and 404 after.
        await show_challenge(ogs, tokens.access_token, challenge_id)
    if args.cancel and challenge_id:
        await ogs.close_challenge(tokens.access_token, challenge_id)
        print("Challenge cancelled.")
        await show_challenge(ogs, tokens.access_token, challenge_id)
        if game_id:
            try:
                game = await ogs.get_game(game_id)
            except OGSError as exc:
                print(f"Game after cancelling: {exc.status} (OGS deletes it with the challenge)")
            else:
                print(f"Game after cancelling: started={game.get('started')}, ended={game.get('ended')}")


async def show_challenge(ogs: OGSClient, token: str, challenge_id: int) -> None:
    try:
        data = await ogs.get_challenge(token, challenge_id)
    except OGSError as exc:
        print(f"Looking up the challenge: {exc.status} (expected 404 once it's closed)")
        return
    print(f"Looking up the challenge: found, keys {sorted(data)}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login")
    ch = sub.add_parser("challenge")
    ch.add_argument("opponent", help="OGS username to challenge")
    ch.add_argument("--size", type=int, default=9, choices=(9, 13, 19))
    ch.add_argument("--time-control", default="correspondence")
    ch.add_argument("--handicap", default="none", choices=("none", "auto", *STONES))
    ch.add_argument("--dry-run", action="store_true", help="Print the request body only")
    ch.add_argument("--cancel", action="store_true", help="Cancel the challenge right after creating it")
    args = parser.parse_args()

    if args.command == "challenge" and args.dry_run:
        prefs = GamePrefs(size=args.size, time_control=args.time_control, handicap=args.handicap)
        print(json.dumps(build_challenge(prefs, "API test"), indent=2))
        return

    async with aiohttp.ClientSession(headers={"User-Agent": "discord-ogs-bot"}) as session:
        ogs = make_client(session)
        try:
            if args.command == "login":
                await login(ogs)
            else:
                await challenge(ogs, args)
        except OGSError as exc:
            raise SystemExit(str(exc))


if __name__ == "__main__":
    asyncio.run(main())
