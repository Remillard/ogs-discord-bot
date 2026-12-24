import asyncio
import unittest
from unittest import mock

from ogsbot import poller as poller_module
from ogsbot.db import Database
from ogsbot.games import (
    CHECK_CORRESPONDENCE_GAME,
    CHECK_LIVE,
    CHECK_OLD_CHALLENGE,
    PENDING,
    UNDERWAY,
    check_interval,
    due_games,
    render_result,
    winner_of,
)
from ogsbot.ogs import OGSError, TokenSet
from ogsbot.poller import BACKOFF_FIRST, CHECKS_AT_ONCE, GamePoller

from tests.test_games import GUILD, challenge, url

NOW = 1_000_000.0


class ScheduleTests(unittest.TestCase):
    def test_intervals(self):
        self.assertEqual(check_interval(challenge(1, UNDERWAY), 0), CHECK_LIVE)
        self.assertEqual(check_interval(challenge(1, UNDERWAY, speed="correspondence"), 0),
                         CHECK_CORRESPONDENCE_GAME)
        self.assertEqual(check_interval(challenge(1), 2 * 86400), CHECK_OLD_CHALLENGE)
        self.assertEqual(check_interval(challenge(1, speed=None), 0), CHECK_LIVE)

    def test_most_overdue_first(self):
        tracked = [
            (challenge(1, UNDERWAY, checked_at=NOW - 70), NOW),  # 10 s overdue
            (challenge(2, UNDERWAY, checked_at=NOW - 30), NOW),  # not due
            (challenge(3, UNDERWAY, checked_at=None), NOW),  # never checked
            (challenge(4, UNDERWAY, checked_at=NOW - 200), NOW),  # 140 s overdue
        ]
        self.assertEqual([c.challenge_id for c in due_games(tracked, NOW)], [3, 4, 1])


class ResultTextTests(unittest.TestCase):
    def test_winner(self):
        game = {"outcome": "Resignation", "gamedata": {"winner": 20}}
        self.assertEqual(winner_of(game), 20)
        self.assertEqual(
            render_result(challenge(1, UNDERWAY), game, 2, url),
            "**Game over:** <@1> vs <@2> · 9×9 live, Japanese, unranked\n"
            "<@2> won by resignation · [Open on OGS](https://ogs/game/1001)",
        )

    def test_no_winner(self):
        self.assertIsNone(winner_of({"gamedata": {}}))
        text = render_result(challenge(1, UNDERWAY, summary=None), {"outcome": "Annulled"}, None, url)
        self.assertEqual(text, "**Game over:** <@1> vs <@2>\nResult: Annulled · [Open on OGS](https://ogs/game/1001)")


class PollerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.db.save_account(1, 10, "p1", TokenSet("token1", "r", 9e12))
        self.db.save_account(2, 20, "p2", TokenSet("token2", "r", 9e12))
        self.ogs = mock.Mock(get_challenge=mock.AsyncMock(), get_game=mock.AsyncMock(),
                             game_url=url)
        self.boards = mock.Mock(update=mock.AsyncMock(), post_result=mock.AsyncMock())
        self.now = NOW
        self.poller = GamePoller(self.db, self.ogs, self.token_for, self.boards,
                                 clock=lambda: self.now)

    async def token_for(self, account):
        return account.access_token

    async def run_once(self, row):
        self.db.record_challenge(row)
        await self.poller.tick()
        return self.db.get_challenge(row.challenge_id)

    async def test_open_challenge_needs_one_request(self):
        stored = await self.run_once(challenge(1))
        self.ogs.get_challenge.assert_awaited_once_with("token1", 1)
        self.ogs.get_game.assert_not_awaited()
        self.assertEqual((stored.state, stored.checked_at), (PENDING, NOW))
        self.boards.update.assert_not_awaited()  # nothing changed

    async def test_accepted_challenge_is_underway(self):
        self.ogs.get_challenge.side_effect = OGSError(404, "gone")
        self.ogs.get_game.return_value = {"started": "x", "ended": None}
        stored = await self.run_once(challenge(1))
        self.ogs.get_game.assert_awaited_once_with(1001)
        self.assertEqual(stored.state, UNDERWAY)
        self.boards.update.assert_awaited_once_with(GUILD)

    async def test_declined_challenge_is_deleted(self):
        self.ogs.get_challenge.side_effect = OGSError(404, "gone")
        self.ogs.get_game.return_value = {"started": None, "ended": None}
        self.assertIsNone(await self.run_once(challenge(1)))
        self.boards.update.assert_awaited_once_with(GUILD)

    async def test_deleted_game_is_deleted(self):
        self.ogs.get_game.side_effect = OGSError(404, "gone")
        self.assertIsNone(await self.run_once(challenge(1, UNDERWAY)))
        self.ogs.get_challenge.assert_not_awaited()

    async def test_finished_game_posts_the_result(self):
        self.ogs.get_game.return_value = {"started": "x", "ended": "y", "outcome": "Timeout",
                                          "gamedata": {"winner": 10}}
        self.assertIsNone(await self.run_once(challenge(1, UNDERWAY)))
        guild_id, text = self.boards.post_result.await_args.args
        self.assertEqual(guild_id, GUILD)
        self.assertIn("<@1> won by timeout", text)
        self.boards.update.assert_awaited_once_with(GUILD)

    async def test_not_due_is_skipped(self):
        await self.run_once(challenge(1, UNDERWAY, checked_at=NOW - 5))
        self.ogs.get_game.assert_not_awaited()

    async def test_failure_keeps_state_and_waits(self):
        self.ogs.get_game.side_effect = OGSError(502, "bad gateway")
        with self.assertLogs("ogsbot.poller", "WARNING"):
            stored = await self.run_once(challenge(1, UNDERWAY))
        self.assertEqual((stored.state, stored.checked_at), (UNDERWAY, NOW))

    async def test_expired_sign_in_is_a_failed_check(self):
        async def expired(account):
            raise RuntimeError("needs relink")

        self.poller.token_for = expired
        with self.assertLogs("ogsbot.poller", "WARNING"):
            stored = await self.run_once(challenge(1))
        self.assertEqual(stored.state, PENDING)

    async def test_budget_per_round(self):
        for i in range(30):
            self.db.record_challenge(challenge(i, UNDERWAY))
        self.ogs.get_game.return_value = {"started": "x", "ended": None}
        await self.poller.tick()
        budget = poller_module.CHECKS_PER_MINUTE * poller_module.TICK // 60
        self.assertEqual(self.ogs.get_game.await_count, budget)

    async def test_checks_at_most_a_few_at_once(self):
        running = peak = 0

        async def slow(game_id):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.01)
            running -= 1
            return {"started": "x", "ended": None}

        self.ogs.get_game.side_effect = slow
        for i in range(10):
            self.db.record_challenge(challenge(i, UNDERWAY))
        await self.poller.tick()
        self.assertEqual(peak, CHECKS_AT_ONCE)

    async def test_backs_off_after_429(self):
        self.ogs.get_game.side_effect = OGSError(429, "slow down")
        with self.assertLogs("ogsbot.poller", "WARNING"):
            await self.run_once(challenge(1, UNDERWAY))
        self.assertEqual(self.poller.paused_until, NOW + BACKOFF_FIRST)
        self.ogs.get_game.reset_mock()
        self.db.record_challenge(challenge(2, UNDERWAY))
        self.now += 30
        await self.poller.tick()
        self.ogs.get_game.assert_not_awaited()  # still paused
        self.now += BACKOFF_FIRST
        with self.assertLogs("ogsbot.poller", "WARNING"):
            await self.poller.tick()
        self.assertEqual(self.poller.backoff, 4 * BACKOFF_FIRST)  # doubled twice

    async def test_start_and_stop(self):
        ready = asyncio.Event()
        self.poller.wait_ready = ready.wait
        self.poller.start()
        await asyncio.sleep(0)
        await self.poller.stop()


if __name__ == "__main__":
    unittest.main()
