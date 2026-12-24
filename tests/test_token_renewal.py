import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import aiohttp

from ogsbot.commands import NeedsRelink, OGSCog
from ogsbot.db import Database
from ogsbot.ogs import OGSError, TokenSet

DAY = 24 * 3600


class TokenRenewalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.ogs = mock.Mock()
        self.ogs.refresh = mock.AsyncMock(
            return_value=TokenSet("new", "new-refresh", time.time() + 30 * DAY)
        )
        self.cog = OGSCog(SimpleNamespace(db=self.db, ogs=self.ogs, boards=mock.Mock(update=mock.AsyncMock())))

    def account(self, days_left):
        self.db.save_account(1, 42, "p", TokenSet("old", "old-refresh", time.time() + days_left * DAY))
        return self.db.get_account(1)

    async def test_fresh_sign_in_is_not_renewed(self):
        self.assertEqual(await self.cog.token_for(self.account(29.5)), "old")
        self.ogs.refresh.assert_not_awaited()

    async def test_older_sign_in_is_renewed_and_saved(self):
        for days_left in (28, -1):
            self.assertEqual(await self.cog.token_for(self.account(days_left)), "new")
            self.ogs.refresh.assert_awaited_with("old-refresh")
            self.assertEqual(self.db.get_account(1).refresh_token, "new-refresh")

    async def test_failed_renewal_uses_a_token_that_still_works(self):
        for error in (OGSError(500, "oops"), aiohttp.ClientError("offline")):
            self.ogs.refresh.side_effect = error
            with self.assertLogs("ogsbot.commands", "WARNING"):
                self.assertEqual(await self.cog.token_for(self.account(10)), "old")

    async def test_failed_renewal_after_expiry_needs_relink(self):
        self.ogs.refresh.side_effect = OGSError(400, "invalid_grant")
        with self.assertLogs("ogsbot.commands", "WARNING"), self.assertRaises(NeedsRelink):
            await self.cog.token_for(self.account(-1))

    async def test_simultaneous_commands_renew_once(self):
        tokens = self.ogs.refresh.return_value

        async def slow_refresh(refresh_token):
            await asyncio.sleep(0.01)
            return tokens

        self.ogs.refresh.side_effect = slow_refresh
        account = self.account(10)
        results = await asyncio.gather(self.cog.token_for(account), self.cog.token_for(account))
        self.assertEqual(results, ["new", "new"])
        self.assertEqual(self.ogs.refresh.await_count, 1)


if __name__ == "__main__":
    unittest.main()
