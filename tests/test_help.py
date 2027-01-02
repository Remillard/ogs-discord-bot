import unittest
from types import SimpleNamespace
from unittest import mock

import discord

from ogsbot.admin import AdminCog
from ogsbot.commands import OGSCog
from ogsbot.db import Database

GUILD, CHANNEL = 100, 7


def interaction(guild=None):
    result = mock.Mock(guild=guild, guild_id=guild.id if guild else None)
    result.response.send_message = mock.AsyncMock()
    result.response.defer = mock.AsyncMock()
    result.followup.send = mock.AsyncMock()
    return result


class PlayerHelpTests(unittest.IsolatedAsyncioTestCase):
    async def test_lists_every_command_privately(self):
        cog = OGSCog(SimpleNamespace())
        action = interaction()
        await cog.help.callback(cog, action)
        kwargs = action.response.send_message.await_args.kwargs
        self.assertTrue(kwargs["ephemeral"])
        for command in cog.__cog_app_commands__:
            self.assertIn(f"`/ogs {command.name}`: {command.description}", kwargs["embed"].description)
        self.assertLess(len(kwargs["embed"].description), 4096)  # Discord's limit


class AdminHelpTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.bot = SimpleNamespace(db=self.db, fetch_channel=mock.AsyncMock())
        self.cog = AdminCog(self.bot)
        self.channel = mock.Mock(spec=discord.TextChannel)
        self.channel.permissions_for.return_value = discord.Permissions.all()
        self.guild = mock.Mock(id=GUILD)
        self.guild.get_channel_or_thread.return_value = self.channel

    async def settings(self):
        action = interaction(self.guild)
        await self.cog.settings.callback(self.cog, action)
        return action.followup.send.await_args.args[0]

    async def test_lists_every_command_and_the_settings(self):
        self.db.set_results_channel(GUILD, CHANNEL)
        action = interaction(self.guild)
        await self.cog.help.callback(self.cog, action)
        kwargs = action.followup.send.await_args.kwargs
        self.assertTrue(kwargs["ephemeral"])
        for command in self.cog.__cog_app_commands__:
            self.assertIn(f"`/ogs-admin {command.name}`", kwargs["embed"].description)
        self.assertEqual(kwargs["embed"].fields[0].value, "Game board: off\nGame results: <#7>")

    async def test_missing_permissions_are_named(self):
        self.db.set_results_channel(GUILD, CHANNEL)
        self.channel.permissions_for.return_value = discord.Permissions(view_channel=True, embed_links=True)
        self.assertIn("needs Send Messages)", await self.settings())

    async def test_archived_thread_is_fetched_but_not_reopened(self):
        self.db.set_results_channel(GUILD, CHANNEL)
        self.guild.get_channel_or_thread.return_value = None
        thread = mock.Mock(spec=discord.Thread, locked=False)
        thread.permissions_for.return_value = discord.Permissions.all()
        self.bot.fetch_channel.return_value = thread
        self.assertTrue((await self.settings()).endswith("<#7>"))
        thread.edit.assert_not_called()

    async def test_unseen_channel_is_reported(self):
        self.db.set_results_channel(GUILD, CHANNEL)
        self.guild.get_channel_or_thread.return_value = None
        self.bot.fetch_channel.side_effect = discord.Forbidden(mock.Mock(status=403, reason="x"), "x")
        self.assertIn("can't see it", await self.settings())


if __name__ == "__main__":
    unittest.main()
