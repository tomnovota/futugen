from datetime import datetime, timedelta, timezone

import pytest

from medtimeline.adapters.hl7 import parse, parse_time
from medtimeline.parsed import UnreadableMessage

MSH = "MSH|^~\\&|BOX|A|B|FN|20261024081200||RAS^O17^RAS_O17|MSG1|P|2.5"
PID = "PID|||000101/1234^^^RC||NOVAK^JAN"
ORC = "ORC|RE|ORD-1|BOX-1"


def rxa(completion="CP", action="A", drug="0094114^WARFARIN^SUKL"):
    return (
        f"RXA|0|1|20261024080500|20261024080500|{drug}|2.50|mg"
        + "|" * 13
        + (f"{completion}|{action}")
    )


def message(*segments):
    return parse("\r".join(segments).encode())


def test_fields_are_read_as_they_arrived():
    parsed = message(MSH, PID, ORC, rxa())
    [item] = parsed.administrations
    assert (parsed.native_id, parsed.created_at) == ("MSG1", datetime(2026, 10, 24, 8, 12))
    assert (item.record_id, item.order_id, item.version_no) == ("BOX-1", "ORD-1", None)
    assert (item.sukl_code_raw, item.drug_name) == ("0094114", "WARFARIN")
    assert (item.dose_value, item.dose_unit) == ("2.50", "mg")
    assert item.administered_at == datetime(2026, 10, 24, 8, 5)
    assert item.birth_number == "000101/1234"
    assert parsed.problems == []


def test_birth_number_is_not_in_the_printed_form():
    assert "1234" not in repr(message(MSH, PID, ORC, rxa()))


@pytest.mark.parametrize(
    ("completion", "action", "state"),
    [
        ("CP", "A", "given"),
        ("CP", "U", "given"),
        ("CP", "D", "retracted"),
        ("", "D", "retracted"),
        ("RE", "A", "other"),  # refused
        ("PA", "A", "other"),  # partially administered
        ("CP", "X", "other"),
        ("CP", "", "other"),
        ("", "A", "other"),
        ("new", "A", "other"),
    ],
)
def test_status(completion, action, state):
    [item] = message(MSH, PID, ORC, rxa(completion, action)).administrations
    assert (item.state, item.status_raw) == (state, f"{completion}/{action}")


def test_several_groups_keep_their_own_ids():
    parsed = message(MSH, PID, ORC, rxa(), "ORC|RE|ORD-2|BOX-2", rxa())
    assert [(i.item_no, i.order_id, i.record_id) for i in parsed.administrations] == [
        (1, "ORD-1", "BOX-1"),
        (2, "ORD-2", "BOX-2"),
    ]


def test_missing_administration_id_is_replaced_and_noted():
    parsed = message(MSH, PID, "ORC|RE|ORD-771", rxa())
    assert parsed.administrations[0].record_id == "MSG1#1"
    assert len(parsed.problems) == 1


def test_second_administration_under_one_order_does_not_share_its_id():
    parsed = message(MSH, PID, ORC, rxa(), rxa())
    assert [i.record_id for i in parsed.administrations] == ["BOX-1", "MSG1#2"]
    assert [i.order_id for i in parsed.administrations] == ["ORD-1", "ORD-1"]
    assert len(parsed.problems) == 1


def test_record_without_a_status_is_skipped_and_the_others_kept():
    parsed = message(MSH, PID, ORC, rxa("", ""), "ORC|RE|ORD-2|BOX-2", rxa())
    assert [(i.item_no, i.record_id) for i in parsed.administrations] == [(2, "BOX-2")]
    assert parsed.problems == ["administration 1: skipped, no status"]


@pytest.mark.parametrize("extra", ["NTE|1||text", "ORC|RE|ORD-2|BOX-2"])
def test_content_that_is_not_imported_is_noted(extra):
    assert len(message(MSH, PID, ORC, rxa(), extra).problems) == 1


@pytest.mark.parametrize(
    ("identifiers", "expected"),
    [
        ("77^^^PI~000101/1234^^^RC", "000101/1234"),
        ("000101/1234^^^^RC", "000101/1234"),  # position in the standard
        ("000101/1234^^^PI", None),
        ("0001011234^^^RC~0001011235^^^RC", None),
        ("", None),
    ],
)
def test_only_a_single_identifier_of_type_rc_is_the_birth_number(identifiers, expected):
    [item] = message(MSH, f"PID|||{identifiers}", ORC, rxa()).administrations
    assert item.birth_number == expected


def test_code_from_another_system_is_not_a_sukl_code():
    parsed = message(MSH, PID, ORC, rxa(drug="123^X\\T\\Y^ATC"))
    assert (parsed.administrations[0].sukl_code_raw, parsed.administrations[0].drug_name) == (
        None,
        "X&Y",
    )
    assert len(parsed.problems) == 1


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"\xff",
        b"rubbish",
        "\r".join([MSH.replace("RAS", "ADT"), PID, ORC, rxa()]).encode(),
        f"{MSH}\r{PID}\r{ORC}".encode(),
        f"{MSH}\r{PID}\r{PID}\r{ORC}\r{rxa()}".encode(),
    ],
)
def test_unreadable_message(content):
    with pytest.raises(UnreadableMessage):
        parse(content)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("202610240805", datetime(2026, 10, 24, 8, 5)),
        ("20261024080501.25", datetime(2026, 10, 24, 8, 5, 1, 250000)),
        (
            "20261024080500+0200",
            datetime(2026, 10, 24, 8, 5, tzinfo=timezone(timedelta(hours=2))),
        ),
        ("20261024", None),
        ("20261324080500", None),
        ("", None),
        (None, None),
    ],
)
def test_time(text, expected):
    assert parse_time(text) == expected
