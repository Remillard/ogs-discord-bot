import unittest
from types import SimpleNamespace
from unittest import mock

from ogsbot.commands import CloseButton, OGSCog, challenge_view
from ogsbot.db import Challenge, Database
from ogsbot.ogs import OGSClient, OGSError, TokenSet
from ogsbot.settings import GamePrefs

CHALLENGER, OPPONENT, STRANGER = 1, 2, 3


class CloseChallengeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        for discord_id in (CHALLENGER, OPPONENT):
            tokens = TokenSet(f"token{discord_id}", "r", 9e12)
            self.db.save_account(discord_id, discord_id * 10, f"p{discord_id}", tokens)
        self.db.record_challenge(Challenge(5, 9, CHALLENGER, OPPONENT, 3, 100))
        self.ogs = mock.Mock(close_challenge=mock.AsyncMock())
        self.cog = OGSCog(SimpleNamespace(db=self.db, ogs=self.ogs, boards=mock.Mock(update=mock.AsyncMock())))

    async def press(self, user_id):
        """Press a button as a user, as if the bot had restarted since posting it."""
        interaction = mock.Mock()
        interaction.client.get_cog.side_effect = {"OGSCog": self.cog}.get
        interaction.user = mock.Mock(id=user_id, display_name=f"User{user_id}")
        interaction.message.content = "the challenge"
        interaction.response.send_message = mock.AsyncMock()
        interaction.response.defer = mock.AsyncMock()
        interaction.edit_original_response = mock.AsyncMock()
        interaction.followup.send = mock.AsyncMock()
        custom_id = challenge_view(5, None).children[0].custom_id
        match = CloseButton.__discord_ui_compiled_template__.fullmatch(custom_id)
        button = await CloseButton.from_custom_id(interaction, None, match)
        await button.callback(interaction)
        return interaction

    def edited_button(self, interaction):
        view = interaction.edit_original_response.await_args.kwargs["view"]
        return view.to_components()[0]["components"][0]

    def edited_text(self, interaction):
        return interaction.edit_original_response.await_args.kwargs["content"]

    async def test_challenger_cancels_with_own_account(self):
        interaction = await self.press(CHALLENGER)
        self.ogs.close_challenge.assert_awaited_once_with("token1", 5)
        self.assertEqual(self.edited_text(interaction), "the challenge\n**Cancelled by User1.**")
        self.assertTrue(self.edited_button(interaction)["disabled"])
        self.assertIsNone(self.db.get_challenge(5))

    async def test_opponent_declines_with_own_account(self):
        interaction = await self.press(OPPONENT)
        self.ogs.close_challenge.assert_awaited_once_with("token2", 5)
        self.assertIn("Declined by User2", self.edited_text(interaction))

    async def test_others_cannot(self):
        interaction = await self.press(STRANGER)
        self.ogs.close_challenge.assert_not_awaited()
        interaction.response.send_message.assert_awaited_once()
        interaction.edit_original_response.assert_not_awaited()

    async def test_already_closed_on_ogs(self):
        self.ogs.close_challenge.side_effect = OGSError(404, "not found")
        interaction = await self.press(OPPONENT)
        self.assertIn("no longer open", self.edited_text(interaction))
        self.assertTrue(self.edited_button(interaction)["disabled"])

    async def test_unknown_challenge(self):
        self.db.delete_challenge(5)
        interaction = await self.press(OPPONENT)
        self.ogs.close_challenge.assert_not_awaited()
        self.assertIn("no record", interaction.response.send_message.await_args.args[0])

    async def test_other_failures_leave_the_button_working(self):
        self.ogs.close_challenge.side_effect = OGSError(500, "oops")
        with self.assertLogs("ogsbot.commands", "WARNING"):
            interaction = await self.press(OPPONENT)
        interaction.edit_original_response.assert_not_awaited()
        interaction.followup.send.assert_awaited_once()
        self.assertIsNotNone(self.db.get_challenge(5))

    async def test_posted_buttons_never_time_out(self):
        view = challenge_view(5, "https://example.test/game/9")
        self.assertTrue(view.is_persistent())


class UnlinkTests(unittest.IsolatedAsyncioTestCase):
    async def test_unlink_deletes_and_revokes_both_tokens(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        db.save_account(1, 42, "p", TokenSet("access", "refresh", 9e12))
        ogs = mock.Mock(revoke_tokens=mock.AsyncMock())
        cog = OGSCog(SimpleNamespace(db=db, ogs=ogs, boards=mock.Mock(update=mock.AsyncMock())))
        interaction = mock.Mock()
        interaction.user.id = 1
        interaction.response.defer = mock.AsyncMock()
        interaction.followup.send = mock.AsyncMock()
        await cog.unlink.callback(cog, interaction)
        self.assertIsNone(db.get_account(1))
        ogs.revoke_tokens.assert_awaited_once_with("access", "refresh")
        interaction.followup.send.assert_awaited_once()

    async def test_unlink_without_a_link_still_deletes_the_rest(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        db.save_prefs(1, GamePrefs(size=9))
        cog = OGSCog(SimpleNamespace(db=db, ogs=mock.Mock(), boards=mock.Mock(update=mock.AsyncMock())))
        interaction = mock.Mock()
        interaction.user.id = 1
        interaction.response.send_message = mock.AsyncMock()
        await cog.unlink.callback(cog, interaction)
        self.assertEqual(db.get_prefs(1), GamePrefs())
        interaction.response.send_message.assert_awaited_once()

    async def test_one_failed_revoke_does_not_stop_the_other(self):
        ogs = OGSClient(None, "https://example.test")
        ogs.revoke = mock.AsyncMock(side_effect=[OGSError(500, "oops"), None])
        with self.assertLogs("ogsbot.ogs", "WARNING"):
            await ogs.revoke_tokens("access", "refresh")
        self.assertEqual(ogs.revoke.await_count, 2)


if __name__ == "__main__":
    unittest.main()
