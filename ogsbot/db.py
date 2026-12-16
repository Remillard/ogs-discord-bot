"""SQLite storage for linked accounts, preferences, OAuth states and challenges."""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
from dataclasses import dataclass
from typing import Optional

from .ogs import TokenSet
from .settings import GamePrefs
from .token_cipher import TokenCipher

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    discord_id    INTEGER PRIMARY KEY,
    ogs_id        INTEGER NOT NULL,
    ogs_username  TEXT NOT NULL,
    access_token  TEXT NOT NULL,
    refresh_token TEXT NOT NULL,
    expires_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS prefs (
    discord_id INTEGER PRIMARY KEY,
    data       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_states (
    state      TEXT PRIMARY KEY,
    discord_id INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS challenges (
    challenge_id  INTEGER PRIMARY KEY,
    game_id       INTEGER,
    challenger_id INTEGER NOT NULL,
    opponent_id   INTEGER NOT NULL,
    channel_id    INTEGER,
    created_at    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS availability (
    discord_id INTEGER NOT NULL,
    guild_id   INTEGER NOT NULL,  -- EVERYWHERE (0) for the setting that covers all servers
    available  INTEGER NOT NULL,
    PRIMARY KEY (discord_id, guild_id)
);
"""

EVERYWHERE = 0  # not a possible Discord server ID
DEFAULT_AVAILABLE = True

OAUTH_STATE_MAX_AGE = 15 * 60


@dataclass(frozen=True)
class Account:
    discord_id: int
    ogs_id: int
    ogs_username: str
    access_token: str
    refresh_token: str
    expires_at: float


@dataclass(frozen=True)
class Challenge:
    challenge_id: int
    game_id: Optional[int]
    challenger_id: int
    opponent_id: int
    channel_id: Optional[int]


class Database:
    def __init__(self, path: str, cipher: Optional[TokenCipher] = None) -> None:
        self.cipher = cipher or TokenCipher()
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        # Overwrite replaced and deleted rows, so old tokens don't linger in the file.
        self.conn.execute("PRAGMA secure_delete = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        try:
            self._prepare_tokens()
        except Exception:
            self.conn.close()
            raise

    def _prepare_tokens(self) -> None:
        """Check that stored tokens are readable, and encrypt plain ones if encryption is on."""
        rows = self.conn.execute(
            "SELECT discord_id, access_token, refresh_token, expires_at FROM accounts"
        ).fetchall()
        for row in rows:
            tokens = TokenSet(
                self.cipher.decrypt(row["access_token"]),
                self.cipher.decrypt(row["refresh_token"]),
                row["expires_at"],
            )
            if self.cipher.enabled:
                self.update_tokens(row["discord_id"], tokens)

    def close(self) -> None:
        self.conn.close()

    # Accounts

    def save_account(
        self, discord_id: int, ogs_id: int, ogs_username: str, tokens: TokenSet
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO accounts VALUES (?, ?, ?, ?, ?, ?)",
                (
                    discord_id,
                    ogs_id,
                    ogs_username,
                    self.cipher.encrypt(tokens.access_token),
                    self.cipher.encrypt(tokens.refresh_token),
                    tokens.expires_at,
                ),
            )

    def update_tokens(self, discord_id: int, tokens: TokenSet) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE accounts SET access_token = ?, refresh_token = ?, expires_at = ?"
                " WHERE discord_id = ?",
                (
                    self.cipher.encrypt(tokens.access_token),
                    self.cipher.encrypt(tokens.refresh_token),
                    tokens.expires_at,
                    discord_id,
                ),
            )

    def get_account(self, discord_id: int) -> Optional[Account]:
        row = self.conn.execute(
            "SELECT * FROM accounts WHERE discord_id = ?", (discord_id,)
        ).fetchone()
        if not row:
            return None
        fields = dict(row)
        for name in ("access_token", "refresh_token"):
            fields[name] = self.cipher.decrypt(fields[name])
        return Account(**fields)

    def delete_account(self, discord_id: int) -> bool:
        """Delete a linked account and the person's availability settings."""
        with self.conn:
            self.conn.execute("DELETE FROM availability WHERE discord_id = ?", (discord_id,))
            cur = self.conn.execute(
                "DELETE FROM accounts WHERE discord_id = ?", (discord_id,)
            )
        return cur.rowcount > 0

    # Availability for challenges

    def set_availability(self, discord_id: int, guild_id: int, available: bool) -> None:
        """Set availability on one server, or on all of them with EVERYWHERE.

        EVERYWHERE also clears the person's per-server settings, so the last command wins.
        """
        with self.conn:
            if guild_id == EVERYWHERE:
                self.conn.execute("DELETE FROM availability WHERE discord_id = ?", (discord_id,))
            self.conn.execute(
                "INSERT OR REPLACE INTO availability VALUES (?, ?, ?)",
                (discord_id, guild_id, available),
            )

    def is_available(self, discord_id: int, guild_id: int) -> bool:
        """Use the server's own setting, then the EVERYWHERE one, then the default."""
        row = self.conn.execute(
            "SELECT available FROM availability WHERE discord_id = ? AND guild_id IN (?, ?)"
            " ORDER BY guild_id = ? LIMIT 1",
            (discord_id, guild_id, EVERYWHERE, EVERYWHERE),
        ).fetchone()
        return bool(row["available"]) if row else DEFAULT_AVAILABLE

    # Preferences

    def get_prefs(self, discord_id: int) -> GamePrefs:
        row = self.conn.execute(
            "SELECT data FROM prefs WHERE discord_id = ?", (discord_id,)
        ).fetchone()
        return GamePrefs.from_dict(json.loads(row["data"]) if row else None)

    def save_prefs(self, discord_id: int, prefs: GamePrefs) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO prefs VALUES (?, ?)",
                (discord_id, json.dumps(prefs.to_dict())),
            )

    # OAuth state (ties a sign-in callback back to the Discord user)

    def create_oauth_state(self, discord_id: int) -> str:
        state = secrets.token_urlsafe(32)
        now = time.time()
        with self.conn:
            self.conn.execute(
                "DELETE FROM oauth_states WHERE created_at < ?",
                (now - OAUTH_STATE_MAX_AGE,),
            )
            self.conn.execute(
                "INSERT INTO oauth_states VALUES (?, ?, ?)", (state, discord_id, now)
            )
        return state

    def consume_oauth_state(self, state: str) -> Optional[int]:
        """Return the Discord user for a state and delete it, or None if unknown/expired."""
        with self.conn:
            row = self.conn.execute(
                "SELECT discord_id, created_at FROM oauth_states WHERE state = ?",
                (state,),
            ).fetchone()
            self.conn.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
        if not row or time.time() - row["created_at"] > OAUTH_STATE_MAX_AGE:
            return None
        return int(row["discord_id"])

    # Challenges

    def record_challenge(self, challenge: Challenge) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO challenges VALUES (?, ?, ?, ?, ?, ?)",
                (
                    challenge.challenge_id,
                    challenge.game_id,
                    challenge.challenger_id,
                    challenge.opponent_id,
                    challenge.channel_id,
                    time.time(),
                ),
            )

    def get_challenge(self, challenge_id: int) -> Optional[Challenge]:
        row = self.conn.execute(
            "SELECT challenge_id, game_id, challenger_id, opponent_id, channel_id"
            " FROM challenges WHERE challenge_id = ?",
            (challenge_id,),
        ).fetchone()
        return Challenge(**dict(row)) if row else None

    def delete_challenge(self, challenge_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "DELETE FROM challenges WHERE challenge_id = ?", (challenge_id,)
            )
