"""Turn records into the answer. Nothing here decides what is current, matched or in time.

An item is one order or one administration. It has one or more reports. A report is one
version of the content together with the messages that said it. If reports differ, all are
returned with a conflict. The service never chooses between them.
"""

import sqlite3
from dataclasses import dataclass
from decimal import Decimal

MILLIGRAMS = {
    "g": Decimal(1000),
    "mg": Decimal(1),
    "ug": Decimal("0.001"),
    "mcg": Decimal("0.001"),
}

# Fields that must agree between two copies of one version.
ADMINISTRATION_FIELDS = [
    "patient",
    "status",
    "sukl_code",
    "drug_name",
    "dose",
    "administered_at",
    "order_id",
    "note",
]
# Without the status: it describes the moment of export and changes without a new version
# when an order reaches its planned end.
ORDER_FIELDS = [
    "patient",
    "hospital_patient_id",
    "sukl_code",
    "drug_name",
    "dosing",
    "route",
    "valid_from",
    "valid_to",
    "valid_to_unknown",
    "recorded_at",
]


@dataclass(eq=False)  # compared by identity, so a record can be a dictionary key
class Record:
    """One order or administration in one source, with its versions known at known_at."""

    source: str
    record_id: str
    current: list[sqlite3.Row]  # newest last; more than one if copies or undecidable
    earlier: list[sqlite3.Row]  # newest last


def administration_item(
    group: list[Record], possible: list[Record], patient_id: str, known_orders: set[str]
) -> dict:
    """Build one item from one record, or from two matched ones."""
    reports, conflicts, earlier = [], [], []
    for record in group:
        versions = [_administration(row, patient_id, known_orders) for row in record.current]
        reports += _merge_copies(versions, ADMINISTRATION_FIELDS)
        conflicts += _conflicts(versions, ADMINISTRATION_FIELDS, "versions")
        earlier += [source(row, "administration") for row in record.earlier]
    if len(group) > 1:
        # Times may differ within the match limit. Both are shown and it is not a conflict.
        # A missing dose is marked as missing. It does not contradict the other source.
        with_dose = [report for report in reports if "dose" not in report["missing"]]
        conflicts += _conflicts(reports, ["status"], "sources")
        conflicts += _conflicts(with_dose, ["dose"], "sources")
    return {
        "match": "matched" if len(group) > 1 else "ambiguous" if possible else "single_source",
        "possible_matches": [
            {
                "source": record.source,
                "record_id": record.record_id,
                "message_ids": sorted({row["message_id"] for row in record.current}),
            }
            for record in possible
        ],
        "reports": reports,
        "conflicts": conflicts,
        "earlier_versions": earlier,
    }


def order_item(record: Record, newer: list[sqlite3.Row], patient_id: str) -> dict:
    """Build one order. `newer` are its known versions that start only after the asked time."""
    versions = [_order(row, patient_id) for row in record.current]
    return {
        "order_id": record.record_id,
        "source": record.source,
        "reports": _merge_copies(versions, ORDER_FIELDS),
        "conflicts": _conflicts(versions, ORDER_FIELDS, "versions"),
        "earlier_versions": [source(row, "order") for row in record.earlier],
        "newer_versions": [
            source(row, "order") | {"version": row["version_no"], "valid_from": row["valid_from"]}
            for row in newer
        ],
    }


def source(row: sqlite3.Row, kind: str | None = None) -> dict:
    """Describe the message. With a kind, keep only the problems of this one item."""
    problems = row["error"].split("; ") if row["error"] else []
    if kind:
        own = ("message:", f"{kind} {row['item_no']}:")
        problems = [problem for problem in problems if problem.startswith(own)]
    return {
        "message_id": row["message_id"],
        "received_at": row["received_at"],
        "created_at": row["created_at"],
        "problems": problems,
    }


