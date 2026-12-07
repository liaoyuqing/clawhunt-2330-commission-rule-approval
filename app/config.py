"""Runtime configuration. Values come from environment variables only."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_DATABASE_URL = "postgresql+psycopg://appuser:change-me@db.internal.example:5432/commission"


@dataclass(frozen=True)
class Settings:
    database_url: str
    sql_echo: bool

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
            sql_echo=os.environ.get("SQL_ECHO", "0") == "1",
        )


settings = Settings.from_env()
