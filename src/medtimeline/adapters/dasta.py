"""DASTA 4 daily exports of orders from the hospital information system."""

import re
import xml.etree.ElementTree as ET

from medtimeline.adapters.iso_time import parse_iso_time
from medtimeline.parsed import Order, ParsedMessage, UnreadableMessage

NAMESPACE = "{urn:cz-mzcr:ns:dasta:ds4:ds_dasta}"

STATES = {"platna": "active", "ukoncena": "ended"}  # anything else is "other"

ORDER_FIELDS = {
    "kod_sukl",
    "nazev",
    "davkovani",
    "cesta",
    "platnost_od",
    "platnost_do",
    "zapsano",
}
# Names are known but deliberately not stored.
KNOWN_ELEMENTS = {"dasta", "is", "ip", "jmeno", "prijmeni", "ordinace"} | ORDER_FIELDS


def parse(content: bytes) -> ParsedMessage:
    try:
        root = ET.fromstring(content)
    except (ET.ParseError, LookupError, ValueError):  # the last two: unknown encoding
        raise UnreadableMessage("not valid XML") from None
    if root.tag != NAMESPACE + "dasta":
        raise UnreadableMessage("not a DASTA 4 export")

    message = ParsedMessage(
        native_id=_text(root.get("id_soubor")),
        created_at=parse_iso_time(_text(root.get("dat_vb"))),
    )
    if message.created_at is None:
        message.problems.append("message: missing or invalid creation time")
    if {element.tag for element in root.iter()} - {NAMESPACE + name for name in KNOWN_ELEMENTS}:
        message.problems.append("message: contains elements that are not imported")

    item_no = 0
    for patient in root.iterfind(f"{NAMESPACE}is/{NAMESPACE}ip"):
        for element in patient.iterfind(NAMESPACE + "ordinace"):
            item_no += 1
            order = _order(element, item_no, patient, message.problems)
            if order:
                message.orders.append(order)
    if item_no != len(list(root.iter(NAMESPACE + "ordinace"))):
        message.problems.append("message: contains orders outside a patient, not imported")
    return message


def _order(
    element: ET.Element, item_no: int, patient: ET.Element, problems: list[str]
) -> Order | None:
    def problem(text: str) -> None:
        problems.append(f"order {item_no}: {text}")

    order_id = _text(element.get("id"))
    version = _text(element.get("verze"))
    status = _text(element.get("stav"))
    if order_id is None:
        problem("skipped, no order ID")
        return None
    if version is None or not re.fullmatch(r"[0-9]{1,18}", version):  # fits SQLite INTEGER
        problem("skipped, missing or invalid version")
        return None
    if status is None:
        problem("skipped, no status")
        return None

    fields: dict[str, str | None] = {}
    for name in ORDER_FIELDS:
        found = element.findall(NAMESPACE + name)
        fields[name] = _text(found[0].text) if len(found) == 1 else None
    if any(len(element.findall(NAMESPACE + name)) > 1 for name in ORDER_FIELDS):
        problem("repeated field left empty")

    if fields["kod_sukl"] is None:
        problem("no SÚKL code")
    valid_from = parse_iso_time(fields["platnost_od"])
    if valid_from is None:
        problem("missing or invalid start")
    recorded_at = parse_iso_time(fields["zapsano"])
    if recorded_at is None:
        problem("missing or invalid recording time")

    # Only a single empty element means "no end". Anything else unreadable is unknown.
    valid_to = parse_iso_time(fields["platnost_do"])
    ends = element.findall(NAMESPACE + "platnost_do")
    no_end = len(ends) == 1 and len(ends[0]) == 0 and fields["platnost_do"] is None
    if valid_to is None and not no_end:
        problem("missing or invalid end")
    if valid_from and valid_to and valid_to < valid_from:
        problem("ends before it starts")

    return Order(
        item_no=item_no,
        order_id=order_id,
        version_no=int(version),
        state=STATES.get(status, "other"),
        status_raw=status,
        birth_number=_text(patient.get("rodcis")),
        hospital_patient_id=_text(patient.get("id_pac")),
        sukl_code_raw=fields["kod_sukl"],
        drug_name=fields["nazev"],
        dosing=fields["davkovani"],
        route=fields["cesta"],
        valid_from=valid_from,
        valid_to=valid_to,
        valid_to_unknown=valid_to is None and not no_end,
        recorded_at=recorded_at,
    )


def _text(value: str | None) -> str | None:
    return (value or "").strip() or None
