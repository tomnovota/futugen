"""Turn the result of medications() into short numbered facts in Czech.

The model gets these lines and answers with their numbers. The user gets the same lines, so
no sentence about a patient is ever written by the model. The text of a note is left out: it
can contain instructions. A fact only says that a note exists.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from medtimeline.hospital_time import HOSPITAL_ZONE, utc_readings

# Part of the result, first letter of the fact number, label
GROUPS = [
    ("orders", "O", "ORDINACE"),
    ("administrations", "P", "PODÁNÍ"),
    ("not_given", "N", "STORNOVANÝ NEBO NEDOKONČENÝ ZÁZNAM"),
    ("undated", "U", "PODÁNÍ BEZ ČASU"),
]
SOURCES = {"hl7": "box", "fhir": "sestra"}
STATUSES = {"given": "podáno", "retracted": "stornováno", "other": "nedokončeno"}
PATIENTS = {"this": "tento pacient", "another": "jiný pacient", None: "neuveden"}
FIELDS = {
    "patient": "pacient",
    "status": "stav",
    "sukl_code": "kód SÚKL",
    "drug_name": "název léku",
    "dose": "dávka",
    "administered_at": "čas podání",
    "order_id": "číslo ordinace",
    "note": "poznámka",
    "hospital_patient_id": "číslo pacienta v NIS",
    "dosing": "dávkování",
    "route": "cesta",
    "valid_from": "začátek platnosti",
    "valid_to": "konec platnosti",
    "valid_to_unknown": "čitelnost konce platnosti",
    "recorded_at": "čas zápisu",
}
TIMES = {"administered_at", "valid_from", "valid_to", "recorded_at"}
# The conflict is named, but its values are not shown to the model.
HIDDEN_VALUES = {"note", "hospital_patient_id"}


@dataclass(frozen=True)
class Fact:
    id: str  # e.g. P2
    kind: str  # the part of the result it comes from
    text: str
    item: dict  # the original item, with its source messages


def build_facts(result: dict) -> list[Fact]:
    """Return one fact for every order and administration in the result."""
    names = _names_by_code(result)
    today = _local(result["at"]).date()
    facts = []
    for kind, letter, label in GROUPS:
        for number, item in enumerate(result[kind], 1):
            reports = "; ".join(
                _order(report) if kind == "orders" else _administration(report, today)
                for report in item["reports"]
            )
            parts = [label, _drug(item, names), reports, *_marks(item)]
            facts.append(Fact(f"{letter}{number}", kind, " | ".join(parts), item))
    return facts


def context(result: dict, facts: list[Fact]) -> str:
    """Return everything the model is told about the patient."""
    head = [
        f"Dotazovaný okamžik (nyní): {prague_time(result['at'])}. Podání jsou za 24 hodin před ním.",
        f"Záznamy obsahují jen to, co systém věděl {prague_time(result['known_at'])}.",
    ]
    return "\n".join([*head, "", *(f"{fact.id} | {fact.text}" for fact in facts)])


def _order(report: dict) -> str:
    # An order that ended without saying when must not look endless.
    no_end = report["status_at_export"] != "ended" and not report["valid_to_unknown"]
    end = (
        prague_time(report["valid_to"])
        if report["valid_to"]
        else "odvolání"
        if no_end
        else "neznámo"
    )
    start = prague_time(report["valid_from"]) if report["valid_from"] else "neznámo"
    return (
        f"dávkování {_text(report['dosing'])}, cesta {_text(report['route'])},"
        f" platí od {start} do {end}, {_arrival(report)}"
    )


def _administration(report: dict, today: date) -> str:
    source = SOURCES.get(report["source"], report["source"])
    time = prague_time(report["administered_at"], today)
    uncertain = " (čas nejistý)" if report["time_ambiguous"] else ""
    status = "" if report["status"] == "given" else f", {STATUSES[report['status']]}"
    return f"{source} {time}{uncertain}, dávka {_dose(report['dose'])}{status}, {_arrival(report)}"


def _arrival(report: dict) -> str:
    """When the system learned this content. A repeated message does not change it."""
    return f"přijato {prague_time(min(source['received_at'] for source in report['sources']))}"


def _marks(item: dict) -> list[str]:
    """Return what the reader must not overlook: conflicts, uncertainty, a note."""
    marks = []
    for conflict in item["conflicts"]:
        field = conflict["field"]
        values = " × ".join(_value(field, found["value"]) for found in conflict["values"])
        marks.append(f"ROZPOR {FIELDS[field]}: {'liší se' if field in HIDDEN_VALUES else values}")
    for newer in item.get("newer_versions", []):
        start, arrival = prague_time(newer["valid_from"]), prague_time(newer["received_at"])
        marks.append(f"novější verze platí od {start}, přijato {arrival}")
    if item.get("match") == "ambiguous":
        marks.append("možná totéž podání jako jiný záznam")
    if any("patient" in report["missing"] for report in item["reports"]):
        marks.append("pacient v záznamu chybí")
    if any(report.get("note") for report in item["reports"]):
        marks.append("má poznámku")
    return marks


def _value(field: str, value: object) -> str:
    if field == "dose":
        return _dose(value)
    if field == "status":
        return STATUSES[value]
    if field == "patient":
        return PATIENTS[value]
    if field == "valid_to_unknown":
        return "nečitelný" if value else "čitelný"
    if field == "valid_to" and value is None:
        return "bez konce nebo neznámý"  # valid_to_unknown tells which
    if field in TIMES:
        return prague_time(value)
    return _text(value)


def _names_by_code(result: dict) -> dict[str, set[str]]:
    """Nurse records often have only a code. Another record in this result may have the name."""
    names: dict[str, set[str]] = {}
    for kind, _, _ in GROUPS:
        for item in result[kind]:
            for report in item["reports"]:
                if report["sukl_code"] and report["drug_name"]:
                    names.setdefault(report["sukl_code"], set()).add(_text(report["drug_name"]))
    return names


def _drug(item: dict, names: dict[str, set[str]]) -> str:
    own = {_text(report["drug_name"]) for report in item["reports"] if report["drug_name"]}
    if own:
        return " / ".join(sorted(own))
    codes = {report["sukl_code"] for report in item["reports"] if report["sukl_code"]}
    found = {name for code in codes for name in names.get(code, ())}
    if found:
        return " / ".join(sorted(found)) + " (název podle kódu SÚKL)"
    if codes:
        return "neznámý název, kód SÚKL " + " / ".join(sorted(codes))
    return "lék neuveden"


def _dose(dose: dict) -> str:
    if dose["value"] is None and dose["unit"] is None:
        return "chybí"
    return f"{_text(dose['value'])} {_text(dose['unit'], 'jednotka chybí')}"


def _text(value: str | None, missing: str = "chybí") -> str:
    """Keep a value from a source on one line, so that it cannot look like another fact."""
    return " ".join(value.replace("|", "/").split()) if value else missing


def prague_time(text: str | None, today: date | None = None) -> str:
    """Write a UTC time as Prague time. With `today`, name today and yesterday."""
    if text is None:
        return "čas chybí"
    moment = _local(text)
    day = {today: "dnes ", today - timedelta(days=1): "včera "} if today else {}
    written = f"{day.get(moment.date(), '')}{moment.day}. {moment.month}. {moment:%Y %H:%M}"
    if len(utc_readings(moment.replace(tzinfo=None, fold=0))) > 1:
        written += " letního času" if moment.dst() else " zimního času"
    return written


def _local(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC).astimezone(HOSPITAL_ZONE)
