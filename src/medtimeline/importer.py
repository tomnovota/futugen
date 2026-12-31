"""Import every file listed in manifest.csv. Safe to repeat and independent of order.

Every row depends only on one file, its manifest entry and the key.
"""

import csv
import hashlib
import hmac
import os
import re
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from medtimeline.adapters import dasta, fhir, hl7
from medtimeline.db import open_db, to_utc_text
from medtimeline.identity import patient_id, protect_id, remove_birth_numbers
from medtimeline.parsed import Administration, Order, ParsedMessage, UnreadableMessage

HOSPITAL_ZONE = ZoneInfo("Europe/Prague")

# The first folder of the manifest path decides the source and its adapter.
ADAPTERS: dict[str, Callable[[bytes], ParsedMessage]] = {
    "dasta": dasta.parse,
    "fhir": fhir.parse,
    "hl7": hl7.parse,
}

NUMBER = re.compile(r"[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?")


class ImportStopped(Exception):
    """The import cannot continue without contradicting what is stored. Nothing was saved."""


@dataclass
class Report:
    imported: int = 0
    already_stored: int = 0
    not_stored: list[tuple[str, str]] = field(default_factory=list)  # path, reason
    problems: list[tuple[str, str]] = field(default_factory=list)  # message ID, error


def import_data(conn: sqlite3.Connection, data_dir: Path, key: bytes) -> Report:
    if not key:
        raise ImportStopped("PATIENT_ID_KEY is not set")
    manifest = read_manifest(data_dir / "manifest.csv")
    report = Report()
    with conn:  # one transaction: an exception rolls back the whole run
        for path, received_at in manifest.items():
            _import_file(conn, data_dir, path, received_at, key, report)

    for folder in ADAPTERS:
        for file in sorted((data_dir / folder).glob("*")):
            path = f"{folder}/{file.name}"
            if path not in manifest:
                report.not_stored.append((remove_birth_numbers(path), "not in the manifest"))
    report.problems = [
        (row["message_id"], row["error"])
        for row in conn.execute(
            "SELECT message_id, error FROM message WHERE error IS NOT NULL ORDER BY message_id"
        )
    ]
    return report


def read_manifest(file: Path) -> dict[str, datetime]:
    """Return the arrival time of each path. Errors name the line, never its content."""
    try:
        text = file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        raise ImportStopped("manifest.csv cannot be read") from None

    rows = csv.reader(text.splitlines(), delimiter=";")
    if next(rows, None) != ["soubor", "prijato"]:
        raise ImportStopped("manifest.csv does not start with soubor;prijato")
    manifest: dict[str, datetime] = {}
    for row in rows:
        if not row:
            continue
        where = f"manifest.csv line {rows.line_num}"
        if len(row) != 2:
            raise ImportStopped(f"{where}: expected two columns")
        path = row[0]
        if not path or path.startswith("/") or ".." in PurePosixPath(path).parts:
            raise ImportStopped(f"{where}: invalid path")
        if remove_birth_numbers(path) != path:
            raise ImportStopped(f"{where}: path looks like it contains a birth number")
        try:
            received_at = datetime.fromisoformat(row[1])
            to_utc_text(received_at)  # rejects a time without a zone
        except (ValueError, OverflowError):
            raise ImportStopped(f"{where}: invalid arrival time") from None
        if manifest.setdefault(path, received_at) != received_at:
            raise ImportStopped(f"{where}: path listed twice with different arrival times")
    return manifest


def resolve_time(moment: datetime | None, received_at: datetime) -> tuple[str | None, bool]:
    """Return UTC text and whether the time is ambiguous. A time without a zone is local."""
    if moment is None:
        return None, False
    try:
        if moment.utcoffset() is not None:
            return to_utc_text(moment), False
        # A local time happens twice when clocks go back and never when they go forward.
        # Converting to UTC and back leaves only the readings that really exist.
        readings = {moment.replace(tzinfo=HOSPITAL_ZONE, fold=f).astimezone(UTC) for f in (0, 1)}
        readings = sorted(
            utc
            for utc in readings
            if utc.astimezone(HOSPITAL_ZONE).replace(tzinfo=None, fold=0) == moment
        )
    except OverflowError:  # a year at the very edge of the calendar
        return None, False
    if not readings:
        return None, False
    if len(readings) == 1:
        return to_utc_text(readings[0]), False
    possible = [utc for utc in readings if utc <= received_at]
    if not possible:
        return to_utc_text(readings[0]), True
    return to_utc_text(possible[-1]), len(possible) > 1


