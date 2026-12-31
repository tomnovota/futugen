"""SQLite connection, schema and the one time format used in the database."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")


def open_db(path: str | Path) -> sqlite3.Connection:
    """Open the database and create the tables if they do not exist."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite has them off by default
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    return conn


def open_read_only(path: str | Path) -> sqlite3.Connection:
    """Open an existing database. A missing one is an error, never created empty."""
    conn = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def to_utc_text(moment: datetime) -> str:
    """Convert a time with a zone to fixed-width UTC text, so text order is time order."""
    if moment.utcoffset() is None:
        raise ValueError("time has no zone")
    utc = moment.astimezone(UTC).replace(tzinfo=None)
    return utc.isoformat(timespec="microseconds") + "Z"
