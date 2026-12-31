"""HTTP layer over medications(). It checks the parameters and decides nothing about the data.

Error messages name a parameter, never its value: someone may send a birth number by mistake.
"""

import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request

from medtimeline.db import open_read_only
from medtimeline.hospital_time import utc_readings
from medtimeline.timeline import WINDOW, medications

PATIENT_ID = re.compile(r"[0-9a-f]{64}")
DATE_AND_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}.*")
# An unencoded + in a URL arrives as a space. Before a final hh:mm it can mean nothing else.
LOST_PLUS = re.compile(r"([T ][0-9]{2}:[0-9]{2}\S*) ([0-9]{2}:[0-9]{2})")


def create_app(db_path: str | Path) -> FastAPI:
    # The automatic redirect of a trailing slash would repeat the whole URL in a header.
    app = FastAPI(title="Medication timeline", redirect_slashes=False)

    @app.get("/patients/{patient_id}/medications")
    def get_medications(
        request: Request, patient_id: str, at: str, known_at: str | None = None
    ) -> dict:
        """Orders valid at `at` and administrations in the 24 hours before, as known at `known_at`.

        A time without an offset is Prague time. `known_at` is now if left out.
        """
        # A misspelled known_at must not silently mean "now" and show later messages.
        names = [name for name, _ in request.query_params.multi_items()]
        if not set(names) <= {"at", "known_at"} or len(names) != len(set(names)):
            raise HTTPException(422, "only the parameters at and known_at are allowed, each once")
        if not PATIENT_ID.fullmatch(patient_id):
            raise HTTPException(422, "patient_id: expected 64 characters 0-9 and a-f")
        now = current_time()
        at_time = parse_time("at", at)
        known_time = now if known_at is None else parse_time("known_at", known_at)
        if known_time > now:
            raise HTTPException(422, "known_at: must not be in the future")

        with closing(open_read_only(db_path)) as conn:
            conn.execute("BEGIN")  # all queries see one state, even during an import
            return medications(conn, patient_id, at_time, known_time)

    return app


def current_time() -> datetime:
    return datetime.now(UTC)


def parse_time(name: str, text: str) -> datetime:
    """Read an ISO 8601 date and time. Without an offset it is Prague time."""
    try:
        if not DATE_AND_TIME.fullmatch(text):
            raise ValueError
        moment = datetime.fromisoformat(LOST_PLUS.sub(r"\1+\2", text))
        readings = [moment.astimezone(UTC)] if moment.tzinfo else utc_readings(moment)
        for reading in readings:
            reading - WINDOW  # medications() needs it, and in the year 1 it does not exist
    except (ValueError, OverflowError):
        raise HTTPException(
            422,
            f"{name}: expected a date and time, e.g. 2026-10-24T14:00:00 (Prague time)"
            " or 2026-10-24T14:00:00+02:00",
        ) from None
    if not readings:
        raise HTTPException(422, f"{name}: this Prague time was skipped by the clock change")
    if len(readings) > 1:
        raise HTTPException(422, f"{name}: this Prague time happened twice, add an offset")
    return readings[0]


def main() -> int:
    db_path = os.environ.get("DB_PATH", "medtimeline.db")
    try:
        # Without this check a missing database would only fail at the first request.
        with closing(open_read_only(db_path)) as conn:
            conn.execute("SELECT 1 FROM message LIMIT 1")
    except sqlite3.Error:
        print("The database is missing or not readable. Run the import first.", file=sys.stderr)
        return 1
    # The access log would write the URL, which may contain a birth number sent by mistake.
    uvicorn.run(create_app(db_path), host="127.0.0.1", port=8000, access_log=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
