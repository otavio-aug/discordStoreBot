"""Durable location of the Discord status card for each ticket.

Only Discord channel and message IDs live here. Ticket text, customer data,
payment status, and transcripts are not read or stored by this module.
"""
import os
import sqlite3
from contextlib import closing
from pathlib import Path


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CREATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS support_card_locations (
    channel_id TEXT PRIMARY KEY NOT NULL,
    message_id TEXT NOT NULL
) WITHOUT ROWID
"""


def _snowflake(value: int) -> str:
    # Snowflakes are unsigned 64-bit values. Store decimal text so SQLite's
    # signed INTEGER range cannot truncate a valid ID.
    if type(value) is not int or not 0 < value < 2**64:
        raise ValueError("expected a positive Discord snowflake")
    return str(value)


class SupportCardStore:
    """Thread-safe store; each operation opens and closes its own connection."""

    def __init__(self, path: Path | str | None = None):
        configured = path if path is not None else os.getenv("DISCORD_SUPPORT_DB_PATH")
        self.path = (
            Path(configured).expanduser()
            if configured
            else _PROJECT_ROOT / ".local" / "ticket-support.sqlite3"
        )

    def get(self, channel_id: int) -> int | None:
        key = _snowflake(channel_id)
        if not self.path.is_file():
            return None
        with closing(sqlite3.connect(self.path, timeout=2.0)) as db:
            db.execute(_CREATE_SCHEMA)
            row = db.execute(
                "SELECT message_id FROM support_card_locations WHERE channel_id = ?",
                (key,),
            ).fetchone()
        return None if row is None else int(row[0])

    def put(self, channel_id: int, message_id: int) -> None:
        channel_key, message_key = _snowflake(channel_id), _snowflake(message_id)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=2.0)) as db, db:
            db.execute(_CREATE_SCHEMA)
            db.execute(
                """
                INSERT INTO support_card_locations (channel_id, message_id)
                VALUES (?, ?)
                ON CONFLICT (channel_id) DO UPDATE
                SET message_id = excluded.message_id
                """,
                (channel_key, message_key),
            )

    def clear(self, channel_id: int) -> None:
        key = _snowflake(channel_id)
        if not self.path.is_file():
            return
        with closing(sqlite3.connect(self.path, timeout=2.0)) as db, db:
            db.execute(_CREATE_SCHEMA)
            db.execute("DELETE FROM support_card_locations WHERE channel_id = ?", (key,))
