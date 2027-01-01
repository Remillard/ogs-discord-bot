"""SQLite storage for linked accounts, preferences, OAuth states and challenges."""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import time
from dataclasses import dataclass
from itertools import count
from typing import List, Optional, Set, Tuple

from .ogs import TokenSet
from .settings import GamePrefs
from .token_cipher import TokenCipher

log = logging.getLogger(__name__)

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
"""

# SCHEMA above is version 0 and never changes. Later changes go in _MIGRATIONS, so
# new and existing databases go through the same steps.
OAUTH_STATE_MAX_AGE = 15 * 60

# How long a closed open challenge keeps its number, in seconds, so that someone
# reading an old message or board can't accept a different game by mistake.
OPEN_NUMBER_HOLD = 3600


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
    guild_id: Optional[int]
    summary: Optional[str] = None  # short description of the game, for game lists
    state: str = "pending"  # pending or underway; see ogsbot/games.py
    checked_at: Optional[float] = None  # when its state was last fetched from OGS
    speed: Optional[str] = None  # blitz, rapid, live or correspondence; sets how often


@dataclass(frozen=True)
class GuildSettings:
    guild_id: int
    board_channel_id: Optional[int] = None
    board_message_id: Optional[int] = None
    results_channel_id: Optional[int] = None


@dataclass(frozen=True)
class OpenChallenge:
    """A game offered to anyone on a server, kept by the bot until someone accepts."""

    open_id: int  # never reused, and never shown to people
    number: int  # what people type in /ogs accept; per server, reused after a while
    guild_id: int
    challenger_id: int  # who offered it; the challenge is sent from their account
    channel_id: Optional[int]
    message_id: Optional[int]
    prefs: GamePrefs
    name: Optional[str]
    created_at: float


_CHALLENGE_COLUMNS = (
    "challenge_id, game_id, challenger_id, opponent_id, channel_id, guild_id,"
    " summary, state, checked_at, speed"
)


def _add_guilds(conn: sqlite3.Connection, home_guild_id: Optional[int]) -> None:
    """Version 1: record Discord servers, and opt players in to challenges on each one.

    Everything from before this belongs to home_guild_id, the only server there was.
    """
    # A row means the player opted in on that server; available is their current choice.
    conn.execute(
        """CREATE TABLE availability (
            discord_id INTEGER NOT NULL,
            guild_id   INTEGER NOT NULL,
            available  INTEGER NOT NULL,
            PRIMARY KEY (discord_id, guild_id)
        )"""
    )
    conn.execute("ALTER TABLE oauth_states ADD COLUMN guild_id INTEGER")
    conn.execute("ALTER TABLE challenges ADD COLUMN guild_id INTEGER")
    if home_guild_id is not None:
        conn.execute("UPDATE oauth_states SET guild_id = ?", (home_guild_id,))
        conn.execute("UPDATE challenges SET guild_id = ?", (home_guild_id,))
        conn.execute(
            "INSERT INTO availability SELECT discord_id, ?, 1 FROM accounts", (home_guild_id,)
        )
    elif conn.execute("SELECT 1 FROM accounts").fetchone():
        log.warning(
            "DISCORD_GUILD_ID isn't set, so linked players can't be challenged "
            "until they run /ogs available"
        )


def _track_games(conn: sqlite3.Connection, home_guild_id: Optional[int]) -> None:
    """Version 2: keep each challenge's state, speed and a short description."""
    conn.execute("ALTER TABLE challenges ADD COLUMN summary TEXT")
    conn.execute("ALTER TABLE challenges ADD COLUMN state TEXT NOT NULL DEFAULT 'pending'")
    conn.execute("ALTER TABLE challenges ADD COLUMN checked_at REAL")
    conn.execute("ALTER TABLE challenges ADD COLUMN speed TEXT")


def _add_guild_settings(conn: sqlite3.Connection, home_guild_id: Optional[int]) -> None:
    """Version 3: per-server channels for the game board and results."""
    conn.execute(
        """CREATE TABLE guild_settings (
            guild_id           INTEGER PRIMARY KEY,
            board_channel_id   INTEGER,
            board_message_id   INTEGER,
            results_channel_id INTEGER
        )"""
    )


def _add_open_challenges(conn: sqlite3.Connection, home_guild_id: Optional[int]) -> None:
    """Version 4: games offered to anyone on a server."""
    conn.execute(
        """CREATE TABLE open_challenges (
            open_id       INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id      INTEGER NOT NULL,
            challenger_id INTEGER NOT NULL,
            channel_id    INTEGER,
            message_id    INTEGER,
            prefs         TEXT NOT NULL,
            name          TEXT,
            created_at    REAL NOT NULL
        )"""
    )


