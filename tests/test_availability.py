import unittest
from types import SimpleNamespace
from unittest import mock

from ogsbot.commands import OGSCog
from ogsbot.db import EVERYWHERE, Database
from ogsbot.ogs import TokenSet

CHALLENGER, OPPONENT = 1, 2
HERE, ELSEWHERE = 100, 200


class AvailabilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        for discord_id in (CHALLENGER, OPPONENT):
            tokens = TokenSet(f"token{discord_id}", "r", 9e12)
            self.db.save_account(discord_id, discord_id * 10, f"p{discord_id}", tokens)
        self.ogs = mock.Mock(
            challenge_player=mock.AsyncMock(return_value={"challenge": 5, "game": 9}),
            game_url=mock.Mock(return_value="https://example.test/game/9"),
        )
        self.cog = OGSCog(SimpleNamespace(db=self.db, ogs=self.ogs))

    async def run_command(self, command, user_id, guild_id, **options):
        interaction = mock.Mock(guild_id=guild_id, channel_id=3)
        interaction.user = mock.Mock(id=user_id, display_name=f"User{user_id}")
        interaction.response.send_message = mock.AsyncMock()
        interaction.response.defer = mock.AsyncMock()
        interaction.followup.send = mock.AsyncMock()
        await command.callback(self.cog, interaction, **options)
        return interaction

    def reply(self, interaction):
        """Return a command's reply, checking that it was private."""
        call = interaction.response.send_message.await_args
        self.assertTrue(call.kwargs["ephemeral"])
        return call.args[0]

    async def challenge(self, guild_id):
        opponent = mock.Mock(id=OPPONENT, display_name="User2", bot=False)
        return await self.run_command(
            self.cog.challenge, CHALLENGER, guild_id, opponent=opponent
        )

    def available(self):
        return [self.db.is_available(OPPONENT, guild) for guild in (HERE, ELSEWHERE)]

    async def test_available_by_default(self):
        self.assertEqual(self.available(), [True, True])
        await self.challenge(HERE)
        self.ogs.challenge_player.assert_awaited_once()

    async def test_one_server_only(self):
        await self.run_command(self.cog.unavailable, OPPONENT, HERE)
        self.assertEqual(self.available(), [False, True])
        self.assertTrue(self.db.is_available(CHALLENGER, HERE))

        await self.run_command(self.cog.available, OPPONENT, HERE)
        self.assertEqual(self.available(), [True, True])

    async def test_server_setting_wins_over_everywhere(self):
        await self.run_command(self.cog.unavailable, OPPONENT, HERE, everywhere=True)
        self.assertEqual(self.available(), [False, False])
        await self.run_command(self.cog.available, OPPONENT, HERE)
        self.assertEqual(self.available(), [True, False])

    async def test_everywhere_clears_server_settings(self):
        await self.run_command(self.cog.available, OPPONENT, HERE)
        await self.run_command(self.cog.unavailable, OPPONENT, ELSEWHERE, everywhere=True)
        self.assertEqual(self.available(), [False, False])

    async def test_blocked_challenge_never_reaches_ogs(self):
        await self.run_command(self.cog.unavailable, OPPONENT, HERE)
        interaction = await self.challenge(HERE)
        self.assertIn("isn't taking challenges on this server", self.reply(interaction))
        self.ogs.challenge_player.assert_not_awaited()

        # It didn't start the cooldown, so a challenge elsewhere goes straight through.
        await self.challenge(ELSEWHERE)
        self.ogs.challenge_player.assert_awaited_once()

    async def test_unavailable_players_can_still_challenge(self):
        await self.run_command(self.cog.unavailable, CHALLENGER, HERE)
        await self.challenge(HERE)
        self.ogs.challenge_player.assert_awaited_once()

    async def test_direct_message_needs_everywhere(self):
        interaction = await self.run_command(self.cog.unavailable, OPPONENT, None)
        self.assertIn("everywhere", self.reply(interaction))
        self.assertEqual(self.available(), [True, True])
        await self.run_command(self.cog.unavailable, OPPONENT, None, everywhere=True)
        self.assertEqual(self.available(), [False, False])

    async def test_status(self):
        await self.run_command(self.cog.unavailable, OPPONENT, HERE)
        text = self.reply(await self.run_command(self.cog.status, OPPONENT, HERE))
        self.assertIn("**unavailable** on this server, and available on", text)
        text = self.reply(await self.run_command(self.cog.status, OPPONENT, None))
        self.assertIn("you're available unless", text)

    def test_unlinking_deletes_settings(self):
        self.db.set_availability(OPPONENT, EVERYWHERE, False)
        self.db.set_availability(CHALLENGER, HERE, False)
        self.db.delete_account(OPPONENT)
        self.assertEqual(self.available(), [True, True])
        self.assertFalse(self.db.is_available(CHALLENGER, HERE))


if __name__ == "__main__":
    unittest.main()
