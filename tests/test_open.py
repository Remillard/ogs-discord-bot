import time
import unittest
from types import SimpleNamespace
from unittest import mock

from ogsbot.commands import OGSCog
from ogsbot.db import OPEN_NUMBER_HOLD, Database
from ogsbot.games import PENDING, UNDERWAY, render_games
from ogsbot.ogs import OGSError, TokenSet
from ogsbot.open_challenges import (
    MAX_OPEN_PER_PLAYER,
    OPEN_MAX_AGE,
    OpenButton,
    is_expired,
    open_text,
)
from ogsbot.poller import GamePoller
from ogsbot.settings import VARIABLE, GamePrefs

GUILD, CHANNEL = 100, 3
OFFERER, ACCEPTOR, STRANGER = 1, 2, 3


def pick(value):
    """What discord.py passes for an option picked from a menu."""
    return SimpleNamespace(value=value)


class OpenDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)

    def test_create_take_and_put_back(self):
        open_id = self.db.create_open(GUILD, OFFERER, GamePrefs(size=9), "name")
        item = self.db.get_open(open_id)
        self.assertEqual((item.prefs.size, item.name, item.challenger_id), (9, "name", OFFERER))
        self.assertEqual(self.db.count_open(GUILD, OFFERER), 1)
        self.assertEqual(self.db.take_open(open_id), item)
        self.assertIsNone(self.db.take_open(open_id))  # only one taker
        self.db.put_back_open(item)
        self.assertEqual(self.db.get_open(open_id), item)

    def offer(self, guild_id=GUILD):
        return self.db.get_open(self.db.create_open(guild_id, OFFERER, GamePrefs(), None))

    def test_smallest_free_number_on_each_server(self):
        first, second, third = self.offer(), self.offer(), self.offer()
        self.assertEqual([o.number for o in (first, second, third)], [1, 2, 3])
        self.assertEqual(self.offer(200).number, 1)
        self.assertEqual(self.db.get_open_by_number(200, 1).guild_id, 200)
        self.db.take_open(second.open_id)
        self.db.purge_closed_open(time.time() + OPEN_NUMBER_HOLD + 1)
        reused = self.offer()
        self.assertEqual(reused.number, 2)
        self.assertNotEqual(reused.open_id, second.open_id)  # old buttons can't reach it

    def test_closed_offer_holds_its_number(self):
        first = self.offer()
        self.db.take_open(first.open_id)
        self.db.purge_closed_open(time.time() + OPEN_NUMBER_HOLD - 60)
        self.assertEqual(self.offer().number, 2)
        # Closed ones are invisible apart from that.
        self.assertIsNone(self.db.get_open_by_number(GUILD, 1))
        self.assertEqual([o.number for o in self.db.list_open(GUILD)], [2])
        self.assertEqual(self.db.count_open(GUILD, OFFERER), 1)

    def test_purge_keeps_open_offers(self):
        item = self.offer()
        self.db.purge_closed_open(time.time() + 100 * OPEN_NUMBER_HOLD)
        self.assertEqual(self.db.get_open(item.open_id), item)

    def test_put_back_after_unlinking_does_nothing(self):
        item = self.db.take_open(self.offer().open_id)
        self.db.delete_user(OFFERER)
        self.db.put_back_open(item)
        self.assertEqual(self.db.list_open(), [])

    def test_list_and_unlink(self):
        self.db.create_open(GUILD, OFFERER, GamePrefs(), None)
        self.db.create_open(200, OFFERER, GamePrefs(), None)
        self.db.create_open(GUILD, ACCEPTOR, GamePrefs(), None)
        self.assertEqual(len(self.db.list_open(GUILD)), 2)
        self.assertEqual(len(self.db.list_open()), 3)
        self.assertEqual(self.db.guilds_with_challenges(OFFERER), {GUILD, 200})
        self.db.delete_user(OFFERER)
        self.assertEqual([o.challenger_id for o in self.db.list_open()], [ACCEPTOR])


