"""Optional encryption for the OGS tokens stored in the database.

Off unless a key is given. Encrypted values carry a prefix, so a database can
hold plain tokens from before encryption was turned on.
"""

from __future__ import annotations

from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

PREFIX = "enc:v1:"


class TokenKeyError(Exception):
    """The encryption key is malformed, missing, or not the one the tokens were saved with."""


class TokenCipher:
    def __init__(self, key: Optional[str] = None) -> None:
        try:
            self._fernet = Fernet(key) if key else None
        except ValueError:
            # "from None" keeps the key itself out of any traceback.
            raise TokenKeyError("TOKEN_ENCRYPTION_KEY is not a valid key. See .env.example.") from None

    @property
    def enabled(self) -> bool:
        return self._fernet is not None

    def encrypt(self, token: str) -> str:
        if self._fernet is None:
            return token
        return PREFIX + self._fernet.encrypt(token.encode()).decode()

    def decrypt(self, stored: str) -> str:
        if not stored.startswith(PREFIX):
            return stored
        if self._fernet is None:
            raise TokenKeyError("The database has encrypted tokens but TOKEN_ENCRYPTION_KEY is not set.")
        try:
            return self._fernet.decrypt(stored[len(PREFIX):].encode()).decode()
        except InvalidToken:
            raise TokenKeyError(
                "TOKEN_ENCRYPTION_KEY can't decrypt the tokens in the database. Was the key changed?"
            ) from None
