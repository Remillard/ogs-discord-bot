import logging
import re
import time
import unittest
from unittest import mock

import aiohttp
from aiohttp.test_utils import TestClient, TestServer

from ogsbot import oauth_server
from ogsbot.db import Database
from ogsbot.oauth_server import CALLBACK_PATH, OAuthServer
from ogsbot.ogs import TokenSet


class LinkConfirmationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.ogs = mock.Mock()
        self.ogs.exchange_code = mock.AsyncMock(return_value=TokenSet("access", "refresh", 9e12))
        self.ogs.me = mock.AsyncMock(return_value={"id": 42, "username": "player"})
        self.ogs.revoke_tokens = mock.AsyncMock()
        self.describe_user = mock.AsyncMock(return_value="@someone")
        self.on_linked = mock.AsyncMock()
        self.online = True
        server = OAuthServer(
            self.db,
            self.ogs,
            "127.0.0.1",
            0,
            self.describe_user,
            self.on_linked,
            is_online=lambda: self.online,
        )
        self.client = TestClient(TestServer(server.make_app()))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def sign_in(self):
        """Go through the callback and return (response, page text, confirm token)."""
        state = self.db.create_oauth_state(1, 100)
        resp = await self.client.get(CALLBACK_PATH, params={"state": state, "code": "c"})
        text = await resp.text()
        match = re.search(r"name='token' value='([^']+)'", text)
        return resp, text, match.group(1) if match else None

    async def press(self, token, action):
        return await self.client.post(CALLBACK_PATH, data={"token": token, "action": action})

    async def test_status_follows_the_connection(self):
        for online in (True, False):
            self.online = online
            resp = await self.client.get("/status")
            self.assertEqual(await resp.json(), {"online": online})
            self.assertEqual(resp.headers["Cache-Control"], "no-store")

    async def test_sign_in_alone_links_nothing(self):
        resp, text, token = await self.sign_in()
        self.assertEqual(resp.status, 200)
        self.assertIn("@someone", text)
        self.assertIn("player", text)
        self.assertTrue(token)
        self.assertIsNone(self.db.get_account(1))
        self.on_linked.assert_not_awaited()

    async def test_confirm_links_once(self):
        _, _, token = await self.sign_in()
        self.assertEqual((await self.press(token, "confirm")).status, 200)
        account = self.db.get_account(1)
        self.assertEqual((account.ogs_id, account.access_token), (42, "access"))
        self.on_linked.assert_awaited_once_with(1, "player")

        self.assertEqual((await self.press(token, "confirm")).status, 400)
        self.on_linked.assert_awaited_once()

    async def test_first_link_opts_in_on_that_server_only(self):
        with self.assertLogs("ogsbot.oauth_server", "INFO") as logs:
            _, _, token = await self.sign_in()
            await self.press(token, "confirm")
        self.assertIs(self.db.get_availability(1, 100), True)
        self.assertIsNone(self.db.get_availability(1, 200))
        self.assertNotIn("player", "\n".join(logs.output))

    async def test_linking_again_keeps_availability(self):
        self.db.save_account(1, 42, "player", TokenSet("old", "old", 0))
        _, _, token = await self.sign_in()
        await self.press(token, "confirm")
        self.assertEqual(self.db.get_account(1).access_token, "access")
        self.assertIsNone(self.db.get_availability(1, 100))

        self.db.opt_in(1, 100)
        self.db.set_availability(1, False, 100)
        _, _, token = await self.sign_in()
        await self.press(token, "confirm")
        self.assertIs(self.db.get_availability(1, 100), False)

    async def test_cancel_links_nothing_and_revokes(self):
        _, _, token = await self.sign_in()
        self.assertEqual((await self.press(token, "cancel")).status, 200)
        self.assertIsNone(self.db.get_account(1))
        self.ogs.revoke_tokens.assert_awaited_once_with("access", "refresh")
        self.assertEqual((await self.press(token, "confirm")).status, 400)
        self.assertIsNone(self.db.get_account(1))

    async def test_unknown_token(self):
        await self.sign_in()
        self.assertEqual((await self.press("guess", "confirm")).status, 400)
        self.assertIsNone(self.db.get_account(1))

    async def test_confirmation_expires(self):
        _, _, token = await self.sign_in()
        later = time.time() + oauth_server.CONFIRM_MAX_AGE + 1
        with mock.patch.object(oauth_server.time, "time", return_value=later):
            self.assertEqual((await self.press(token, "confirm")).status, 400)
        self.assertIsNone(self.db.get_account(1))

    async def test_names_are_escaped(self):
        self.describe_user.return_value = "<b>x</b>"
        _, text, _ = await self.sign_in()
        self.assertNotIn("<b>x</b>", text)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", text)

    async def test_no_confirmation_without_the_discord_name(self):
        self.describe_user.side_effect = RuntimeError("Discord is down")
        with self.assertLogs("ogsbot.oauth_server", "ERROR"):
            resp, _, token = await self.sign_in()
        self.assertEqual(resp.status, 502)
        self.assertIsNone(token)
        self.ogs.exchange_code.assert_not_awaited()

    async def test_page_cannot_be_framed_or_cached(self):
        resp, _, _ = await self.sign_in()
        self.assertIn("frame-ancestors 'none'", resp.headers["Content-Security-Policy"])
        self.assertEqual(resp.headers["Cache-Control"], "no-store")

    async def test_sign_in_code_is_not_logged(self):
        server = OAuthServer(self.db, self.ogs, "127.0.0.1", 0, self.describe_user)
        with self.assertLogs(level="DEBUG") as logs:
            logging.getLogger("aiohttp.access").setLevel(logging.INFO)
            await server.start()
            self.addAsyncCleanup(server.stop)
            port = server._runner.addresses[0][1]
            url = f"http://127.0.0.1:{port}{CALLBACK_PATH}?state=x&code=secret-code"
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    self.assertEqual(resp.status, 400)
            await server.stop()
        self.assertNotIn("secret-code", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
