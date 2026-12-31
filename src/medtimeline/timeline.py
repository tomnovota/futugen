"""What a patient was receiving at time `at`, as the system knew it at time `known_at`.

Four steps: read what was known, pick the current versions, match box and nurse records,
filter by time. Only messages with received_at <= known_at are ever read, so nothing that
arrived later can influence the result. response.py turns the records into the answer.
"""

import sqlite3
from datetime import UTC, datetime, timedelta

from medtimeline.db import to_utc_text
from medtimeline.response import Record, administration_item, order_item, source, time_order

WINDOW = timedelta(hours=24)
MATCH_LIMIT = timedelta(minutes=10)
REPEATED_HOUR = timedelta(hours=1)  # how wrong an ambiguous local time can be


def medications(
    conn: sqlite3.Connection, patient_id: str, at: datetime, known_at: datetime
) -> dict:
    # In UTC, so that 24 hours are elapsed hours even when the clocks change.
    at = at.astimezone(UTC)
    at_text, start, known = to_utc_text(at), to_utc_text(at - WINDOW), to_utc_text(known_at)

    orders = []
    for newest in _records(conn, "order_version", "order_id", patient_id, known):
        record, newer = _started(newest, at_text)
        # The older version can belong to another patient.
        if patient_id in _readable(record, "patient_id") and any(
            _may_be_valid(row, at_text) for row in record.current
        ):
            orders.append(order_item(record, newer, patient_id))

    known_orders = _known_order_ids(conn, known)
    administrations, not_given, undated = [], [], []
    records = _records(conn, "administration_version", "record_id", patient_id, known)
    for group, possible in _match(records):
        times = {time for record in group for time in _readable(record, "administered_at")}
        in_window = any(start < time <= at_text for time in times)
        if times and not in_window:
            continue
        item = administration_item(group, possible, patient_id, known_orders)
        if not any(_is_given(record) for record in group):
            not_given.append(item)
        elif times:
            administrations.append(item)
        else:
            undated.append(item)

    return {
        "patient_id": patient_id,
        "patient_known": _patient_known(conn, patient_id, known),
        "at": at_text,
        "known_at": known,
        "orders_as_of": _latest_export(conn, known),
        "orders": orders,
        "administrations": sorted(administrations, key=time_order),
        "not_given": sorted(not_given, key=time_order),
        "undated": sorted(undated, key=time_order),
        "warnings": _warnings(conn, known),
    }


# Steps 1 and 2: what was known, and which version is current


def _records(
    conn: sqlite3.Connection, table: str, id_column: str, patient_id: str, known: str
) -> list[Record]:
    """Return the patient's records. Table and column names come only from this file."""
    # All versions of each record are read, also those without this patient. Filtering them
    # out would bring back an old version after a correction changed the patient.
    rows = conn.execute(
        f"""WITH known AS (
                SELECT v.*, v.{id_column} AS own_id,
                       m.source, m.received_at, m.created_at, m.created_at_ambiguous, m.error
                FROM {table} v JOIN message m USING (message_id)
                WHERE m.received_at <= :known)
            SELECT * FROM known WHERE (source, own_id) IN
                (SELECT source, own_id FROM known WHERE patient_id = :patient)""",
        {"known": known, "patient": patient_id},
    )
    versions: dict[tuple[str, str], list[sqlite3.Row]] = {}
    for row in rows:
        versions.setdefault((row["source"], row["own_id"]), []).append(row)

    records = []
    for (source_name, record_id), group in sorted(versions.items()):
        group.sort(key=_version_order)
        current = _current(group)
        earlier = [row for row in group if row not in current]
        record = Record(source_name, record_id, current, earlier)
        if patient_id in _readable(record, "patient_id"):
            records.append(record)
    return records


def _version_order(row: sqlite3.Row) -> tuple:
    """The last three only make the order stable. They never decide which version is current."""
    version = -1 if row["version_no"] is None else row["version_no"]
    created = row["created_at"] or ""
    return version, created, row["received_at"], row["message_id"], row["item_no"]