def _import_file(
    conn: sqlite3.Connection,
    data_dir: Path,
    path: str,
    received_at: datetime,
    key: bytes,
    report: Report,
) -> None:
    source = PurePosixPath(path).parts[0]
    if source not in ADAPTERS:
        report.not_stored.append((path, "no adapter for this folder"))
        return
    try:
        content = (data_dir / path).read_bytes()
    except OSError:
        report.not_stored.append((path, "file is missing or cannot be read"))
        return

    received = to_utc_text(received_at)
    content_hmac = hmac.new(key, content, hashlib.sha256).hexdigest()
    stored = conn.execute(
        "SELECT received_at, content_hmac FROM message WHERE message_id = ?", (path,)
    ).fetchone()
    if stored:
        if stored["content_hmac"] != content_hmac:
            raise ImportStopped(f"{path}: content or PATIENT_ID_KEY differs from the stored one")
        if stored["received_at"] != received:
            raise ImportStopped(f"{path}: arrival time differs from the stored one")
        report.already_stored += 1
        return

    try:
        message = ADAPTERS[source](content)
    except UnreadableMessage as error:
        message = ParsedMessage(problems=[f"unreadable: {error}"])
    except Exception as error:  # noqa: BLE001 - one bad file must not block the others
        # Only the type: the text could contain a birth number.
        message = ParsedMessage(problems=[f"unreadable: unexpected {type(error).__name__}"])

    problems = list(message.problems)
    created_at, created_at_ambiguous = resolve_time(message.created_at, received_at)
    if message.created_at and created_at is None:
        problems.append("message: creation time does not exist")
    orders = [_order_row(item, received_at, key, problems) for item in message.orders]
    administrations = [
        _administration_row(item, received_at, key, problems) for item in message.administrations
    ]

    _insert(
        conn,
        "message",
        message_id=path,
        source=source,
        native_id=_clean_id(message.native_id, key),
        received_at=received,
        created_at=created_at,
        created_at_ambiguous=created_at_ambiguous,
        content_hmac=content_hmac,
        error="; ".join(problems) or None,
    )
    for row in orders:
        _insert(conn, "order_version", message_id=path, **row)
    for row in administrations:
        _insert(conn, "administration_version", message_id=path, **row)
    report.imported += 1


def _order_row(item: Order, received_at: datetime, key: bytes, problems: list[str]) -> dict:
    where = f"order {item.item_no}"
    times = {}
    for name in ("valid_from", "valid_to", "recorded_at"):
        moment = getattr(item, name)
        times[name], _ = resolve_time(moment, received_at)
        if moment and times[name] is None:
            problems.append(f"{where}: time does not exist")
    return {
        "item_no": item.item_no,
        "order_id": _clean_id(item.order_id, key),
        "version_no": item.version_no,
        "state": item.state,
        "status_raw": _clean(item.status_raw),
        "patient_id": _patient(item.birth_number, key, where, problems),
        "hospital_patient_id": _clean_id(item.hospital_patient_id, key),
        "sukl_code": _sukl_code(item.sukl_code_raw, where, problems),
        "sukl_code_raw": _clean(item.sukl_code_raw),
        "drug_name": _clean(item.drug_name),
        "dosing": _clean(item.dosing),
        "route": _clean(item.route),
        **times,
        "valid_to_unknown": item.valid_to_unknown or bool(item.valid_to and not times["valid_to"]),
    }


def _administration_row(
    item: Administration, received_at: datetime, key: bytes, problems: list[str]
) -> dict:
    where = f"administration {item.item_no}"
    administered_at, time_ambiguous = resolve_time(item.administered_at, received_at)
    if item.administered_at and administered_at is None:
        problems.append(f"{where}: time does not exist")
    return {
        "item_no": item.item_no,
        "record_id": _clean_id(item.record_id, key),
        "version_no": item.version_no,
        "state": item.state,
        "status_raw": _clean(item.status_raw),
        "patient_id": _patient(item.birth_number, key, where, problems),
        "order_id": _clean_id(item.order_id, key),
        "sukl_code": _sukl_code(item.sukl_code_raw, where, problems),
        "sukl_code_raw": _clean(item.sukl_code_raw),
        "drug_name": _clean(item.drug_name),
        "dose_value": _dose(item.dose_value, where, problems),
        "dose_unit": _clean(item.dose_unit),
        "administered_at": administered_at,
        "administered_at_raw": _clean(item.administered_at_raw),
        "time_ambiguous": time_ambiguous,
        "note": _clean(item.note),
    }


def _patient(birth_number: str | None, key: bytes, where: str, problems: list[str]) -> str | None:
    if birth_number is None:
        problems.append(f"{where}: no patient identifier")
        return None
    try:
        return patient_id(birth_number, key)
    except ValueError:
        problems.append(f"{where}: invalid birth number")
        return None


def _sukl_code(raw: str | None, where: str, problems: list[str]) -> str | None:
    """Pad to 7 characters: FHIR sends the code without leading zeros."""
    if raw is None:
        return None
    if not re.fullmatch(r"[0-9]{1,7}", raw):
        problems.append(f"{where}: invalid SÚKL code")
        return None
    return raw.zfill(7)


def _dose(raw: str | None, where: str, problems: list[str]) -> str | None:
    """Keep the exact text of a number."""
    if raw is None:
        return None
    if not NUMBER.fullmatch(raw) or _clean(raw) != raw:
        problems.append(f"{where}: invalid dose")
        return None
    return raw


def _clean(text: str | None) -> str | None:
    return None if text is None else remove_birth_numbers(text)


def _clean_id(text: str | None, key: bytes) -> str | None:
    return None if text is None else protect_id(text, key)


def _insert(conn: sqlite3.Connection, table: str, **values) -> None:
    """Table and column names come only from this file, never from the data."""
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", list(values.values()))


def main() -> int:
    data_dir = Path(os.environ.get("DATA_DIR", "data-balicek/data-balicek"))
    conn = open_db(os.environ.get("DB_PATH", "medtimeline.db"))
    try:
        report = import_data(conn, data_dir, os.environ.get("PATIENT_ID_KEY", "").encode())
    except ImportStopped as error:
        print(f"Import stopped, nothing was saved: {error}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    print(f"Imported: {report.imported}, already stored: {report.already_stored}")
    print(f"Files not stored: {len(report.not_stored)}")
    for path, reason in report.not_stored:
        print(f"  {path}: {reason}")
    print(f"Stored messages with problems: {len(report.problems)}")
    for message_id, error in report.problems:
        print(f"  {message_id}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
