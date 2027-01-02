import unittest
from types import SimpleNamespace
from unittest import mock

import discord

from ogsbot.admin import AdminCog, everyone_can_post, missing_permissions
from ogsbot.board import Boards
from ogsbot.commands import OGSCog
from ogsbot.db import Challenge, Database, GuildSettings
from ogsbot.games import UNDERWAY
from ogsbot.ogs import TokenSet

GUILD, CHANNEL, OTHER_CHANNEL = 100, 7, 8


def http_error(cls, status):
    return cls(mock.Mock(status=status, reason="x"), "x")


class FakeChannel:
    """A channel whose messages can be edited, deleted or missing."""

    def __init__(self, channel_id=CHANNEL):
        self.id = channel_id
        self.sent = []
        self.next_id = 500
        self.edit = mock.AsyncMock()
        self.delete = mock.AsyncMock()
        self.send = mock.AsyncMock(side_effect=self._send)

    async def _send(self, text=None, embed=None, allowed_mentions=None):
        self.sent.append(embed if embed is not None else (text, allowed_mentions))
        self.next_id += 1
        return SimpleNamespace(id=self.next_id)

    def get_partial_message(self, message_id):
        return SimpleNamespace(
            edit=lambda **kw: self.edit(message_id, **kw),
            delete=lambda: self.delete(message_id),
        )


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)

    def test_round_trip(self):
        self.assertEqual(self.db.get_guild_settings(GUILD), GuildSettings(GUILD))
        self.db.set_board(GUILD, CHANNEL, 55)
        self.db.set_results_channel(GUILD, OTHER_CHANNEL)
        self.assertEqual(self.db.get_guild_settings(GUILD), GuildSettings(GUILD, CHANNEL, 55, OTHER_CHANNEL))
        self.db.set_board(GUILD, None, None)
        self.assertEqual(self.db.get_guild_settings(GUILD).results_channel_id, OTHER_CHANNEL)

    def test_deleted_channels_and_servers_are_forgotten(self):
        self.db.set_board(GUILD, CHANNEL, 55)
        self.db.set_results_channel(GUILD, CHANNEL)
        self.db.forget_channel(CHANNEL)
        self.assertEqual(self.db.get_guild_settings(GUILD), GuildSettings(GUILD))
        self.db.set_results_channel(GUILD, CHANNEL)
        self.db.delete_guild(GUILD)
        self.assertIsNone(self.db.conn.execute("SELECT * FROM guild_settings").fetchone())

    def test_servers_with_a_persons_challenges(self):
        self.db.record_challenge(Challenge(1, None, 1, 2, 3, GUILD))
        self.db.record_challenge(Challenge(2, None, 3, 1, 3, 200))
        self.db.record_challenge(Challenge(3, None, 3, 4, 3, 300))
        self.assertEqual(self.db.guilds_with_challenges(1), {GUILD, 200})


class BoardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.channel = FakeChannel()
        self.other = FakeChannel(OTHER_CHANNEL)
        channels = {CHANNEL: self.channel, OTHER_CHANNEL: self.other}
        self.bot = SimpleNamespace(
            db=self.db,
            ogs=mock.Mock(game_url=lambda g: f"https://ogs/game/{g}"),
            get_channel=channels.get,
            fetch_channel=mock.AsyncMock(side_effect=http_error(discord.NotFound, 404)),
        )
        self.boards = Boards(self.bot)

    def add_game(self, challenge_id=1):
        self.db.record_challenge(Challenge(challenge_id, 9, 1, 2, 3, GUILD, state=UNDERWAY))

    async def test_no_board_does_nothing(self):
        self.add_game()
        await self.boards.update(GUILD)
        self.channel.send.assert_not_awaited()
        self.channel.edit.assert_not_awaited()

    async def test_post_then_edit_only_on_change(self):
        await self.boards.post(GUILD, self.channel)
        self.assertEqual(self.db.get_guild_settings(GUILD).board_message_id, 501)
        await self.boards.update(GUILD)
        self.channel.edit.assert_not_awaited()  # nothing changed
        self.add_game()
        await self.boards.update(GUILD)
        self.channel.edit.assert_awaited_once()
        self.assertEqual(self.channel.edit.await_args.args[0], 501)
        self.assertIn("<@1> vs <@2>", self.channel.edit.await_args.kwargs["embed"].description)

    async def test_deleted_board_is_reposted(self):
        await self.boards.post(GUILD, self.channel)
        self.channel.edit.side_effect = http_error(discord.NotFound, 404)
        self.add_game()
        await self.boards.update(GUILD)
        self.assertEqual(len(self.channel.sent), 2)
        self.assertEqual(self.db.get_guild_settings(GUILD).board_message_id, 502)

    async def test_lost_permission_is_logged_not_raised(self):
        await self.boards.post(GUILD, self.channel)
        self.channel.edit.side_effect = http_error(discord.Forbidden, 403)
        self.add_game()
        with self.assertLogs("ogsbot.board", "WARNING"):
            await self.boards.update(GUILD)
        self.channel.edit.side_effect = None
        await self.boards.update(GUILD)  # tried again, since it wasn't shown
        self.assertEqual(self.channel.edit.await_count, 2)

    async def test_moving_the_board_deletes_the_old_one(self):
        await self.boards.post(GUILD, self.channel)
        await self.boards.post(GUILD, self.other)
        self.channel.delete.assert_awaited_once_with(501)
        self.assertEqual(self.db.get_guild_settings(GUILD).board_channel_id, OTHER_CHANNEL)

    async def test_remove(self):
        await self.boards.post(GUILD, self.channel)
        await self.boards.remove(GUILD)
        self.channel.delete.assert_awaited_once_with(501)
        self.add_game()
        await self.boards.update(GUILD)
        self.channel.edit.assert_not_awaited()


class ResultPostTests(unittest.IsolatedAsyncioTestCase):
    setUp = BoardTests.setUp

    async def test_posts_without_notifying(self):
        self.db.set_results_channel(GUILD, OTHER_CHANNEL)
        await self.boards.post_result(GUILD, "result")
        text, mentions = self.other.sent[0]
        self.assertEqual(text, "result")
        self.assertEqual(mentions.to_dict()["parse"], [])

    async def test_no_results_channel(self):
        await self.boards.post_result(GUILD, "result")
        await self.boards.post_result(None, "result")
        self.assertEqual(self.other.sent + self.channel.sent, [])

    async def test_failure_is_logged(self):
        self.db.set_results_channel(GUILD, OTHER_CHANNEL)
        self.other.send.side_effect = http_error(discord.Forbidden, 403)
        with self.assertLogs("ogsbot.board", "WARNING"):
            await self.boards.post_result(GUILD, "result")


def archived_thread(reopened):
    """An archived thread that turns into `reopened` once it's unarchived."""
    thread = mock.Mock(spec=discord.Thread, archived=True)
    thread.edit = mock.AsyncMock(return_value=reopened)
    return thread


