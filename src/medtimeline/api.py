"""HTTP layer over medications() and the questions about its result. It checks the parameters and decides nothing about the data.

Error messages name a parameter, never its value: someone may send a birth number by mistake.
"""

import logging
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Request

from medtimeline.ask import answer
from medtimeline.db import open_read_only
from medtimeline.hospital_time import utc_readings
from medtimeline.llm import LocalModel, ModelError, ModelTimeout, ModelUnavailable
from medtimeline.timeline import WINDOW, medications

log = logging.getLogger(__name__)

PATIENT_ID = re.compile(r"[0-9a-f]{64}")
DATE_AND_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}.*")
# An unencoded + in a URL arrives as a space. Before a final hh:mm it can mean nothing else.
LOST_PLUS = re.compile(r"([T ][0-9]{2}:[0-9]{2}\S*) ([0-9]{2}:[0-9]{2})")
# Half of a character pair. JSON allows it, but it cannot be sent on as UTF-8.
SURROGATE = re.compile("[\ud800-\udfff]")

MAX_QUESTION = 500
EXAMPLE = {
    "question": "Kdy dostal pacient warfarin?",
    "at": "2026-10-24T14:00:00",
    "known_at": "2026-10-24T14:00:00",
}


def create_app(db_path: str | Path, model: LocalModel | None = None) -> FastAPI:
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
        return read(patient_id, at, known_at)

    # The body is checked by hand: the automatic error would repeat what was sent.
    @app.post("/patients/{patient_id}/ask")
    def post_ask(
        request: Request, patient_id: str, body: Annotated[Any, Body(examples=[EXAMPLE])]
    ) -> dict:
        """Answer a question from what the medication endpoint returns for the same times."""
        # A known_at in the URL would be ignored and later messages shown.
        if request.query_params:
            raise HTTPException(422, "at and known_at belong to the body, not to the URL")
        if (
            not isinstance(body, dict)
            or not {"question", "at"} <= set(body) <= {"question", "at", "known_at"}
            or not all(isinstance(value, str) for value in body.values())
        ):
            raise HTTPException(
                422, "body: expected a JSON object with texts question, at and optionally known_at"
            )
        question = body["question"].strip()
        if not 1 <= len(question) <= MAX_QUESTION:
            raise HTTPException(422, f"question: expected 1 to {MAX_QUESTION} characters")
        if SURROGATE.search(question):
            raise HTTPException(422, "question: contains an invalid character")
        result = read(patient_id, body["at"], body.get("known_at"))
        try:
            if model is None:
                raise ModelUnavailable("no model is configured")
            return answer(result, question, model)
        except ModelError as error:
            log.warning("ask failed: %s", error)
            code = {ModelUnavailable: 503, ModelTimeout: 504}.get(type(error), 502)
            raise HTTPException(code, f"{error}. This does not mean there are no data.") from None

    def read(patient_id: str, at: str, known_at: str | None) -> dict:
        """The one way both endpoints read data, so they cannot follow different rules."""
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


def model_from_environment() -> LocalModel:
    think = os.environ.get("LLM_THINK", "false")
    if think not in ("true", "false"):
        raise ValueError("LLM_THINK must be true or false")
    return LocalModel(
        os.environ.get("LLM_BASE_URL", "http://localhost:11434"),
        os.environ.get("LLM_MODEL", ""),
        think == "true",
    )


def main() -> int:
    db_path = os.environ.get("DB_PATH", "medtimeline.db")
    try:
        # Without this check a missing database would only fail at the first request.
        with closing(open_read_only(db_path)) as conn:
            conn.execute("SELECT 1 FROM message LIMIT 1")
    except sqlite3.Error:
        print("The database is missing or not readable. Run the import first.", file=sys.stderr)
        return 1
    try:
        model = model_from_environment()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    logging.basicConfig()
    logging.getLogger("medtimeline").setLevel(logging.INFO)
    # The access log would write the URL, which may contain a birth number sent by mistake.
    uvicorn.run(create_app(db_path, model), host="127.0.0.1", port=8000, access_log=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