def time_order(item: dict) -> tuple:
    times = [report["administered_at"] or "" for report in item["reports"]]
    return min(times), [report["record_id"] for report in item["reports"]]


def _administration(row: sqlite3.Row, patient_id: str, known_orders: set[str]) -> dict:
    report = {
        "source": row["source"],
        "record_id": row["record_id"],
        "patient": _whose(row, patient_id),
        "status": row["state"],
        "sukl_code": row["sukl_code"],
        "sukl_code_raw": row["sukl_code_raw"],  # as it arrived
        "drug_name": row["drug_name"],
        "dose": {"value": row["dose_value"], "unit": row["dose_unit"]},  # as it arrived
        "administered_at": row["administered_at"],
        "time_ambiguous": bool(row["time_ambiguous"]),
        "order_id": row["order_id"],
        "order_known": row["order_id"] in known_orders if row["order_id"] else None,
        "note": row["note"],
        "sources": [source(row, "administration")],
    }
    missing = [name for name in ("patient", "sukl_code", "administered_at") if not report[name]]
    if None in report["dose"].values():
        missing.append("dose")
    return report | {"missing": missing}


def _order(row: sqlite3.Row, patient_id: str) -> dict:
    whose = _whose(row, patient_id)
    ended_without_end = row["state"] == "ended" and row["valid_to"] is None
    report = {
        "patient": whose,
        "hospital_patient_id": None if whose == "another" else row["hospital_patient_id"],
        "version": row["version_no"],
        "status_at_export": row["state"],
        "sukl_code": row["sukl_code"],
        "sukl_code_raw": row["sukl_code_raw"],  # as it arrived
        "drug_name": row["drug_name"],
        "dosing": row["dosing"],
        "route": row["route"],
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "valid_to_unknown": bool(row["valid_to_unknown"]),
        "validity_uncertain": bool(
            row["valid_from"] is None or row["valid_to_unknown"] or ended_without_end
        ),
        "recorded_at": row["recorded_at"],
        "sources": [source(row, "order")],
    }
    missing = [
        name for name in ("patient", "sukl_code", "dosing", "valid_from") if not report[name]
    ]
    if report["valid_to_unknown"]:
        missing.append("valid_to")
    return report | {"missing": missing}


def _merge_copies(reports: list[dict], fields: list[str]) -> list[dict]:
    """Join reports with the same content into one that lists all their messages."""
    merged: dict[tuple, dict] = {}
    for report in reports:
        content = tuple(_comparable(report, name) for name in fields)
        before = merged[content]["sources"] if content in merged else []
        merged[content] = report | {"sources": before + report["sources"]}
    return list(merged.values())


def _conflicts(reports: list[dict], fields: list[str], between: str) -> list[dict]:
    """Return every field with more than one value, each value with its messages."""
    conflicts = []
    for name in fields:
        values: dict = {}
        for report in reports:
            values.setdefault(_comparable(report, name), []).append(report)
        if len(values) > 1:
            found = [
                {
                    "value": same[-1][name],
                    "message_ids": sorted({s["message_id"] for r in same for s in r["sources"]}),
                }
                for same in values.values()
            ]
            conflicts.append({"field": name, "between": between, "values": found})
    return conflicts


def _comparable(report: dict, name: str) -> object:
    """Return a value that is equal for equal content: 0.005 g equals 5 mg."""
    if name != "dose":
        return report[name]
    value, unit = report["dose"]["value"], report["dose"]["unit"]
    if value is None or unit is None:
        return value, unit
    try:
        if unit in MILLIGRAMS:
            return Decimal(value) * MILLIGRAMS[unit], "mg"
        return Decimal(value), unit
    except ArithmeticError:  # an absurd exponent: compare the text
        return value, unit


def _whose(row: sqlite3.Row, patient_id: str) -> str | None:
    """Never reveal the ID of another patient."""
    if row["patient_id"] is None:
        return None
    return "this" if row["patient_id"] == patient_id else "another"
