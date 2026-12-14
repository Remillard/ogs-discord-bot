"""Settings read from the environment (or a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from dotenv import load_dotenv


@dataclass(frozen=True)
class Config:
    discord_token: str
    ogs_client_id: str
    ogs_client_secret: str
    ogs_redirect_uri: str
    ogs_base_url: str
    web_host: str
    web_port: int
    database_path: str
    guild_id: Optional[int]
    token_encryption_key: Optional[str]


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Missing required setting {name}. See .env.example.")
    return value


def load_config() -> Config:
    load_dotenv()
    guild = os.environ.get("DISCORD_GUILD_ID", "").strip()
    return Config(
        discord_token=_required("DISCORD_TOKEN"),
        ogs_client_id=_required("OGS_CLIENT_ID"),
        ogs_client_secret=_required("OGS_CLIENT_SECRET"),
        ogs_redirect_uri=_required("OGS_REDIRECT_URI"),
        ogs_base_url=os.environ.get("OGS_BASE_URL", "https://online-go.com").rstrip("/"),
        web_host=os.environ.get("WEB_HOST", "127.0.0.1"),
        web_port=int(os.environ.get("WEB_PORT", "8080")),
        database_path=os.environ.get("DATABASE_PATH", "ogsbot.sqlite3"),
        guild_id=int(guild) if guild else None,
        token_encryption_key=os.environ.get("TOKEN_ENCRYPTION_KEY", "").strip() or None,
    )
