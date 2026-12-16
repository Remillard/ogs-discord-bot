import unittest

from ogsbot.bot import OGSBot


class OnlineTests(unittest.IsolatedAsyncioTestCase):
    async def test_online_follows_discord_events(self):
        bot = OGSBot(None)
        self.assertFalse(bot.online)
        for event, online in (
            (bot.on_ready, True),
            (bot.on_disconnect, False),
            (bot.on_resumed, True),
        ):
            await event()
            self.assertEqual(bot.online, online)


if __name__ == "__main__":
    unittest.main()