class OpenTextTests(unittest.TestCase):
    def setUp(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        self.item = db.get_open(db.create_open(GUILD, OFFERER, GamePrefs(), None))

    def test_board_lists_open_first(self):
        text = render_games([], str, open_challenges=[self.item])
        self.assertEqual(
            text,
            "**Open: anyone can accept**\n"
            "**#1** <@1> · 19×19 live (20m+5x30s), Japanese, unranked, automatic colors"
            " · `/ogs accept 1`",
        )

    def test_message(self):
        self.assertIn("`/ogs accept 1`", open_text(self.item, "p1"))
        self.assertEqual(
            open_text(self.item, "p1"),
            "**Open challenge #1:** <@1> (**p1**) offers 19×19 live (20m+5x30s), Japanese,"
            " unranked, automatic colors. Take it with `/ogs accept 1`.",
        )
        closed = open_text(self.item, "p1", "Withdrawn.")
        self.assertTrue(closed.endswith("automatic colors. **Withdrawn.**"))
        self.assertNotIn("/ogs accept", closed)

    def test_expiry(self):
        self.assertFalse(is_expired(self.item, self.item.created_at + OPEN_MAX_AGE - 1))
        self.assertTrue(is_expired(self.item, self.item.created_at + OPEN_MAX_AGE + 1))
        slow = SimpleNamespace(prefs=GamePrefs(time_control="correspondence"),
                               created_at=self.item.created_at)
        self.assertFalse(is_expired(slow, self.item.created_at + OPEN_MAX_AGE + 1))

    def test_old_buttons_keep_their_ids(self):
        ids = [OpenButton(7, action).custom_id for action in ("accept", "withdraw")]
        self.assertEqual(ids, ["ogs:open:accept:7", "ogs:open:withdraw:7"])


class OpenCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        for discord_id in (OFFERER, ACCEPTOR):
            tokens = TokenSet(f"token{discord_id}", "r", 9e12)
            self.db.save_account(discord_id, discord_id * 10, f"p{discord_id}", tokens)
        self.ogs = mock.Mock(
            challenge_player=mock.AsyncMock(return_value={"challenge": 5, "game": 9}),
            accept_challenge=mock.AsyncMock(),
            game_url=lambda g: f"https://ogs/game/{g}",
        )
        self.boards = mock.Mock(update=mock.AsyncMock(), close_open_message=mock.AsyncMock())
        self.cog = OGSCog(SimpleNamespace(db=self.db, ogs=self.ogs, boards=self.boards))

    def interaction(self, user_id, channel_id=CHANNEL):
        interaction = mock.Mock(guild_id=GUILD, channel_id=channel_id)
        interaction.user = mock.Mock(id=user_id, mention=f"<@{user_id}>", display_name=f"User{user_id}")
        interaction.response.send_message = mock.AsyncMock()
        interaction.response.defer = mock.AsyncMock()
        interaction.followup.send = mock.AsyncMock()
        interaction.original_response = mock.AsyncMock(return_value=mock.Mock(id=900))
        return interaction

    async def offer(self, user_id=OFFERER, **options):
        interaction = self.interaction(user_id)
        await self.cog.open.callback(self.cog, interaction, **options)
        self.cog.challenge_cooldown.release(user_id)
        return interaction

    async def accept(self, number=1, user_id=ACCEPTOR, **options):
        interaction = self.interaction(user_id)
        await self.cog.accept.callback(self.cog, interaction, number, **options)
        return interaction

    def reply(self, interaction):
        sent = interaction.response.send_message.await_args or interaction.followup.send.await_args
        return sent.args[0]

    async def test_offer_is_posted_and_stored(self):
        interaction = await self.offer(name="Friendly")
        text = self.reply(interaction)
        self.assertIn("**Open challenge #1:** <@1> (**p1**)", text)
        self.assertNotIn("view", interaction.response.send_message.await_args.kwargs)
        item = self.db.get_open(1)
        self.assertEqual((item.channel_id, item.message_id, item.name), (CHANNEL, 900, "Friendly"))
        self.boards.update.assert_awaited_once_with(GUILD)
        self.ogs.challenge_player.assert_not_awaited()  # nothing on OGS yet

    async def test_offer_limit(self):
        for _ in range(MAX_OPEN_PER_PLAYER):
            await self.offer()
        interaction = await self.offer()
        self.assertIn("already have", self.reply(interaction))
        self.assertEqual(self.db.count_open(GUILD, OFFERER), MAX_OPEN_PER_PLAYER)

    async def test_offer_needs_a_link_and_another_channel(self):
        self.assertIn("/ogs link", self.reply(await self.offer(user_id=STRANGER)))
        self.db.set_board(GUILD, CHANNEL, 55)
        self.assertIn("game board", self.reply(await self.offer()))
        self.assertEqual(self.db.list_open(), [])
        interaction = self.interaction(ACCEPTOR)
        await self.cog.accept.callback(self.cog, interaction, 1)
        self.assertIn("game board", self.reply(interaction))

    async def test_accept_starts_the_game(self):
        await self.offer()
        interaction = await self.accept()
        body = self.ogs.challenge_player.await_args.args[2]
        self.ogs.challenge_player.assert_awaited_once_with("token1", 20, body)
        self.assertEqual(body["game"]["name"], "p1 vs p2")
        self.ogs.accept_challenge.assert_awaited_once_with("token2", 5)
        stored = self.db.get_challenge(5)
        self.assertEqual((stored.challenger_id, stored.opponent_id, stored.state), (OFFERER, ACCEPTOR, UNDERWAY))
        self.assertIsNone(self.db.get_open(1))
        self.assertIn("The game has started on OGS: https://ogs/game/9", self.reply(interaction))
        self.boards.close_open_message.assert_awaited_once()
        self.boards.update.assert_awaited_with(GUILD)

    def test_only_open_offers_variable(self):
        def values(command):
            option = next(p for p in command.parameters if p.name == "handicap")
            return [c.value for c in option.choices]

        self.assertIn(VARIABLE, values(self.cog.open))
        for command in (self.cog.accept, self.cog.challenge, self.cog.prefs):
            self.assertIn("9", values(command))
            self.assertNotIn(VARIABLE, values(command))

    async def test_variable_handicap(self):
        text = self.reply(await self.offer(handicap=pick(VARIABLE)))
        self.assertIn("handicap set by whoever accepts", text)
        self.assertIn("pick the `handicap`", text)
        # Without a pick, the offer stays open.
        self.assertIn("fill in `handicap`", self.reply(await self.accept()))
        self.assertIsNotNone(self.db.get_open(1))
        self.ogs.challenge_player.assert_not_awaited()

        interaction = await self.accept(handicap=pick("3"))
        self.assertEqual(self.ogs.challenge_player.await_args.args[2]["game"]["handicap"], 3)
        self.assertIn("3-stone handicap", self.db.get_challenge(5).summary)
        self.assertIn("They picked: 3-stone handicap.", self.reply(interaction))

    async def test_variable_can_be_even(self):
        await self.offer(handicap=pick(VARIABLE))
        await self.accept(handicap=pick("none"))
        self.assertEqual(self.ogs.challenge_player.await_args.args[2]["game"]["handicap"], 0)

    async def test_rejected_variable_offer_stays_variable(self):
        self.ogs.challenge_player.side_effect = OGSError(400, "bad")
        await self.offer(handicap=pick(VARIABLE))
        with self.assertLogs("ogsbot.commands", "WARNING"):
            await self.accept(handicap=pick("3"))
        self.assertEqual(self.db.get_open(1).prefs.handicap, VARIABLE)

    async def test_cant_change_a_set_handicap(self):
        await self.offer(handicap=pick("2"))
        self.assertIn("already set (2-stone handicap)", self.reply(await self.accept(handicap=pick("9"))))
        self.assertIsNotNone(self.db.get_open(1))
        await self.accept()
        self.assertEqual(self.ogs.challenge_player.await_args.args[2]["game"]["handicap"], 2)

    async def test_failed_accept_leaves_a_normal_challenge(self):
        self.ogs.accept_challenge.side_effect = OGSError(400, "no")
        await self.offer()
        with self.assertLogs("ogsbot.commands", "WARNING"):
            interaction = await self.accept()
        self.assertEqual(self.db.get_challenge(5).state, PENDING)
        self.assertIn("accept it on OGS", self.reply(interaction))
        view = interaction.followup.send.await_args.kwargs["view"]
        self.assertEqual(view.children[0].custom_id, "ogs:close:5")

    async def test_rejected_challenge_puts_the_offer_back(self):
        self.ogs.challenge_player.side_effect = OGSError(400, "bad")
        await self.offer()
        with self.assertLogs("ogsbot.commands", "WARNING"):
            await self.accept()
        self.assertIsNotNone(self.db.get_open(1))
        self.boards.close_open_message.assert_not_awaited()

    async def test_cant_accept_own_unknown_or_unlinked(self):
        await self.offer()
        self.assertIn("your own", self.reply(await self.accept(user_id=OFFERER)))
        self.assertIn("no open challenge #42", self.reply(await self.accept(number=42)))
        self.assertIn("/ogs link", self.reply(await self.accept(user_id=STRANGER)))
        self.ogs.challenge_player.assert_not_awaited()

    async def test_only_one_taker(self):
        await self.offer()
        await self.accept()
        self.db.save_account(STRANGER, 30, "p3", TokenSet("token3", "r", 9e12))
        self.assertIn("no open challenge", self.reply(await self.accept(user_id=STRANGER)))
        self.assertEqual(self.ogs.challenge_player.await_count, 1)

    async def test_withdraw_only_by_offerer(self):
        await self.offer()
        await self.cog.withdraw.callback(self.cog, self.interaction(ACCEPTOR), 1)
        self.assertIsNotNone(self.db.get_open(1))
        await self.cog.withdraw.callback(self.cog, self.interaction(OFFERER), 1)
        self.assertIsNone(self.db.get_open(1))
        self.assertEqual(self.boards.close_open_message.await_args.args[1], "Withdrawn.")

    async def test_commands_use_the_number_not_the_id(self):
        self.db.create_open(200, OFFERER, GamePrefs(), None)  # open_id 1, on another server
        self.assertIn("#1:", self.reply(await self.offer()))  # open_id 2
        self.assertIn("open challenge #1.", (await self.accept()).followup.send.await_args.args[0])
        self.assertIsNone(self.db.get_open(2))
        self.assertIsNotNone(self.db.get_open(1))

    async def test_old_button_on_a_closed_offer(self):
        await self.offer()
        self.db.take_open(1)
        interaction = self.interaction(ACCEPTOR)
        interaction.client.get_cog.side_effect = {"OGSCog": self.cog}.get
        await OpenButton(1, "accept").callback(interaction)
        self.assertIn("isn't here any more", self.reply(interaction))
        self.ogs.challenge_player.assert_not_awaited()

    async def test_old_buttons_reach_the_cog(self):
        await self.offer()
        interaction = self.interaction(OFFERER)
        interaction.client.get_cog.side_effect = {"OGSCog": self.cog}.get
        match = OpenButton.__discord_ui_compiled_template__.fullmatch("ogs:open:withdraw:1")
        button = await OpenButton.from_custom_id(interaction, None, match)
        await button.callback(interaction)
        self.assertIsNone(self.db.get_open(1))


class ExpiryTests(unittest.IsolatedAsyncioTestCase):
    async def test_poller_withdraws_old_offers(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        old = db.create_open(GUILD, OFFERER, GamePrefs(), None)
        new = db.create_open(GUILD, OFFERER, GamePrefs(), None)
        db.conn.execute("UPDATE open_challenges SET created_at = 0 WHERE open_id = ?", (old,))
        boards = mock.Mock(update=mock.AsyncMock(), close_open_message=mock.AsyncMock())
        poller = GamePoller(db, mock.Mock(), None, boards)
        await poller.tick()
        self.assertIsNone(db.get_open(old))
        self.assertIsNotNone(db.get_open(new))
        boards.close_open_message.assert_awaited_once()
        boards.update.assert_awaited_once_with(GUILD)

    async def test_poller_frees_old_numbers(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        db.take_open(db.create_open(GUILD, OFFERER, GamePrefs(), None))
        db.conn.execute("UPDATE open_challenges SET closed_at = 0")
        await GamePoller(db, mock.Mock(), None, mock.Mock()).tick()
        self.assertEqual(db.get_open(db.create_open(GUILD, OFFERER, GamePrefs(), None)).number, 1)


if __name__ == "__main__":
    unittest.main()
