import unittest
from types import SimpleNamespace
from unittest import mock

from ogsbot.commands import OGSCog
from ogsbot.cooldown import Cooldown
from ogsbot.db import Database
from ogsbot.ogs import OGSError, TokenSet


class CooldownTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.cooldown = Cooldown(30, clock=lambda: self.now)

    def test_blocks_until_the_time_is_up(self):
        self.assertEqual(self.cooldown.try_start(1), 0)
        self.now += 10
        self.assertEqual(self.cooldown.try_start(1), 20)
        self.now += 20
        self.assertEqual(self.cooldown.try_start(1), 0)

    def test_users_are_separate(self):
        self.cooldown.try_start(1)
        self.assertEqual(self.cooldown.try_start(2), 0)

    def test_release(self):
        self.cooldown.try_start(1)
        self.cooldown.release(1)
        self.assertEqual(self.cooldown.try_start(1), 0)


class ChallengeCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        for discord_id in (1, 2):
            self.db.save_account(
                discord_id, discord_id * 10, f"p{discord_id}", TokenSet("a", "r", 9e12)
            )
            self.db.opt_in(discord_id, 100)
        self.ogs = mock.Mock()
        self.ogs.challenge_player = mock.AsyncMock(return_value={"challenge": 5, "game": 9})
        self.ogs.game_url.return_value = "https://example.test/game/9"
        self.cog = OGSCog(SimpleNamespace(db=self.db, ogs=self.ogs, boards=mock.Mock(update=mock.AsyncMock())))

    async def challenge(self, opponent_id=2):
        """Run /ogs challenge as user 1 and return the fake interaction."""
        interaction = mock.Mock(guild_id=100, channel_id=3)
        interaction.user = mock.Mock(id=1, mention="<@1>", display_name="One")
        interaction.response.send_message = mock.AsyncMock()
        interaction.response.defer = mock.AsyncMock()
        interaction.followup.send = mock.AsyncMock()
        opponent = mock.Mock(id=opponent_id, bot=False, mention="<@2>", display_name="Two")
        await self.cog.challenge.callback(self.cog, interaction, opponent)
        return interaction

    async def test_second_challenge_is_blocked(self):
        await self.challenge()
        interaction = await self.challenge()
        self.assertEqual(self.ogs.challenge_player.await_count, 1)
        self.assertIn("Try again in", interaction.response.send_message.await_args.args[0])
        self.assertTrue(interaction.response.send_message.await_args.kwargs["ephemeral"])

    async def test_rejected_challenge_does_not_start_the_wait(self):
        self.ogs.challenge_player.side_effect = [OGSError(400, "no"), {"challenge": 5, "game": 9}]
        await self.challenge()
        await self.challenge()
        self.assertEqual(self.ogs.challenge_player.await_count, 2)

    async def test_unlinked_opponent_does_not_start_the_wait(self):
        await self.challenge(opponent_id=99)
        await self.challenge()
        self.assertEqual(self.ogs.challenge_player.await_count, 1)


if __name__ == "__main__":
    unittest.main()
