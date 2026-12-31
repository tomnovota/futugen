from datetime import UTC, datetime

import pytest

from medtimeline.adapters.dasta import parse
from medtimeline.parsed import UnreadableMessage

FIELDS = {
    "kod_sukl": "0094114",
    "nazev": "WARFARIN",
    "davkovani": "1-0-0-0",
    "cesta": "p.o.",
    "platnost_od": "2026-10-20T08:00:00+02:00",
    "platnost_do": "",
    "zapsano": "2026-10-20T07:50:00+02:00",
}


def order(attributes='id="ORD-1" verze="2" stav="platna"', extra="", **changes):
    """One order. A change to None removes the element."""
    fields = FIELDS | changes
    body = "".join(f"<{n}>{v}</{n}>" for n, v in fields.items() if v is not None)
    return f"<ordinace {attributes}>{body}{extra}</ordinace>"


def patient(*orders, attributes='id_pac="FM-1" rodcis="0001011234"'):
    return f"<ip {attributes}><jmeno>Jan</jmeno>{''.join(orders)}</ip>"


def export(*patients, encoding="UTF-8"):
    return (
        f'<?xml version="1.0" encoding="{encoding}"?>'
        '<dasta xmlns="urn:cz-mzcr:ns:dasta:ds4:ds_dasta" id_soubor="E1"'
        f' dat_vb="2026-10-24T23:00:00+02:00"><is icz="1">{"".join(patients)}</is></dasta>'
    ).encode(encoding)


def test_fields_are_read_as_they_arrived():
    parsed = parse(export(patient(order(platnost_do="2026-10-25T10:00:00+01:00"))))
    [item] = parsed.orders
    assert (parsed.native_id, parsed.created_at) == ("E1", datetime(2026, 10, 24, 21, tzinfo=UTC))
    assert (item.order_id, item.version_no, item.status_raw) == ("ORD-1", 2, "platna")
    assert (item.birth_number, item.hospital_patient_id) == ("0001011234", "FM-1")
    assert (item.sukl_code_raw, item.drug_name) == ("0094114", "WARFARIN")
    assert (item.dosing, item.route) == ("1-0-0-0", "p.o.")
    assert item.valid_from == datetime(2026, 10, 20, 6, tzinfo=UTC)
    assert item.valid_to == datetime(2026, 10, 25, 9, tzinfo=UTC)
    assert item.recorded_at == datetime(2026, 10, 20, 5, 50, tzinfo=UTC)
    assert not item.valid_to_unknown
    assert parsed.problems == []


@pytest.mark.parametrize(
    ("status", "state"),
    [("platna", "active"), ("ukoncena", "ended"), ("zrusena", "other"), ("PLATNA", "other")],
)
def test_status(status, state):
    [item] = parse(export(patient(order(f'id="O" verze="1" stav="{status}"')))).orders
    assert (item.state, item.status_raw) == (state, status)


def test_orders_keep_their_own_patient_and_position():
    second = patient(order(), attributes='id_pac="FM-2" rodcis="0001011235"')
    parsed = parse(export(patient(order(), order()), second))
    assert [(o.item_no, o.hospital_patient_id) for o in parsed.orders] == [
        (1, "FM-1"),
        (2, "FM-1"),
        (3, "FM-2"),
    ]


def test_empty_end_means_no_end():
    parsed = parse(export(patient(order(platnost_do=""))))
    assert (parsed.orders[0].valid_to, parsed.orders[0].valid_to_unknown) == (None, False)
    assert parsed.problems == []


@pytest.mark.parametrize("end", [None, "zítra", "2026-10-25", "2026-10-25T10:00:00", "<x/>"])
def test_missing_or_unreadable_end_is_unknown(end):
    parsed = parse(export(patient(order(platnost_do=end))))
    assert (parsed.orders[0].valid_to, parsed.orders[0].valid_to_unknown) == (None, True)
    assert "order 1: missing or invalid end" in parsed.problems


@pytest.mark.parametrize("name", ["kod_sukl", "platnost_od", "zapsano"])
def test_missing_field_is_left_empty_and_noted(name):
    parsed = parse(export(patient(order(**{name: None}))))
    assert len(parsed.orders) == len(parsed.problems) == 1


def test_repeated_field_is_not_chosen_for_the_reader():
    parsed = parse(export(patient(order(extra="<davkovani>0-0-1-0</davkovani>"))))
    assert parsed.orders[0].dosing is None
    assert parsed.problems == ["order 1: repeated field left empty"]


def test_end_before_start_is_kept_and_noted():
    parsed = parse(export(patient(order(platnost_do="2026-10-19T08:00:00+02:00"))))
    assert parsed.orders[0].valid_to == datetime(2026, 10, 19, 6, tzinfo=UTC)
    assert parsed.problems == ["order 1: ends before it starts"]


@pytest.mark.parametrize(
    "attributes",
    [
        'verze="1" stav="platna"',
        'id="O" stav="platna"',
        'id="O" verze="1.5" stav="platna"',
        'id="O" verze="1"',
    ],
)
def test_unusable_order_is_skipped_and_the_others_kept(attributes):
    parsed = parse(export(patient(order(attributes), order())))
    assert [item.item_no for item in parsed.orders] == [2]
    [problem] = parsed.problems
    assert problem.startswith("order 1: skipped")


def test_content_that_is_not_imported_is_noted():
    assert len(parse(export(patient(order(extra="<poznamka/>")))).problems) == 1
    assert len(parse(export(patient(), order())).problems) == 1  # an order outside a patient


def test_declared_encoding_is_respected():
    content = export(patient(order(davkovani="dle potřeby")), encoding="windows-1250")
    assert parse(content).orders[0].dosing == "dle potřeby"


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"<dasta>",
        b"<dasta/>",
        b"\xff\xfe\x00",
        b'<?xml version="1.0" encoding="made-up"?><dasta/>',
    ],
)
def test_unreadable_message(content):
    with pytest.raises(UnreadableMessage):
        parse(content)
