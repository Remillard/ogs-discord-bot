import os
import tempfile
import unittest

from cryptography.fernet import Fernet

from ogsbot.db import Database
from ogsbot.ogs import TokenSet
from ogsbot.token_cipher import PREFIX, TokenCipher, TokenKeyError

TOKENS = TokenSet("access", "refresh", 123.0)


def new_cipher():
    return TokenCipher(Fernet.generate_key().decode())


class TokenEncryptionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "test.sqlite3")

    def open(self, cipher=None):
        db = Database(self.path, cipher)
        self.addCleanup(db.close)
        return db

    def stored(self, db):
        return tuple(db.conn.execute("SELECT access_token, refresh_token FROM accounts").fetchone())

    def loaded(self, db):
        account = db.get_account(1)
        return account.access_token, account.refresh_token

    def test_off_by_default(self):
        for cipher in (None, TokenCipher(""), TokenCipher(None)):
            db = self.open(cipher)
            db.save_account(1, 42, "player", TOKENS)
            self.assertEqual(self.stored(db), ("access", "refresh"))

    def test_encrypts_on_save_and_update(self):
        db = self.open(new_cipher())
        db.save_account(1, 42, "player", TOKENS)
        self.assertTrue(all(value.startswith(PREFIX) for value in self.stored(db)))
        self.assertEqual(self.loaded(db), ("access", "refresh"))

        db.update_tokens(1, TokenSet("a2", "r2", 456.0))
        self.assertTrue(all(value.startswith(PREFIX) for value in self.stored(db)))
        self.assertEqual(self.loaded(db), ("a2", "r2"))

    def test_turning_it_on_encrypts_existing_tokens(self):
        db = self.open()
        db.save_account(1, 42, "player", TOKENS)
        db.close()

        db = self.open(new_cipher())
        self.assertTrue(all(value.startswith(PREFIX) for value in self.stored(db)))
        self.assertEqual(self.loaded(db), ("access", "refresh"))

    def test_missing_or_wrong_key_fails_on_open(self):
        db = self.open(new_cipher())
        db.save_account(1, 42, "player", TOKENS)
        db.close()
        for cipher in (None, new_cipher()):
            with self.assertRaises(TokenKeyError):
                self.open(cipher)

    def test_malformed_key(self):
        with self.assertRaises(TokenKeyError):
            TokenCipher("not a key")


if __name__ == "__main__":
    unittest.main()
