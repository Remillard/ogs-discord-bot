import unittest

from ogsbot.ogs import parse_challenge_response
from ogsbot.settings import (
    GamePrefs,
    VARIABLE,
    build_challenge,
    describe_prefs,
    describe_time_control,
)
from ogsbot.time_control import format_duration


class GamePrefsTests(unittest.TestCase):
    def test_overrides_ignore_none(self):
        prefs = GamePrefs().with_overrides(size=9, rules=None)
        self.assertEqual(prefs.size, 9)
        self.assertEqual(prefs.rules, "japanese")

    def test_invalid_override_raises(self):
        with self.assertRaises(ValueError):
            GamePrefs().with_overrides(size=11)

    def test_from_dict_skips_bad_values(self):
        prefs = GamePrefs.from_dict({"size": 13, "rules": "bogus", "extra": 1})
        self.assertEqual(prefs.size, 13)
        self.assertEqual(prefs.rules, "japanese")

    def test_round_trip(self):
        prefs = GamePrefs(size=9, rules="chinese", ranked=True, handicap="auto")
        self.assertEqual(GamePrefs.from_dict(prefs.to_dict()), prefs)


class ChallengeBodyTests(unittest.TestCase):
    def test_byoyomi_body(self):
        body = build_challenge(GamePrefs(size=13, rules="aga", time_control="live"), "test")
        game = body["game"]
        self.assertEqual((game["width"], game["height"]), (13, 13))
        self.assertEqual(game["rules"], "aga")
        self.assertEqual(game["time_control"], "byoyomi")
        tc = game["time_control_parameters"]
        self.assertEqual(tc["time_control"], "byoyomi")
        self.assertEqual(tc["system"], "byoyomi")
        self.assertEqual(tc["main_time"], 1200)
        self.assertNotIn("komi", game)
        self.assertEqual(body["challenger_color"], "automatic")

    def test_handicap(self):
        self.assertEqual(build_challenge(GamePrefs(handicap="auto"), "x")["game"]["handicap"], -1)
        self.assertEqual(build_challenge(GamePrefs(), "x")["game"]["handicap"], 0)

    def test_handicap_stones(self):
        for stones in range(1, 10):
            prefs = GamePrefs(handicap=str(stones))
            self.assertEqual(build_challenge(prefs, "x")["game"]["handicap"], stones)
            self.assertEqual(GamePrefs.from_dict(prefs.to_dict()), prefs)
        self.assertIn("3-stone handicap", describe_prefs(GamePrefs(handicap="3")))
        for bad in ("0", "10", "-1", 3):
            with self.assertRaises(ValueError):
                GamePrefs().with_overrides(handicap=bad)

    def test_stones_need_a_known_color(self):
        for handicap in ("3", VARIABLE):
            with self.assertRaisesRegex(ValueError, "random color"):
                GamePrefs(color="random").with_overrides(handicap=handicap)
        for handicap in ("none", "auto"):
            GamePrefs(color="random").with_overrides(handicap=handicap)

    def test_variable_handicap_is_never_sent(self):
        with self.assertRaises(ValueError):
            build_challenge(GamePrefs(handicap=VARIABLE), "x")

    def test_name_truncated(self):
        body = build_challenge(GamePrefs(), "n" * 200)
        self.assertEqual(len(body["game"]["name"]), 60)

    def test_presets_are_not_mutated(self):
        build_challenge(GamePrefs(time_control="blitz"), "x")
        body = build_challenge(GamePrefs(time_control="blitz"), "x")
        self.assertIs(body["game"]["time_control_parameters"]["pause_on_weekends"], False)


class FormattingTests(unittest.TestCase):
    def test_format_duration(self):
        self.assertEqual(format_duration(30), "30s")
        self.assertEqual(format_duration(90), "1m30s")
        self.assertEqual(format_duration(3 * 86400), "3d")

    def test_describe(self):
        self.assertEqual(describe_time_control("live"), "byo-yomi 20m + 5×30s")
        self.assertEqual(describe_time_control("correspondence"), "Fischer 3d + 1d/move, max 7d")


class ResponseParsingTests(unittest.TestCase):
    def test_game_object(self):
        self.assertEqual(parse_challenge_response({"challenge": 5, "game": {"id": 9}}), (5, 9))

    def test_game_id(self):
        self.assertEqual(parse_challenge_response({"challenge": "5", "game": 9}), (5, 9))

    def test_missing(self):
        self.assertEqual(parse_challenge_response({}), (None, None))


if __name__ == "__main__":
    unittest.main()
