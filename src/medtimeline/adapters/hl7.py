"""HL7 v2.5 RAS^O17 messages from the dispensing box."""

import re
from datetime import datetime

from medtimeline.parsed import Administration, ParsedMessage, UnreadableMessage

ESCAPES = {"F": "|", "S": "^", "T": "&", "R": "~", "E": "\\"}
TIME = re.compile(
    r"[0-9]{12}(?P<seconds>[0-9]{2}(?P<fraction>\.[0-9]{1,4})?)?(?P<zone>[+-][0-9]{4})?"
)


def parse(content: bytes) -> ParsedMessage:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UnreadableMessage("not valid UTF-8") from None

    segments = [line.split("|") for line in re.split(r"[\r\n]+", text) if line]
    if not segments or segments[0][:2] != ["MSH", "^~\\&"]:
        raise UnreadableMessage("no MSH segment with the usual separators")
    # MSH-1 is the separator itself, so MSH-n is at position n - 1. Other segments match.
    header = segments[0]
    if _raw(header, 8).split("^")[:2] != ["RAS", "O17"]:
        raise UnreadableMessage("message type is not RAS^O17")
    names = [segment[0] for segment in segments]
    if names.count("PID") > 1:
        raise UnreadableMessage("more than one PID segment")
    if "RXA" not in names:
        raise UnreadableMessage("no RXA segment")

    message = ParsedMessage(native_id=_value(header, 9), created_at=parse_time(_value(header, 6)))
    if message.created_at is None:
        message.problems.append("message: missing or invalid creation time")
    if set(names) - {"MSH", "PID", "ORC", "RXA"}:
        message.problems.append("message: contains segments that are not imported")

    birth_number = None
    if "PID" in names:
        birth_number = _birth_number(segments[names.index("PID")], message.problems)

    order_id = box_id = None
    item_no = 0
    for position, segment in enumerate(segments):
        if segment[0] == "ORC":
            order_id, box_id = _value(segment, 2), _value(segment, 3)
            if names[position + 1 : position + 2] != ["RXA"]:
                message.problems.append("message: ORC segment not followed by RXA")
        elif segment[0] == "RXA":
            item_no += 1
            item = _administration(segment, item_no, box_id, order_id, birth_number, message)
            if item:
                message.administrations.append(item)
            box_id = None  # a second RXA under the same ORC is a different administration
    return message


def parse_time(text: str | None) -> datetime | None:
    """Read YYYYMMDDHHMM[SS[.S]][+ZZZZ]. A date without a time is not enough."""
    match = TIME.fullmatch(text or "")
    if not match:
        return None
    layout = "%Y%m%d%H%M"
    layout += "%S" if match["seconds"] else ""
    layout += ".%f" if match["fraction"] else ""
    layout += "%z" if match["zone"] else ""
    try:
        return datetime.strptime(text, layout)
    except ValueError:
        return None


def _administration(
    rxa: list[str],
    item_no: int,
    box_id: str | None,
    order_id: str | None,
    birth_number: str | None,
    message: ParsedMessage,
) -> Administration | None:
    def problem(text: str) -> None:
        message.problems.append(f"administration {item_no}: {text}")

    completion, action = _value(rxa, 20), _value(rxa, 21)
    if completion is None and action is None:
        problem("skipped, no status")
        return None

    if box_id is None:
        if message.native_id is None:
            problem("skipped, no administration ID or message ID")
            return None
        box_id = f"{message.native_id}#{item_no}"
        problem("no administration ID, a later correction cannot be linked")

    if action == "D":
        state = "retracted"
    elif action in ("A", "U") and completion == "CP":
        state = "given"
    else:
        state = "other"

    administered_at = parse_time(_value(rxa, 3))
    if administered_at is None:
        problem("missing or invalid time")

    drug = [_unescape(part) for part in _raw(rxa, 5).split("^")] + ["", "", ""]
    code, name, system = drug[:3]
    if system != "SUKL":
        code = ""
        problem("no SÚKL code")

    return Administration(
        item_no=item_no,
        record_id=box_id,
        version_no=None,  # HL7 has none, the message creation time decides
        state=state,
        status_raw=f"{completion or ''}/{action or ''}",
        birth_number=birth_number,
        order_id=order_id,
        sukl_code_raw=code or None,
        drug_name=name or None,
        dose_value=_value(rxa, 6),
        dose_unit=_value(rxa, 7),
        administered_at=administered_at,
        administered_at_raw=_value(rxa, 3),
    )


def _birth_number(pid: list[str], problems: list[str]) -> str | None:
    """PID-3 can repeat. Only an identifier of type RC is a birth number.

    The standard has the type in component 5, the dispensing box sends it in component 4.
    """
    identifiers = [(item.split("^") + [""] * 5) for item in _raw(pid, 3).split("~")]
    found = {_unescape(parts[0]) for parts in identifiers if "RC" in parts[3:5] and parts[0]}
    if len(found) > 1:
        problems.append("message: more than one birth number")
        return None
    return found.pop() if found else None


def _raw(segment: list[str], position: int) -> str:
    return segment[position] if position < len(segment) else ""


def _value(segment: list[str], position: int) -> str | None:
    """A whole field as text. Empty and the HL7 null ("") both mean no value."""
    text = _unescape(_raw(segment, position)).strip()
    return None if text in ("", '""') else text


def _unescape(text: str) -> str:
    return re.sub(r"\\([FSTRE])\\", lambda match: ESCAPES[match[1]], text)