def _current(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """Return every row that may be the current version. Rows are sorted, newest last."""
    newest = rows[-1]
    if newest["version_no"] is not None:
        return [row for row in rows if row["version_no"] == newest["version_no"]]
    # Without version numbers the creation time decides. A row without one may be the newest.
    limit = newest["created_at"]
    if any(row["created_at"] == limit and row["created_at_ambiguous"] for row in rows):
        # The newest may really be an hour older, so anything created within that hour may win.
        limit = to_utc_text(datetime.fromisoformat(limit) - REPEATED_HOUR)
    return [row for row in rows if row["created_at"] is None or row["created_at"] >= limit]


def _readable(record: Record, column: str) -> set[str]:
    """Return the current values, or the last readable one if a correction broke the field.

    Used only to find where a record belongs. The answer shows the broken field as missing.
    """
    values = {row[column] for row in record.current if row[column]}
    if values:
        return values
    return set([row[column] for row in record.earlier if row[column]][-1:])


# Step 3: administrations reported by both the box and a nurse


def _match(records: list[Record]) -> list[tuple[list[Record], list[Record]]]:
    """Return items as (records of one administration, possible partners if ambiguous)."""
    partners = _partners([record for record in records if _is_given(record)])
    # A retracted record must not compete with a valid one, so it only gets what is left.
    partners |= _partners([record for record in records if not partners.get(record)])

    items, done = [], set()
    for record in records:
        if record in done:
            continue
        others = partners[record]
        if len(others) == 1 and partners[others[0]] == [record]:
            done.add(others[0])
            items.append(([record, others[0]], []))
        else:
            items.append(([record], others))
    return items


def _partners(records: list[Record]) -> dict[Record, list[Record]]:
    return {a: [b for b in records if _could_be_same(a, b)] for a in records}


def _could_be_same(a: Record, b: Record) -> bool:
    """Different sources, same drug, close times. The patient is already the same."""
    return (
        a.source != b.source
        and bool(_readable(a, "sukl_code") & _readable(b, "sukl_code"))
        and any(
            abs(datetime.fromisoformat(x) - datetime.fromisoformat(y)) <= MATCH_LIMIT
            for x in _readable(a, "administered_at")
            for y in _readable(b, "administered_at")
        )
    )


def _is_given(record: Record) -> bool:
    return any(row["state"] == "given" for row in record.current)


# Step 4: time


def _started(record: Record, at: str) -> tuple[Record, list[sqlite3.Row]]:
    """Return the order as of its newest version that had started by `at`, and the newer ones.

    A new dosing from tomorrow must not hide what was valid today. Only the start matters: a
    version that has already ended still replaces the older ones.
    """
    rows = sorted(record.earlier + record.current, key=_version_order)
    current, newer = record.current, []
    while all(row["valid_from"] and row["valid_from"] > at for row in current):
        newer = current + newer
        rows = [row for row in rows if row not in current]
        if not rows:
            return record, []  # nothing had started yet
        current = _current(rows)
    earlier = [row for row in rows if row not in current]
    return Record(record.source, record.record_id, current, earlier), newer


def _may_be_valid(row: sqlite3.Row, at: str) -> bool:
    """An unreadable limit does not exclude an order. The other limit still can."""
    if row["valid_from"] and row["valid_from"] > at:
        return False
    return not (row["valid_to"] and row["valid_to"] <= at)


# Facts about the whole answer


def _patient_known(conn: sqlite3.Connection, patient_id: str, known: str) -> bool:
    """False both for a patient who never existed and for one who arrives later."""
    row = conn.execute(
        """SELECT EXISTS (
               SELECT 1 FROM message WHERE received_at <= :known AND message_id IN (
                   SELECT message_id FROM order_version WHERE patient_id = :patient
                   UNION ALL
                   SELECT message_id FROM administration_version WHERE patient_id = :patient))""",
        {"known": known, "patient": patient_id},
    ).fetchone()
    return bool(row[0])


def _known_order_ids(conn: sqlite3.Connection, known: str) -> set[str]:
    rows = conn.execute(
        """SELECT DISTINCT order_id FROM order_version JOIN message USING (message_id)
           WHERE received_at <= ?""",
        (known,),
    )
    return {row["order_id"] for row in rows}


def _latest_export(conn: sqlite3.Connection, known: str) -> dict | None:
    """Return the newest known message with orders. None means that no orders arrived yet."""
    row = conn.execute(
        """SELECT message_id, created_at, received_at FROM message
           WHERE received_at <= ? AND message_id IN (SELECT message_id FROM order_version)
           ORDER BY created_at DESC, message_id DESC LIMIT 1""",
        (known,),
    ).fetchone()
    return dict(row) if row else None


def _warnings(conn: sqlite3.Connection, known: str) -> list[dict]:
    """Return messages that may concern this patient, but we cannot tell.

    A part was skipped, there is no usable row, or no known version of a record has a patient.
    The adapters write the two texts below. An error never contains a value from the file.
    """
    rows = conn.execute(
        """WITH item AS (
               SELECT message_id, 'order' AS kind, order_id AS own_id, patient_id
               FROM order_version
               UNION ALL
               SELECT message_id, 'administration', record_id, patient_id
               FROM administration_version),
           nobody AS (
               SELECT source, kind, own_id FROM item JOIN message USING (message_id)
               WHERE received_at <= :known
               GROUP BY source, kind, own_id HAVING COUNT(patient_id) = 0)
           SELECT * FROM message m
           WHERE received_at <= :known AND error IS NOT NULL AND (
                 error LIKE '%skipped%'
                 OR error LIKE '%orders outside a patient%'
                 OR message_id NOT IN (SELECT message_id FROM item)
                 OR EXISTS (SELECT 1 FROM item JOIN nobody USING (kind, own_id)
                            WHERE item.message_id = m.message_id AND nobody.source = m.source))
           ORDER BY received_at, message_id""",
        {"known": known},
    )
    return [source(row) for row in rows]
