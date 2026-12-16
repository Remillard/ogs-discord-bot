import unittest
from types import SimpleNamespace
from unittest import mock

from ogsbot.commands import ChallengeView, OGSCog
from ogsbot.db import Challenge, Database
from ogsbot.ogs import OGSError, TokenSet

CHALLENGER, OPPONENT, STRANGER = 1, 2, 3


class CloseChallengeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        for discord_id in (CHALLENGER, OPPONENT):
            tokens = TokenSet(f"token{discord_id}", "r", 9e12)
            self.db.save_account(discord_id, discord_id * 10, f"p{discord_id}", tokens)
        self.db.record_challenge(Challenge(5, 9, CHALLENGER, OPPONENT, 3))
        self.ogs = mock.Mock(close_challenge=mock.AsyncMock())
        self.cog = OGSCog(SimpleNamespace(db=self.db, ogs=self.ogs))

    async def press(self, user_id):
        """Press the button as a user and return (interaction, button)."""
        view = ChallengeView(self.cog, 5, CHALLENGER, OPPONENT, "https://example.test/game/9")
        interaction = mock.Mock()
        interaction.user = mock.Mock(id=user_id, display_name=f"User{user_id}")
        interaction.message.content = "the challenge"
        interaction.response.send_message = mock.AsyncMock()
        interaction.response.defer = mock.AsyncMock()
        interaction.edit_original_response = mock.AsyncMock()
        interaction.followup.send = mock.AsyncMock()
        await view.cancel.callback(interaction)
        return interaction, view.cancel

    def edited_text(self, interaction):
        return interaction.edit_original_response.await_args.kwargs["content"]

    async def test_challenger_cancels_with_own_account(self):
        interaction, button = await self.press(CHALLENGER)
        self.ogs.close_challenge.assert_awaited_once_with("token1", 5)
        self.assertEqual(self.edited_text(interaction), "the challenge\n**Cancelled by User1.**")
        self.assertTrue(button.disabled)
        self.assertIsNone(self.db.get_challenge(5))

    async def test_opponent_declines_with_own_account(self):
        interaction, _ = await self.press(OPPONENT)
        self.ogs.close_challenge.assert_awaited_once_with("token2", 5)
        self.assertIn("Declined by User2", self.edited_text(interaction))

    async def test_others_cannot(self):
        interaction, button = await self.press(STRANGER)
        self.ogs.close_challenge.assert_not_awaited()
        interaction.response.send_message.assert_awaited_once()
        self.assertFalse(button.disabled)

    async def test_already_closed_on_ogs(self):
        self.ogs.close_challenge.side_effect = OGSError(404, "not found")
        interaction, button = await self.press(OPPONENT)
        self.assertIn("no longer open", self.edited_text(interaction))
        self.assertTrue(button.disabled)

    async def test_other_failures_leave_the_button_working(self):
        self.ogs.close_challenge.side_effect = OGSError(500, "oops")
        with self.assertLogs("ogsbot.commands", "WARNING"):
            interaction, button = await self.press(OPPONENT)
        interaction.edit_original_response.assert_not_awaited()
        interaction.followup.send.assert_awaited_once()
        self.assertFalse(button.disabled)
        self.assertIsNotNone(self.db.get_challenge(5))


if __name__ == "__main__":
    unittest.main()
