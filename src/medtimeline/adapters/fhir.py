"""FHIR R4 MedicationAdministration resources from the nurses' app. One file is one version."""

import json
import re
from typing import Any

from medtimeline.adapters.iso_time import parse_iso_time
from medtimeline.parsed import Administration, ParsedMessage, UnreadableMessage

SUKL_SYSTEM = "https://example.cz/kod-sukl"
BIRTH_NUMBER_SYSTEM = "https://example.cz/rodne-cislo"

STATES = {"completed": "given", "entered-in-error": "retracted"}  # anything else is "other"

IMPORTED_FIELDS = {
    "resourceType",
    "id",
    "meta",
    "status",
    "contained",
    "medicationCodeableConcept",
    "medicationReference",
    "subject",
    "effectiveDateTime",
    "dosage",
    "note",
}


def parse(content: bytes) -> ParsedMessage:
    try:
        # Numbers stay text, so the dose keeps the exact decimal that arrived.
        resource = json.loads(content.decode("utf-8-sig"), parse_float=str, parse_int=str)
        json.dumps(resource, ensure_ascii=False).encode()  # half of a character cannot be stored
    except UnicodeError:
        raise UnreadableMessage("not valid UTF-8") from None
    except json.JSONDecodeError:
        raise UnreadableMessage("not valid JSON") from None
    if _get(resource, "resourceType") != "MedicationAdministration":
        raise UnreadableMessage("not a MedicationAdministration resource")

    record_id = _text(_get(resource, "id"))
    message = ParsedMessage(
        native_id=record_id,
        created_at=parse_iso_time(_text(_get(resource, "meta", "lastUpdated"))),
    )
    if message.created_at is None:
        message.problems.append("message: missing or invalid creation time")
    dosage = _get(resource, "dosage")
    other_dosage = isinstance(dosage, dict) and set(dosage) - {"dose"}
    if set(resource) - IMPORTED_FIELDS or other_dosage:
        message.problems.append("message: contains fields that are not imported")

    item = _administration(resource, record_id, message.problems)
    if item:
        message.administrations.append(item)
    return message


def _administration(
    resource: dict, record_id: str | None, problems: list[str]
) -> Administration | None:
    def problem(text: str) -> None:
        problems.append(f"administration 1: {text}")

    version = _text(_get(resource, "meta", "versionId"))
    status = _text(_get(resource, "status"))
    if record_id is None:
        problem("skipped, no resource ID")
        return None
    if version is None or not re.fullmatch(r"[0-9]{1,18}", version):  # fits SQLite INTEGER
        problem("skipped, missing or invalid version")
        return None
    if status is None:
        problem("skipped, no status")
        return None

    time_text = _text(_get(resource, "effectiveDateTime"))
    administered_at = parse_iso_time(time_text)
    if administered_at is None:
        problem("missing or invalid time")

    code, name = _drug(resource)
    if code is None:
        problem("no single SÚKL code")

    birth_number = None
    if _get(resource, "subject", "identifier", "system") == BIRTH_NUMBER_SYSTEM:
        birth_number = _text(_get(resource, "subject", "identifier", "value"))

    notes = [_text(_get(note, "text")) for note in _list(_get(resource, "note"))]
    if None in notes or (_get(resource, "note") and not notes):
        problem("unreadable note")

    dose = _get(resource, "dosage", "dose")
    return Administration(
        item_no=1,
        record_id=record_id,
        version_no=int(version),
        state=STATES.get(status, "other"),
        status_raw=status,
        birth_number=birth_number,
        order_id=None,  # the app does not send it
        sukl_code_raw=code,
        drug_name=name,
        dose_value=_text(_get(dose, "value")),
        dose_unit=_text(_get(dose, "code")) or _text(_get(dose, "unit")),
        administered_at=administered_at,
        administered_at_raw=time_text,
        note="\n".join(note for note in notes if note) or None,
    )


def _drug(resource: dict) -> tuple[str | None, str | None]:
    """Return the SÚKL code and name, given directly or through a contained Medication."""
    concept = _get(resource, "medicationCodeableConcept")
    reference = _text(_get(resource, "medicationReference", "reference"))
    if concept is None and reference:
        for contained in _list(_get(resource, "contained")):
            contained_id = _text(_get(contained, "id"))
            if contained_id and reference == f"#{contained_id}":
                concept = _get(contained, "code")

    codings = [
        coding
        for coding in _list(_get(concept, "coding"))
        if _get(coding, "system") == SUKL_SYSTEM and _text(_get(coding, "code"))
    ]
    name = _text(_get(concept, "text"))
    if len({_text(_get(coding, "code")) for coding in codings}) != 1:
        return None, name
    return _text(_get(codings[0], "code")), _text(_get(codings[0], "display")) or name


def _get(value: Any, *names: str) -> Any:
    """Follow names through nested objects. Anything missing or of another shape is None."""
    for name in names:
        if not isinstance(value, dict):
            return None
        value = value.get(name)
    return value


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None