def _number_open_challenges(conn: sqlite3.Connection, home_guild_id: Optional[int]) -> None:
    """Version 5: small, reusable numbers for open challenges, separate on each server.

    Offers already posted keep the number they were posted with.
    """
    conn.execute("ALTER TABLE open_challenges ADD COLUMN number INTEGER NOT NULL DEFAULT 0")
    # Set once taken, withdrawn or expired. The row then only holds its number.
    conn.execute("ALTER TABLE open_challenges ADD COLUMN closed_at REAL")
    conn.execute("UPDATE open_challenges SET number = open_id")
    conn.execute("CREATE UNIQUE INDEX open_numbers ON open_challenges (guild_id, number)")


# Each entry moves the database up one version (PRAGMA user_version). Only append.
_MIGRATIONS = [
    _add_guilds,
    _track_games,
    _add_guild_settings,
    _add_open_challenges,
    _number_open_challenges,
]


class Database:
    def __init__(
        self,
        path: str,
        cipher: Optional[TokenCipher] = None,
        home_guild_id: Optional[int] = None,
    ) -> None:
        self.cipher = cipher or TokenCipher()
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        # Overwrite replaced and deleted rows, so old tokens don't linger in the file.
        self.conn.execute("PRAGMA secure_delete = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        try:
            self._migrate(home_guild_id)
            self._prepare_tokens()
        except Exception:
            self.conn.close()
            raise

    def _migrate(self, home_guild_id: Optional[int]) -> None:
        """Bring the tables up to date. Each step is applied completely or not at all."""
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(_MIGRATIONS):
            raise RuntimeError("The database was written by a newer version of the bot.")
        for number, step in enumerate(_MIGRATIONS[version:], start=version + 1):
            with self.conn:
                # Python doesn't open a transaction for table changes by itself.
                self.conn.execute("BEGIN")
                step(self.conn, home_guild_id)
                self.conn.execute(f"PRAGMA user_version = {number}")
            log.info("Database updated to version %d", number)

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

    def delete_user(self, discord_id: int) -> None:
        """Delete everything stored about a person, including challenges they're part of."""
        with self.conn:
            for table in ("accounts", "availability", "prefs", "oauth_states"):
                self.conn.execute(f"DELETE FROM {table} WHERE discord_id = ?", (discord_id,))
            self.conn.execute(
                "DELETE FROM open_challenges WHERE challenger_id = ?", (discord_id,)
            )
            self.conn.execute(
                "DELETE FROM challenges WHERE challenger_id = ? OR opponent_id = ?",
                (discord_id, discord_id),
            )

    # Availability for challenges, per Discord server

    def opt_in(self, discord_id: int, guild_id: int) -> None:
        """Make a player available on a server, opting them in if they weren't yet."""
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO availability (discord_id, guild_id, available)"
                " VALUES (?, ?, 1)",
                (discord_id, guild_id),
            )

    def set_availability(
        self, discord_id: int, available: bool, guild_id: Optional[int] = None
    ) -> None:
        """Change one server, or all of them if guild_id is None.

        Only affects servers where the player has opted in.
        """
        with self.conn:
            self.conn.execute(
                "UPDATE availability SET available = ?"
                " WHERE discord_id = ? AND (? IS NULL OR guild_id = ?)",
                (available, discord_id, guild_id, guild_id),
            )

    def get_availability(self, discord_id: int, guild_id: Optional[int]) -> Optional[bool]:
        """Return whether a player is available on a server, or None if not opted in."""
        row = self.conn.execute(
            "SELECT available FROM availability WHERE discord_id = ? AND guild_id = ?",
            (discord_id, guild_id),
        ).fetchone()
        return bool(row["available"]) if row else None

    # Preferences

    def get_prefs(self, discord_id: int) -> GamePrefs:
        row = self.conn.execute(
            "SELECT data FROM prefs WHERE discord_id = ?", (discord_id,)
        ).fetchone()
        return GamePrefs.from_dict(json.loads(row["data"]) if row else None)

    def has_prefs(self, discord_id: int) -> bool:
        """Return whether a person has saved settings, rather than just the standard ones."""
        row = self.conn.execute("SELECT 1 FROM prefs WHERE discord_id = ?", (discord_id,)).fetchone()
        return row is not None

    def save_prefs(self, discord_id: int, prefs: GamePrefs) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO prefs VALUES (?, ?)",
                (discord_id, json.dumps(prefs.to_dict())),
            )

    # OAuth state (ties a sign-in callback back to the Discord user)

    def create_oauth_state(self, discord_id: int, guild_id: Optional[int]) -> str:
        state = secrets.token_urlsafe(32)
        now = time.time()
        with self.conn:
            self.conn.execute(
                "DELETE FROM oauth_states WHERE created_at < ?",
                (now - OAUTH_STATE_MAX_AGE,),
            )
            self.conn.execute(
                "INSERT INTO oauth_states (state, discord_id, created_at, guild_id)"
                " VALUES (?, ?, ?, ?)",
                (state, discord_id, now, guild_id),
            )
        return state

    def consume_oauth_state(self, state: str) -> Optional[Tuple[int, Optional[int]]]:
        """Return the Discord user for a state and delete it, or None if unknown/expired."""
        with self.conn:
            row = self.conn.execute(
                "SELECT discord_id, guild_id, created_at FROM oauth_states WHERE state = ?",
                (state,),
            ).fetchone()
            self.conn.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
        if not row or time.time() - row["created_at"] > OAUTH_STATE_MAX_AGE:
            return None
        return row["discord_id"], row["guild_id"]

    # Challenges

    def record_challenge(self, challenge: Challenge) -> None:
        with self.conn:
            self.conn.execute(
                f"INSERT OR REPLACE INTO challenges ({_CHALLENGE_COLUMNS}, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    challenge.challenge_id,
                    challenge.game_id,
                    challenge.challenger_id,
                    challenge.opponent_id,
                    challenge.channel_id,
                    challenge.guild_id,
                    challenge.summary,
                    challenge.state,
                    challenge.checked_at,
                    challenge.speed,
                    time.time(),
                ),
            )

    def get_challenge(self, challenge_id: int) -> Optional[Challenge]:
        row = self.conn.execute(
            f"SELECT {_CHALLENGE_COLUMNS} FROM challenges WHERE challenge_id = ?",
            (challenge_id,),
        ).fetchone()
        return Challenge(**dict(row)) if row else None

    def delete_challenge(self, challenge_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "DELETE FROM challenges WHERE challenge_id = ?", (challenge_id,)
            )

    def list_games(self, guild_id: int, states: Tuple[str, ...]) -> List[Challenge]:
        """Return a server's challenges in the given states, oldest first."""
        marks = ", ".join("?" * len(states))
        rows = self.conn.execute(
            f"SELECT {_CHALLENGE_COLUMNS} FROM challenges"
            f" WHERE guild_id = ? AND state IN ({marks}) ORDER BY created_at",
            (guild_id, *states),
        ).fetchall()
        return [Challenge(**dict(row)) for row in rows]

    def list_tracked(self, states: Tuple[str, ...]) -> List[Tuple[Challenge, float]]:
        """Return every server's challenges in the given states, with when each was sent."""
        marks = ", ".join("?" * len(states))
        rows = self.conn.execute(
            f"SELECT {_CHALLENGE_COLUMNS}, created_at FROM challenges WHERE state IN ({marks})",
            states,
        ).fetchall()
        result = []
        for row in rows:
            fields = dict(row)
            created_at = fields.pop("created_at")
            result.append((Challenge(**fields), created_at))
        return result

    def set_game_state(self, challenge_id: int, state: str, checked_at: float) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE challenges SET state = ?, checked_at = ? WHERE challenge_id = ?",
                (state, checked_at, challenge_id),
            )

    def guilds_with_challenges(self, discord_id: int) -> Set[int]:
        """Return the servers where a person sent or received a challenge still stored."""
        rows = self.conn.execute(
            "SELECT DISTINCT guild_id FROM challenges WHERE guild_id IS NOT NULL"
            " AND (challenger_id = ? OR opponent_id = ?)"
            " UNION SELECT guild_id FROM open_challenges"
            " WHERE challenger_id = ? AND closed_at IS NULL",
            (discord_id, discord_id, discord_id),
        ).fetchall()
        return {row["guild_id"] for row in rows}

    # Open challenges

    def create_open(
        self, guild_id: int, challenger_id: int, prefs: GamePrefs, name: Optional[str]
    ) -> int:
        """Store an offer under the server's smallest free number, and return its open_id."""
        with self.conn:
            # Closed offers count as used until purge_closed_open() deletes them.
            rows = self.conn.execute(
                "SELECT number FROM open_challenges WHERE guild_id = ?", (guild_id,)
            )
            used = {row["number"] for row in rows}
            number = next(n for n in count(1) if n not in used)
            cursor = self.conn.execute(
                "INSERT INTO open_challenges"
                " (guild_id, number, challenger_id, prefs, name, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, number, challenger_id, json.dumps(prefs.to_dict()), name, time.time()),
            )
        return cursor.lastrowid

    def set_open_message(self, open_id: int, channel_id: int, message_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE open_challenges SET channel_id = ?, message_id = ? WHERE open_id = ?",
                (channel_id, message_id, open_id),
            )

    @staticmethod
    def _open_from_row(row: sqlite3.Row) -> OpenChallenge:
        fields = dict(row)
        del fields["closed_at"]
        fields["prefs"] = GamePrefs.from_dict(json.loads(fields["prefs"]))
        return OpenChallenge(**fields)

    def get_open(self, open_id: int) -> Optional[OpenChallenge]:
        row = self.conn.execute(
            "SELECT * FROM open_challenges WHERE open_id = ? AND closed_at IS NULL", (open_id,)
        ).fetchone()
        return self._open_from_row(row) if row else None

    def get_open_by_number(self, guild_id: int, number: int) -> Optional[OpenChallenge]:
        row = self.conn.execute(
            "SELECT * FROM open_challenges"
            " WHERE guild_id = ? AND number = ? AND closed_at IS NULL",
            (guild_id, number),
        ).fetchone()
        return self._open_from_row(row) if row else None

    def list_open(self, guild_id: Optional[int] = None) -> List[OpenChallenge]:
        """Return one server's open challenges, or every server's, oldest first."""
        rows = self.conn.execute(
            "SELECT * FROM open_challenges"
            " WHERE closed_at IS NULL AND (? IS NULL OR guild_id = ?) ORDER BY open_id",
            (guild_id, guild_id),
        ).fetchall()
        return [self._open_from_row(row) for row in rows]

    def count_open(self, guild_id: int, challenger_id: int) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM open_challenges"
            " WHERE guild_id = ? AND challenger_id = ? AND closed_at IS NULL",
            (guild_id, challenger_id),
        ).fetchone()
        return row[0]

    def take_open(self, open_id: int) -> Optional[OpenChallenge]:
        """Close an open challenge and return it, or None if it's already gone.

        Whoever gets it back has it to themselves; put_back_open() undoes this.
        """
        with self.conn:
            found = self.get_open(open_id)
            self.conn.execute(
                "UPDATE open_challenges SET closed_at = ? WHERE open_id = ? AND closed_at IS NULL",
                (time.time(), open_id),
            )
        return found

    def put_back_open(self, item: OpenChallenge) -> None:
        """Reopen a taken offer. Does nothing if its owner unlinked in the meantime."""
        with self.conn:
            self.conn.execute(
                "UPDATE open_challenges SET closed_at = NULL WHERE open_id = ?", (item.open_id,)
            )

    def purge_closed_open(self, now: float) -> None:
        """Delete offers closed a while ago, which frees their numbers."""
        with self.conn:
            self.conn.execute(
                "DELETE FROM open_challenges WHERE closed_at < ?", (now - OPEN_NUMBER_HOLD,)
            )

    # Server settings

    def get_guild_settings(self, guild_id: int) -> GuildSettings:
        row = self.conn.execute(
            "SELECT * FROM guild_settings WHERE guild_id = ?", (guild_id,)
        ).fetchone()
        return GuildSettings(**dict(row)) if row else GuildSettings(guild_id)

    def set_board(
        self, guild_id: int, channel_id: Optional[int], message_id: Optional[int]
    ) -> None:
        self._update_guild(guild_id, board_channel_id=channel_id, board_message_id=message_id)

    def set_results_channel(self, guild_id: int, channel_id: Optional[int]) -> None:
        self._update_guild(guild_id, results_channel_id=channel_id)

    def _update_guild(self, guild_id: int, **columns: Optional[int]) -> None:
        assignments = ", ".join(f"{name} = ?" for name in columns)  # names are ours
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO guild_settings (guild_id) VALUES (?)", (guild_id,))
            self.conn.execute(
                f"UPDATE guild_settings SET {assignments} WHERE guild_id = ?",
                (*columns.values(), guild_id),
            )

    def forget_channel(self, channel_id: int) -> None:
        """Stop using a channel that was deleted."""
        with self.conn:
            self.conn.execute(
                "UPDATE guild_settings SET board_channel_id = NULL, board_message_id = NULL"
                " WHERE board_channel_id = ?",
                (channel_id,),
            )
            self.conn.execute(
                "UPDATE guild_settings SET results_channel_id = NULL WHERE results_channel_id = ?",
                (channel_id,),
            )

    def delete_guild(self, guild_id: int) -> None:
        """Forget a server's settings, once the bot has been removed from it."""
        with self.conn:
            self.conn.execute("DELETE FROM guild_settings WHERE guild_id = ?", (guild_id,))
