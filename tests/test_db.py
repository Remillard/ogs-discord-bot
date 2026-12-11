import time
import unittest
from unittest import mock

from ogsbot import db as db_module
from ogsbot.db import Challenge, Database
from ogsbot.ogs import TokenSet
from ogsbot.settings import GamePrefs


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")

    def tearDown(self):
        self.db.close()

    def test_account_round_trip(self):
        tokens = TokenSet("access", "refresh", 123.0)
        self.db.save_account(1, 42, "player", tokens)
        account = self.db.get_account(1)
        self.assertEqual((account.ogs_id, account.ogs_username, account.access_token), (42, "player", "access"))

        self.db.update_tokens(1, TokenSet("new", "r2", 456.0))
        self.assertEqual(self.db.get_account(1).access_token, "new")

        self.assertTrue(self.db.delete_account(1))
        self.assertIsNone(self.db.get_account(1))
        self.assertFalse(self.db.delete_account(1))

    def test_prefs_default_and_save(self):
        self.assertEqual(self.db.get_prefs(7), GamePrefs())
        self.db.save_prefs(7, GamePrefs(size=9))
        self.assertEqual(self.db.get_prefs(7).size, 9)

    def test_oauth_state_is_single_use(self):
        state = self.db.create_oauth_state(5)
        self.assertEqual(self.db.consume_oauth_state(state), 5)
        self.assertIsNone(self.db.consume_oauth_state(state))
        self.assertIsNone(self.db.consume_oauth_state("unknown"))

    def test_oauth_state_expires(self):
        state = self.db.create_oauth_state(5)
        later = time.time() + db_module.OAUTH_STATE_MAX_AGE + 1
        with mock.patch.object(db_module.time, "time", return_value=later):
            self.assertIsNone(self.db.consume_oauth_state(state))

    def test_challenges(self):
        self.db.record_challenge(Challenge(10, 20, 1, 2, 3))
        self.assertEqual(self.db.get_challenge(10).game_id, 20)
        self.db.delete_challenge(10)
        self.assertIsNone(self.db.get_challenge(10))


if __name__ == "__main__":
    unittest.main()
