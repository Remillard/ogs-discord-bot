"""Follow games on OGS: notice accepts, declines and results for every server.

One asyncio task does it all. It wakes every TICK seconds, picks the games due
for a check (most overdue first), and checks a few at a time. A global budget
caps the checks per minute, so with many games each is checked a little later
instead of OGS getting more requests. If OGS answers 429 (too many requests),
the poller pauses, for longer each time it happens again.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Dict, Optional, Set, Tuple

import aiohttp

from .db import Account, Challenge, Database
from .games import (
    FINISHED,
    LISTED,
    PENDING,
    due_games,
    game_state,
    render_result,
    winner_of,
)
from .ogs import OGSClient, OGSError
from .open_challenges import is_expired

if TYPE_CHECKING:
    from .board import Boards

log = logging.getLogger(__name__)

TICK = 5  # seconds between rounds
CHECKS_PER_MINUTE = 60  # every server together; a check is one or two OGS requests
CHECKS_AT_ONCE = 4
BACKOFF_FIRST = 60  # seconds to pause after a 429, doubling each time in a row
BACKOFF_MAX = 15 * 60
BACKLOG_LOG_EVERY = 10 * 60  # how often to log that the budget can't keep up


class CantCheck(Exception):
    """The challenger's sign-in can't be used, so the challenge can't be looked up."""


@dataclass
class Outcome:
    changed: bool = False  # the board would look different
    throttled: bool = False  # OGS asked us to slow down


class GamePoller:
    def __init__(
        self,
        db: Database,
        ogs: OGSClient,
        token_for: Callable[[Account], Awaitable[str]],
        boards: "Boards",
        wait_ready: Optional[Callable[[], Awaitable[Any]]] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.db = db
        self.ogs = ogs
        self.token_for = token_for  # renews the sign-in when due (OGSCog.token_for)
        self.boards = boards
        self.wait_ready = wait_ready
        self.clock = clock
        self.paused_until = 0.0
        self.backoff = BACKOFF_FIRST
        self._last_backlog_log = 0.0
        self._task: Optional[asyncio.Task] = None

    def start(self) -> None:
        # Keep a reference: asyncio only holds weak ones, so an unreferenced task
        # can be garbage collected while it runs.
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        if self.wait_ready:
            await self.wait_ready()  # boards need Discord's channel cache
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("Checking games failed")
            await asyncio.sleep(TICK)

    async def tick(self) -> None:
        """Check the games that are due, within this round's share of the budget."""
        now = self.clock()
        await self.expire_open(now)  # no OGS requests, so not paused by a 429
        if now < self.paused_until:
            return
        due = due_games(self.db.list_tracked(LISTED), now)
        budget = max(1, CHECKS_PER_MINUTE * TICK // 60)
        if len(due) > budget and now - self._last_backlog_log >= BACKLOG_LOG_EVERY:
            self._last_backlog_log = now
            log.info("%d games due for a check; checking %d every %ds", len(due), budget, TICK)
        batch = due[:budget]
        if not batch:
            return

        # gather runs the checks side by side; the semaphore caps how many wait on OGS.
        limit = asyncio.Semaphore(CHECKS_AT_ONCE)

        async def limited(challenge: Challenge) -> Tuple[Challenge, Outcome]:
            async with limit:
                return challenge, await self.check(challenge)

        results = await asyncio.gather(*(limited(c) for c in batch))
        changed: Set[int] = {c.guild_id for c, o in results if o.changed and c.guild_id}
        for guild_id in changed:
            await self.boards.update(guild_id)

        if any(o.throttled for _, o in results):
            self.paused_until = self.clock() + self.backoff
            log.warning("OGS asked to slow down; pausing checks for %ds", self.backoff)
            self.backoff = min(self.backoff * 2, BACKOFF_MAX)
        else:
            self.backoff = BACKOFF_FIRST

    async def expire_open(self, now: float) -> None:
        """Withdraw open challenges nobody took in time, and free the numbers of old ones."""
        self.db.purge_closed_open(now)
        guilds: Set[int] = set()
        for item in self.db.list_open():
            if is_expired(item, now) and self.db.take_open(item.open_id):
                await self.boards.close_open_message(item, "Expired: nobody took it in time.")
                guilds.add(item.guild_id)
        for guild_id in guilds:
            await self.boards.update(guild_id)

    async def check(self, challenge: Challenge) -> Outcome:
        """Fetch one challenge's state from OGS and act on it. Never raises."""
        try:
            state, game = await self._fetch_state(challenge)
        except (CantCheck, OGSError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
            log.warning("Checking challenge %s failed: %r", challenge.challenge_id, exc)
            # Keep the state, and wait the usual time before trying again.
            self.db.set_game_state(challenge.challenge_id, challenge.state, self.clock())
            return Outcome(throttled=isinstance(exc, OGSError) and exc.status == 429)

        if state is None:  # declined or cancelled on OGS
            self.db.delete_challenge(challenge.challenge_id)
            return Outcome(changed=True)
        if state == FINISHED:
            await self.boards.post_result(challenge.guild_id, self._result_text(challenge, game))
            self.db.delete_challenge(challenge.challenge_id)
            return Outcome(changed=True)
        self.db.set_game_state(challenge.challenge_id, state, self.clock())
        return Outcome(changed=state != challenge.state)

    async def _fetch_state(
        self, challenge: Challenge
    ) -> Tuple[Optional[str], Dict[str, Any]]:
        """Return (state, game), with state None if it was declined or cancelled."""
        if challenge.state == PENDING:
            # While the challenge is open, OGS still has it; that's one request.
            account = self.db.get_account(challenge.challenger_id)
            if account is None:
                raise CantCheck("challenger not linked")
            try:
                token = await self.token_for(account)
            except Exception as exc:  # NeedsRelink, or OGS unreachable while renewing
                raise CantCheck(type(exc).__name__) from exc
            try:
                await self.ogs.get_challenge(token, challenge.challenge_id)
                return PENDING, {}
            except OGSError as exc:
                if exc.status != 404:
                    raise
            # Closed: accepted if the game has started, otherwise declined or cancelled.
        if not challenge.game_id:
            return None, {}
        try:
            game = await self.ogs.get_game(challenge.game_id)
        except OGSError as exc:
            if exc.status == 404:
                return None, {}
            raise
        state = game_state(game)
        return (None if state == PENDING else state), game

    def _result_text(self, challenge: Challenge, game: Dict[str, Any]) -> str:
        winner = winner_of(game)
        winner_id = None
        for discord_id in (challenge.challenger_id, challenge.opponent_id):
            account = self.db.get_account(discord_id)
            if winner is not None and account and account.ogs_id == winner:
                winner_id = discord_id
        return render_result(challenge, game, winner_id, self.ogs.game_url)
