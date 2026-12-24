import unittest

from ogsbot.db import Challenge, Database
from ogsbot.games import EMPTY_LIST, FINISHED, PENDING, UNDERWAY, game_state, render_games
from ogsbot.settings import GamePrefs, describe_color, describe_prefs, summarize_prefs

GUILD = 100


def url(game_id):
    return f"https://ogs/game/{game_id}"


def challenge(challenge_id, state=PENDING, **fields):
    defaults = dict(game_id=challenge_id + 1000, challenger_id=1, opponent_id=2,
                    channel_id=3, guild_id=GUILD, summary="9×9 live, Japanese, unranked")
    defaults.update(fields)
    return Challenge(challenge_id, state=state, **defaults)


class GameStateTests(unittest.TestCase):
    def test_states_seen_on_ogs(self):
        self.assertEqual(game_state({"started": None, "ended": None, "black": None}), PENDING)
        self.assertEqual(game_state({"started": "2026-12-16T10:00", "ended": None}), UNDERWAY)
        # black_lost and white_lost are true during the game, so they mustn't matter.
        underway = {"started": "x", "ended": None, "black_lost": True, "white_lost": True}
        self.assertEqual(game_state(underway), UNDERWAY)
        self.assertEqual(game_state({"started": "x", "ended": "y"}), FINISHED)


class RenderTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(render_games([], url), EMPTY_LIST)

    def test_sections_and_links(self):
        text = render_games([challenge(1), challenge(2, UNDERWAY, challenger_id=5)], url)
        self.assertEqual(
            text,
            "**Underway**\n"
            "<@5> vs <@2> · 9×9 live, Japanese, unranked · [Open on OGS](https://ogs/game/1002)\n"
            "\n"
            "**Waiting for an answer**\n"
            "<@1> → <@2> · 9×9 live, Japanese, unranked",
        )

    def test_waiting_games_have_no_link_and_old_rows_no_summary(self):
        self.assertEqual(render_games([challenge(1, summary=None)], url),
                         "**Waiting for an answer**\n<@1> → <@2>")

    def test_long_lists_are_cut_short(self):
        rows = [challenge(i, UNDERWAY) for i in range(40)] + [challenge(100 + i) for i in range(40)]
        text = render_games(rows, url, max_length=1000)
        self.assertLessEqual(len(text), 1000)
        shown = text.count("\n<@")
        self.assertTrue(text.endswith(f"…and {80 - shown} more"))
        self.assertNotIn("Waiting", text)  # no heading with nothing under it


class SummaryTests(unittest.TestCase):
    def test_summary(self):
        self.assertEqual(
            summarize_prefs(GamePrefs(), "<@1>"),
            "19×19 live (20m+5x30s), Japanese, unranked, automatic colors",
        )
        prefs = GamePrefs(size=9, rules="aga", time_control="custom", custom_time="1d+1h",
                          ranked=True, color="black", handicap="auto")
        self.assertEqual(
            summarize_prefs(prefs, "<@1>"),
            "9×9 correspondence (1d+1h max 2d), AGA, ranked, automatic handicap, <@1> plays Black",
        )

    def test_color_names_the_sender(self):
        self.assertEqual(describe_color("random"), "random colors")
        self.assertEqual(describe_color("white"), "you play White")
        self.assertEqual(describe_color("white", "<@1>"), "<@1> plays White")
        self.assertTrue(describe_prefs(GamePrefs(color="black")).endswith(", you play Black"))


class DatabaseTests(unittest.TestCase):
    def test_list_by_server_and_state(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        db.record_challenge(challenge(1))
        db.record_challenge(challenge(2, UNDERWAY))
        db.record_challenge(challenge(3, FINISHED))
        db.record_challenge(challenge(4, guild_id=200))
        listed = db.list_games(GUILD, (PENDING, UNDERWAY))
        self.assertEqual([c.challenge_id for c in listed], [1, 2])
        db.set_game_state(1, UNDERWAY, 50.0)
        self.assertEqual(db.get_challenge(1), challenge(1, UNDERWAY, checked_at=50.0))


if __name__ == "__main__":
    unittest.main()