class ThreadTests(unittest.IsolatedAsyncioTestCase):
    """Archived threads aren't cached, so they're fetched and reopened."""

    THREAD = 9

    def setUp(self):
        BoardTests.setUp(self)
        self.opened = FakeChannel(self.THREAD)
        self.thread = archived_thread(self.opened)
        self.bot.fetch_channel = mock.AsyncMock(return_value=self.thread)

    async def test_result_reopens_an_archived_thread(self):
        self.db.set_results_channel(GUILD, self.THREAD)
        await self.boards.post_result(GUILD, "result")
        self.thread.edit.assert_awaited_once_with(archived=False)
        self.assertEqual(self.opened.sent[0][0], "result")

    async def test_board_in_an_archived_thread_is_edited(self):
        self.db.set_board(GUILD, self.THREAD, 55)
        await self.boards.update(GUILD)
        self.thread.edit.assert_awaited_once_with(archived=False)
        self.assertEqual(self.opened.edit.await_args.args[0], 55)
        self.opened.send.assert_not_awaited()

    async def test_locked_thread_is_logged_and_kept(self):
        self.db.set_results_channel(GUILD, self.THREAD)
        self.thread.edit.side_effect = http_error(discord.Forbidden, 403)
        with self.assertLogs("ogsbot.board", "WARNING"):
            await self.boards.post_result(GUILD, "result")
        self.assertEqual(self.db.get_guild_settings(GUILD).results_channel_id, self.THREAD)

    async def test_missing_thread_is_forgotten(self):
        self.db.set_results_channel(GUILD, self.THREAD)
        self.bot.fetch_channel.side_effect = http_error(discord.NotFound, 404)
        with self.assertLogs("ogsbot.board", "WARNING"):
            await self.boards.post_result(GUILD, "result")
        self.assertIsNone(self.db.get_guild_settings(GUILD).results_channel_id)

    async def test_deleted_thread_is_forgotten(self):
        self.db.set_results_channel(GUILD, self.THREAD)
        await AdminCog(self.bot).on_raw_thread_delete(mock.Mock(thread_id=self.THREAD))
        self.assertIsNone(self.db.get_guild_settings(GUILD).results_channel_id)


class PermissionTests(unittest.TestCase):
    def thread(self, locked=False, **perms):
        thread = mock.Mock(spec=discord.Thread, locked=locked, guild=mock.Mock())
        thread.permissions_for.return_value = discord.Permissions(**perms)
        return thread

    def test_thread_permissions(self):
        perms = dict(view_channel=True, embed_links=True)
        self.assertEqual(
            missing_permissions(self.thread(send_messages=True, **perms), None),
            ["Send Messages in Threads"],
        )
        perms["send_messages_in_threads"] = True
        self.assertEqual(missing_permissions(self.thread(**perms), None), [])
        self.assertEqual(missing_permissions(self.thread(locked=True, **perms), None), ["Manage Threads"])

    def test_everyone_can_post_in_a_thread_unless_locked(self):
        self.assertTrue(everyone_can_post(self.thread(send_messages_in_threads=True)))
        self.assertFalse(everyone_can_post(self.thread(locked=True, send_messages_in_threads=True)))
        self.assertFalse(everyone_can_post(self.thread(send_messages=True)))

    def test_channels_and_threads_can_be_picked(self):
        group = AdminCog(SimpleNamespace()).app_command
        for name in ("board", "results"):
            types = group.get_command(name).get_parameter("channel").channel_types
            self.assertIn(discord.ChannelType.text, types)
            self.assertIn(discord.ChannelType.public_thread, types)
            self.assertNotIn(discord.ChannelType.forum, types)

    def test_missing_permissions(self):
        perms = discord.Permissions(view_channel=True, send_messages=True)
        channel = mock.Mock(permissions_for=lambda who: perms)
        self.assertEqual(missing_permissions(channel, None), ["Embed Links"])

    def test_everyone_can_post(self):
        channel = mock.Mock()
        channel.permissions_for.return_value = discord.Permissions(send_messages=False)
        self.assertFalse(everyone_can_post(channel))

    def test_admin_commands_need_manage_server(self):
        group = AdminCog(SimpleNamespace()).app_command
        self.assertEqual(group.default_permissions, discord.Permissions(manage_guild=True))
        self.assertTrue(group.guild_only)


class ChooseChannelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.boards = mock.Mock(post=mock.AsyncMock())
        self.cog = AdminCog(SimpleNamespace(db=self.db, boards=self.boards))

    def channel(self, spec, channel_id):
        channel = mock.Mock(spec=spec, id=channel_id, mention=f"<#{channel_id}>", locked=False)
        channel.guild = mock.Mock()
        channel.permissions_for.return_value = discord.Permissions.all()
        return channel

    def interaction(self, channel):
        interaction = mock.Mock(guild_id=GUILD, channel=channel)
        interaction.response.send_message = mock.AsyncMock()
        interaction.response.defer = mock.AsyncMock()
        interaction.followup.send = mock.AsyncMock()
        return interaction

    async def test_default_is_the_thread_the_command_is_run_in(self):
        thread = self.channel(discord.Thread, 9)
        await self.cog.results.callback(self.cog, self.interaction(thread))
        self.assertEqual(self.db.get_guild_settings(GUILD).results_channel_id, 9)
        await self.cog.board.callback(self.cog, self.interaction(thread))
        self.boards.post.assert_awaited_once_with(GUILD, thread)

    async def test_a_picked_channel_wins(self):
        here, picked = self.channel(discord.Thread, 9), self.channel(discord.TextChannel, CHANNEL)
        await self.cog.results.callback(self.cog, self.interaction(here), picked)
        self.assertEqual(self.db.get_guild_settings(GUILD).results_channel_id, CHANNEL)

    async def test_other_kinds_of_channel_are_refused(self):
        interaction = self.interaction(self.channel(discord.VoiceChannel, 9))
        await self.cog.results.callback(self.cog, interaction)
        self.assertIn("text channel or a thread", interaction.response.send_message.await_args.args[0])
        self.assertIsNone(self.db.get_guild_settings(GUILD).results_channel_id)


class ActionsUpdateTheBoardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        for discord_id in (1, 2):
            self.db.save_account(discord_id, discord_id * 10, f"p{discord_id}", TokenSet("a", "r", 9e12))
            self.db.opt_in(discord_id, GUILD)
        self.ogs = mock.Mock(challenge_player=mock.AsyncMock(return_value={"challenge": 5, "game": 9}),
                             revoke_tokens=mock.AsyncMock())
        self.boards = mock.Mock(update=mock.AsyncMock())
        self.cog = OGSCog(SimpleNamespace(db=self.db, ogs=self.ogs, boards=self.boards))

    def interaction(self, channel_id=3):
        interaction = mock.Mock(guild_id=GUILD, channel_id=channel_id)
        interaction.user = mock.Mock(id=1, mention="<@1>", display_name="One")
        interaction.response.send_message = mock.AsyncMock()
        interaction.response.defer = mock.AsyncMock()
        interaction.followup.send = mock.AsyncMock()
        return interaction

    async def challenge(self, channel_id=3):
        opponent = mock.Mock(id=2, bot=False, mention="<@2>", display_name="Two")
        interaction = self.interaction(channel_id)
        await self.cog.challenge.callback(self.cog, interaction, opponent)
        return interaction

    async def test_challenge_updates_the_board(self):
        await self.challenge()
        self.boards.update.assert_awaited_once_with(GUILD)
        self.assertEqual(
            self.db.get_challenge(5).summary,
            "19×19 live (20m+5x30s), Japanese, unranked, automatic colors",
        )

    async def test_no_challenges_in_the_board_channel(self):
        self.db.set_board(GUILD, CHANNEL, 55)
        interaction = await self.challenge(channel_id=CHANNEL)
        self.ogs.challenge_player.assert_not_awaited()
        self.assertIn("game board", interaction.response.send_message.await_args.args[0])

    async def test_games_reads_only_the_database(self):
        await self.challenge()
        self.ogs.game_url = lambda g: f"https://ogs/game/{g}"
        interaction = self.interaction()
        await self.cog.games.callback(self.cog, interaction)
        embed = interaction.response.send_message.await_args.kwargs["embed"]
        self.assertIn("<@1> → <@2>", embed.description)
        self.assertEqual(self.db.get_challenge(5).speed, "live")

    async def test_unlink_updates_boards_with_their_games(self):
        await self.challenge()
        self.boards.update.reset_mock()
        await self.cog.unlink.callback(self.cog, self.interaction())
        self.boards.update.assert_awaited_once_with(GUILD)


if __name__ == "__main__":
    unittest.main()
