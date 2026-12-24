import unittest
from types import SimpleNamespace
from unittest import mock

from ogsbot.commands import OGSCog
from ogsbot.db import Database
from ogsbot.ogs import TokenSet
from ogsbot.settings import GamePrefs

CHALLENGER, OPPONENT = 1, 2
HERE, ELSEWHERE = 100, 200


class AvailabilityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        for discord_id in (CHALLENGER, OPPONENT):
            tokens = TokenSet(f"token{discord_id}", "r", 9e12)
            self.db.save_account(discord_id, discord_id * 10, f"p{discord_id}", tokens)
            self.db.opt_in(discord_id, HERE)
        self.ogs = mock.Mock(
            challenge_player=mock.AsyncMock(return_value={"challenge": 5, "game": 9}),
            game_url=mock.Mock(return_value="https://example.test/game/9"),
        )
        self.cog = OGSCog(SimpleNamespace(db=self.db, ogs=self.ogs, boards=mock.Mock(update=mock.AsyncMock())))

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
        return [self.db.get_availability(OPPONENT, guild) for guild in (HERE, ELSEWHERE)]

    async def test_opted_in_where_linked_only(self):
        self.assertEqual(self.available(), [True, None])
        await self.challenge(HERE)
        self.ogs.challenge_player.assert_awaited_once()
        self.assertEqual(self.db.get_challenge(5).guild_id, HERE)

    async def test_not_opted_in_looks_like_not_linked(self):
        not_opted_in = self.reply(await self.challenge(ELSEWHERE))
        self.db.delete_user(OPPONENT)
        self.assertEqual(self.reply(await self.challenge(ELSEWHERE)), not_opted_in)
        self.ogs.challenge_player.assert_not_awaited()

    async def test_available_opts_in_without_linking_again(self):
        await self.run_command(self.cog.available, OPPONENT, ELSEWHERE)
        self.assertEqual(self.available(), [True, True])
        await self.challenge(ELSEWHERE)
        self.ogs.challenge_player.assert_awaited_once()

    async def test_one_server_only(self):
        self.db.opt_in(OPPONENT, ELSEWHERE)
        await self.run_command(self.cog.unavailable, OPPONENT, HERE)
        self.assertEqual(self.available(), [False, True])
        self.assertTrue(self.db.get_availability(CHALLENGER, HERE))

    async def test_everywhere_then_one_exception(self):
        self.db.opt_in(OPPONENT, ELSEWHERE)
        await self.run_command(self.cog.unavailable, OPPONENT, HERE, everywhere=True)
        self.assertEqual(self.available(), [False, False])
        await self.run_command(self.cog.available, OPPONENT, HERE)
        self.assertEqual(self.available(), [True, False])
        await self.run_command(self.cog.available, OPPONENT, HERE, everywhere=True)
        self.assertEqual(self.available(), [True, True])

    async def test_everywhere_never_opts_in_on_other_servers(self):
        await self.run_command(self.cog.available, OPPONENT, HERE, everywhere=True)
        self.assertEqual(self.available(), [True, None])
        await self.run_command(self.cog.unavailable, OPPONENT, ELSEWHERE, everywhere=True)
        self.assertEqual(self.available(), [False, None])

    async def test_blocked_challenge_never_reaches_ogs(self):
        await self.run_command(self.cog.unavailable, OPPONENT, HERE)
        interaction = await self.challenge(HERE)
        self.assertIn("isn't taking challenges on this server", self.reply(interaction))
        self.ogs.challenge_player.assert_not_awaited()

        # It didn't start the cooldown, so the next challenge goes straight through.
        await self.run_command(self.cog.available, OPPONENT, HERE)
        await self.challenge(HERE)
        self.ogs.challenge_player.assert_awaited_once()

    async def test_unavailable_players_can_still_challenge(self):
        await self.run_command(self.cog.unavailable, CHALLENGER, HERE)
        await self.challenge(HERE)
        self.ogs.challenge_player.assert_awaited_once()

    async def test_needs_a_link(self):
        self.db.delete_user(OPPONENT)
        interaction = await self.run_command(self.cog.available, OPPONENT, HERE)
        self.assertIn("/ogs link", self.reply(interaction))
        self.assertEqual(self.available(), [None, None])

    async def test_direct_message_needs_everywhere(self):
        interaction = await self.run_command(self.cog.unavailable, OPPONENT, None)
        self.assertIn("everywhere", self.reply(interaction))
        self.assertEqual(self.available(), [True, None])
        await self.run_command(self.cog.unavailable, OPPONENT, None, everywhere=True)
        self.assertEqual(self.available(), [False, None])

    async def test_status(self):
        await self.run_command(self.cog.unavailable, OPPONENT, HERE)
        for guild_id, expected in (
            (HERE, "**unavailable**"),
            (ELSEWHERE, "haven't opted in"),
            (None, "Run this on a server"),
        ):
            text = self.reply(await self.run_command(self.cog.status, OPPONENT, guild_id))
            self.assertIn(expected, text)

    async def test_status_after_unlinking_shows_nothing_saved(self):
        self.db.save_prefs(OPPONENT, GamePrefs(size=9))
        self.db.delete_user(OPPONENT)
        text = self.reply(await self.run_command(self.cog.status, OPPONENT, HERE))
        self.assertIn("no settings saved", text)
        self.assertNotIn("default game", text)

    async def test_status_shows_settings_saved_without_a_link(self):
        self.db.delete_user(OPPONENT)
        self.db.save_prefs(OPPONENT, GamePrefs(size=9))
        text = self.reply(await self.run_command(self.cog.status, OPPONENT, HERE))
        self.assertIn("No OGS account linked", text)
        self.assertIn("9×9", text)


if __name__ == "__main__":
    unittest.main()
