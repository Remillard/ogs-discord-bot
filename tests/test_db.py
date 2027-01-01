import os
import sqlite3
import tempfile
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

        self.db.delete_user(1)
        self.assertIsNone(self.db.get_account(1))

    def test_prefs_default_and_save(self):
        self.assertEqual(self.db.get_prefs(7), GamePrefs())
        self.db.save_prefs(7, GamePrefs(size=9))
        self.assertEqual(self.db.get_prefs(7).size, 9)

    def test_oauth_state_is_single_use(self):
        state = self.db.create_oauth_state(5, 100)
        self.assertEqual(self.db.consume_oauth_state(state), (5, 100))
        self.assertIsNone(self.db.consume_oauth_state(state))
        self.assertIsNone(self.db.consume_oauth_state("unknown"))

    def test_oauth_state_expires(self):
        state = self.db.create_oauth_state(5, 100)
        later = time.time() + db_module.OAUTH_STATE_MAX_AGE + 1
        with mock.patch.object(db_module.time, "time", return_value=later):
            self.assertIsNone(self.db.consume_oauth_state(state))

    def test_challenges(self):
        self.db.record_challenge(Challenge(10, 20, 1, 2, 3, 100))
        self.assertEqual(self.db.get_challenge(10), Challenge(10, 20, 1, 2, 3, 100))
        self.db.delete_challenge(10)
        self.assertIsNone(self.db.get_challenge(10))

    def test_delete_user_removes_every_trace(self):
        for discord_id in (1, 2):
            self.db.save_account(discord_id, 42, "p", TokenSet("a", "r", 9e12))
            self.db.save_prefs(discord_id, GamePrefs(size=9))
            self.db.opt_in(discord_id, 100)
            self.db.create_oauth_state(discord_id, 100)
        self.db.record_challenge(Challenge(10, 20, 1, 2, 3, 100))
        self.db.record_challenge(Challenge(11, 21, 2, 1, 3, 100))
        self.db.record_challenge(Challenge(12, 22, 2, 3, 3, 100))
        self.db.create_open(100, 1, GamePrefs(), None)
        self.db.take_open(self.db.create_open(100, 1, GamePrefs(), None))  # closed, holds its number
        self.db.create_open(100, 2, GamePrefs(), None)
        self.db.delete_user(1)

        # Every table, so a new one that stores people has to be handled too.
        tables = self.db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        for (table,) in tables.fetchall():
            for row in map(dict, self.db.conn.execute(f"SELECT * FROM {table}").fetchall()):
                for column in ("discord_id", "challenger_id", "opponent_id"):
                    self.assertNotEqual(row.get(column), 1, table)
        self.assertIsNotNone(self.db.get_account(2))
        self.assertEqual(self.db.get_prefs(2).size, 9)
        self.assertTrue(self.db.get_availability(2, 100))
        self.assertIsNotNone(self.db.get_challenge(12))


class MigrationTests(unittest.TestCase):
    """Open a database made by the first hosted version."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "old.sqlite3")
        conn = sqlite3.connect(self.path)
        conn.executescript(db_module.SCHEMA)
        conn.execute("INSERT INTO accounts VALUES (1, 42, 'player', 'a', 'r', 9e12)")
        conn.execute("INSERT INTO challenges VALUES (10, 20, 1, 2, 3, 0)")
        conn.execute("INSERT INTO oauth_states VALUES ('s', 5, ?)", (time.time(),))
        conn.commit()
        conn.close()

    def open(self, home_guild_id=None):
        db = Database(self.path, home_guild_id=home_guild_id)
        self.addCleanup(db.close)
        return db

    def test_existing_data_moves_to_the_home_server(self):
        db = self.open(100)
        self.assertEqual(db.get_account(1).ogs_username, "player")
        self.assertIs(db.get_availability(1, 100), True)
        self.assertIsNone(db.get_availability(1, 200))
        self.assertEqual(db.get_challenge(10), Challenge(10, 20, 1, 2, 3, 100))
        self.assertEqual(db.consume_oauth_state("s"), (5, 100))

    def test_open_challenges_keep_their_numbers(self):
        with mock.patch.object(db_module, "_MIGRATIONS", db_module._MIGRATIONS[:4]):
            old = self.open(100)
            old.conn.execute(
                "INSERT INTO open_challenges VALUES (12, 100, 1, 3, 900, '{}', NULL, 0)"
            )
            old.conn.commit()
        db = self.open(100)
        self.assertEqual(db.get_open_by_number(100, 12).open_id, 12)
        self.assertEqual(db.get_open(db.create_open(100, 1, GamePrefs(), None)).number, 1)

    def test_runs_only_once(self):
        db = self.open(100)
        db.set_availability(1, False, 100)
        self.assertIs(self.open(100).get_availability(1, 100), False)

    def test_warns_without_a_home_server(self):
        with self.assertLogs("ogsbot.db", "WARNING"):
            db = self.open()
        self.assertIsNone(db.get_availability(1, 100))

    def test_failed_step_changes_nothing(self):
        def broken(conn, home_guild_id):
            db_module._add_guilds(conn, home_guild_id)
            raise sqlite3.OperationalError("oops")

        with mock.patch.object(db_module, "_MIGRATIONS", [broken]):
            with self.assertRaises(sqlite3.OperationalError):
                self.open(100)
        self.assertIs(self.open(100).get_availability(1, 100), True)

    def test_refuses_a_newer_database(self):
        self.open(100).conn.execute("PRAGMA user_version = 99")
        with self.assertRaisesRegex(RuntimeError, "newer version"):
            self.open(100)


if __name__ == "__main__":
    unittest.main()
