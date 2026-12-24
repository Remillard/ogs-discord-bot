import unittest
from types import SimpleNamespace
from unittest import mock

from ogsbot.commands import OGSCog
from ogsbot.db import Database
from ogsbot.ogs import TokenSet
from ogsbot.settings import CUSTOM, GamePrefs, build_challenge, describe_prefs, time_overrides
from ogsbot.time_control import custom_time_text, game_speed, parse_custom_time


class ParsingTests(unittest.TestCase):
    def test_formats(self):
        cases = {
            "30m+10s": ("fischer", 1800, 10, 3600),
            "30m + 10s max 45m": ("fischer", 1800, 10, 2700),
            "1h30m+10m max 3h": ("fischer", 5400, 600, 10800),
            "30 min + 10 sec/move": ("fischer", 1800, 10, 3600),
            "3d+1d": ("fischer", 3 * 86400, 86400, 6 * 86400),
            "20m+5x30s": ("byoyomi", 1200, 30, 5),
            "20M + 5 × 30S": ("byoyomi", 1200, 30, 5),
            "0+5x30s": ("byoyomi", 0, 30, 5),
            "20m+10m/25": ("canadian", 1200, 600, 25),
        }
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(tuple(parse_custom_time(text).values()), expected)

    def test_unreadable_or_out_of_range(self):
        for text in (
            "", "fast", "30m", "30+10", "30m+10", "20m+5x30", "30m+0s", "40d+1d", "1s+1s",
            "30m+10s max 10m", "20m+0x30s", "20m+999x30s", "20m+10m/0", "20m+10m/60",
            "9999999999d+1d",
        ):
            with self.subTest(text), self.assertRaises(ValueError):
                parse_custom_time(text)

    def test_saved_text_reads_back_the_same(self):
        for text in ("30m+10s", "1h30m+10m max 3h", "0+5x30s", "20m+5x1m30s", "20m+10m/25"):
            params = parse_custom_time(text)
            self.assertEqual(parse_custom_time(custom_time_text(params)), params)

    def test_speed(self):
        self.assertEqual(game_speed(parse_custom_time("30m+10s"), 19), "live")
        self.assertEqual(game_speed(parse_custom_time("3m+2s"), 19), "blitz")
        self.assertEqual(game_speed(parse_custom_time("3d+1d"), 19), "correspondence")
        # The same clock gives more time per move on a small board.
        self.assertEqual(game_speed(parse_custom_time("5m+5s"), 19), "blitz")
        self.assertEqual(game_speed(parse_custom_time("5m+5s"), 9), "live")


class PrefsTests(unittest.TestCase):
    def test_typing_a_time_selects_custom(self):
        for choice in (None, CUSTOM):
            prefs = GamePrefs().with_overrides(**time_overrides(choice, "30m+10s"))
            self.assertEqual((prefs.time_control, prefs.custom_time), (CUSTOM, "30m+10s max 1h"))

    def test_preset_and_custom_time_conflict(self):
        with self.assertRaises(ValueError):
            time_overrides("live", "30m+10s")

    def test_custom_without_a_saved_time(self):
        with self.assertRaisesRegex(ValueError, "30m\\+10s"):
            GamePrefs().with_overrides(**time_overrides(CUSTOM, None))

    def test_switching_to_a_preset_keeps_the_saved_time(self):
        prefs = GamePrefs().with_overrides(**time_overrides(None, "30m+10s"))
        prefs = prefs.with_overrides(**time_overrides("live", None))
        self.assertEqual(prefs.time_control, "live")
        again = prefs.with_overrides(**time_overrides(CUSTOM, None))
        self.assertEqual(again.custom_time, "30m+10s max 1h")

    def test_stored_prefs_load_in_any_key_order(self):
        data = {"time_control": CUSTOM, "custom_time": "30m+10s max 1h", "size": 9}
        prefs = GamePrefs.from_dict(data)
        self.assertEqual((prefs.time_control, prefs.size), (CUSTOM, 9))
        self.assertEqual(GamePrefs.from_dict(prefs.to_dict()), prefs)

    def test_prefs_saved_by_older_versions(self):
        prefs = GamePrefs.from_dict({"size": 13, "time_control": "rapid"})
        self.assertEqual((prefs.time_control, prefs.custom_time), ("rapid", ""))

    def test_challenge_body(self):
        prefs = GamePrefs(custom_time="30m+10s max 1h", time_control=CUSTOM)
        game = build_challenge(prefs, "x")["game"]
        self.assertEqual(game["time_control"], "fischer")
        self.assertEqual(
            game["time_control_parameters"],
            {
                "system": "fischer",
                "time_control": "fischer",
                "speed": "live",
                "initial_time": 1800,
                "time_increment": 10,
                "max_time": 3600,
                "pause_on_weekends": False,
            },
        )
        self.assertIn("custom (Fischer 30m + 10s/move, max 1h)", describe_prefs(prefs))


class CommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        for discord_id in (1, 2):
            self.db.save_account(discord_id, discord_id, "p", TokenSet("a", "r", 9e12))
            self.db.opt_in(discord_id, 100)
        self.ogs = mock.Mock(challenge_player=mock.AsyncMock(return_value={}))
        self.cog = OGSCog(SimpleNamespace(db=self.db, ogs=self.ogs, boards=mock.Mock(update=mock.AsyncMock())))
        self.interaction = mock.Mock(guild_id=100, user=mock.Mock(id=1, mention="<@1>", display_name="One"))
        self.interaction.response.send_message = mock.AsyncMock()
        self.interaction.response.defer = mock.AsyncMock()
        self.interaction.followup.send = mock.AsyncMock()

    async def test_prefs_saves_and_reports_it(self):
        await self.cog.prefs.callback(self.cog, self.interaction, custom_time="30m+10s")
        self.assertEqual(self.db.get_prefs(1).custom_time, "30m+10s max 1h")
        live = SimpleNamespace(value="live")
        await self.cog.prefs.callback(self.cog, self.interaction, time_control=live)
        reply = self.interaction.response.send_message.await_args.args[0]
        self.assertIn("Saved custom time: Fischer 30m + 10s/move", reply)

    async def test_challenge_uses_a_typed_time_without_saving_it(self):
        self.db.save_prefs(1, GamePrefs(custom_time="30m+10s max 1h", time_control=CUSTOM))
        opponent = mock.Mock(id=2, bot=False, mention="<@2>", display_name="Two")
        await self.cog.challenge.callback(
            self.cog, self.interaction, opponent, custom_time="45m+15s"
        )
        body = self.ogs.challenge_player.await_args.args[2]
        self.assertEqual(body["game"]["time_control_parameters"]["initial_time"], 2700)
        self.assertEqual(self.db.get_prefs(1).custom_time, "30m+10s max 1h")


if __name__ == "__main__":
    unittest.main()
