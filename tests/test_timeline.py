"""The timeline query, tested through the real importer on small synthetic files."""

import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_importer import BIRTH_NUMBER, KEY, dasta, fhir, hl7, write

from medtimeline.db import open_db
from medtimeline.identity import patient_id
from medtimeline.importer import import_data
from medtimeline.timeline import medications

PATIENT = patient_id(BIRTH_NUMBER, KEY)
OTHER_NUMBER = "0002021234"  # made up
OTHER = patient_id(OTHER_NUMBER, KEY)
NOON = "2026-10-24T12:00:00+02:00"
LATER = "2026-10-30T00:00:00+01:00"


@pytest.fixture
def ask(tmp_path):
    """Import files, given as path -> (content, arrival time), and query them."""
    conn = open_db(tmp_path / "test.db")

    def ask(files, at=NOON, known_at=LATER, patient=PATIENT):
        write(tmp_path / "data", files)
        import_data(conn, tmp_path / "data", KEY)
        return query(conn, at, known_at, patient)

    yield ask
    conn.close()


def query(conn, at, known_at, patient=PATIENT):
    at, known_at = (
        datetime.fromisoformat(moment) if isinstance(moment, str) else moment
        for moment in (at, known_at)
    )
    return medications(conn, patient, at, known_at)


def message_ids(item):
    return {source["message_id"] for report in item["reports"] for source in report["sources"]}


def groups(items):
    """Which messages form each item."""
    return sorted(sorted(message_ids(item)) for item in items)


def conflicts(item):
    return {(conflict["field"], conflict["between"]) for conflict in item["conflicts"]}


BOX = (hl7(), "2026-10-24T08:12:30+02:00")  # 08:05 local, 5 mg
NURSE = (fhir(dose="2.5"), "2026-10-24T09:40:02+02:00")  # 08:07 local


# Properties

# Overlapping records on purpose: a pair with a dose conflict, a third candidate, retractions
# before and after their originals, copies, ties, a changed patient, both 02:30, broken files.
FILES = {
    "hl7/1.hl7": BOX,
    "hl7/2.hl7": (hl7(), "2026-10-24T08:20:00+02:00"),
    "fhir/1.json": NURSE,
    "hl7/3.hl7": (
        hl7(record="BOX-2", time="20261024081400", created="20261024081500"),
        "2026-10-24T10:00:00+02:00",
    ),
    "hl7/4.hl7": (
        hl7(record="BOX-2", time="20261024081400", created="20261024083000", action="D"),
        "2026-10-24T09:50:00+02:00",
    ),
    "fhir/2.json": (
        fhir(record="ma-2", time="2026-10-24T16:00:00Z", version="2", status="entered-in-error"),
        "2026-10-24T18:30:00+02:00",
    ),
    "fhir/3.json": (
        fhir(record="ma-2", time="2026-10-24T16:00:00Z"),
        "2026-10-24T19:00:00+02:00",
    ),
    "hl7/5.hl7": (
        hl7(record="BOX-3", time="20261024180100", created="20261024180500"),
        "2026-10-24T18:10:00+02:00",
    ),
    "fhir/4.json": (
        fhir(record="ma-1", version="2", birth_number=OTHER_NUMBER),
        "2026-10-24T20:00:00+02:00",
    ),
    "fhir/5.json": (fhir(record="ma-3", birth_number=""), "2026-10-24T09:00:00+02:00"),
    "fhir/6.json": (fhir(record="ma-1", version="x"), "2026-10-24T09:55:00+02:00"),
    "hl7/6.hl7": (b"broken", "2026-10-24T09:10:00+02:00"),
    "hl7/7.hl7": (
        hl7(record="BOX-4", time="20261025023000", created="20261025023700"),
        "2026-10-25T02:38:00+02:00",
    ),
    "hl7/8.hl7": (
        hl7(record="BOX-5", time="20261025023000", created="20261025023900"),
        "2026-10-25T02:41:00+01:00",
    ),
    "fhir/7.json": (
        fhir(record="ma-4", time="2026-10-25T01:33:00Z"),
        "2026-10-25T02:53:00+01:00",
    ),
    "dasta/1.xml": (dasta(), "2026-10-24T09:30:00+02:00"),
    "dasta/2.xml": (
        dasta(created="2026-10-25T23:00:00+01:00", dosing="1-0-1-0"),
        "2026-10-25T23:00:00+01:00",
    ),
    "dasta/3.xml": (
        dasta(version="2", created="2026-10-24T12:00:00+02:00", end="2026-10-24T10:00:00+02:00"),
        "2026-10-24T15:00:00+02:00",
    ),
    "dasta/4.xml": (dasta(order="ORD-2"), "2026-10-24T09:30:00+02:00"),
    "dasta/5.xml": (
        dasta(order="ORD-2", version="2", start="2026-10-25T08:00:00+01:00"),
        "2026-10-24T15:00:00+02:00",
    ),
}
ARRIVALS = sorted({datetime.fromisoformat(arrival) for _, arrival in FILES.values()})
known_times = st.builds(
    lambda arrival, seconds: arrival + timedelta(seconds=seconds),
    st.sampled_from(ARRIVALS),
    st.sampled_from([-1, 0, 1]),
)
query_times = st.datetimes(datetime(2026, 10, 24), datetime(2026, 10, 27)).map(
    lambda moment: moment.replace(tzinfo=ARRIVALS[0].tzinfo)
)


def build(folder, files, runs):
    """Import in several runs, each in its own order, into a new database."""
    conn = open_db(Path(folder) / "test.db")
    for number, listed in enumerate(runs):
        (Path(folder) / str(number)).mkdir()
        write(Path(folder) / str(number), {path: files[path] for path in listed}, listed)
        import_data(conn, Path(folder) / str(number), KEY)
    return conn


@settings(max_examples=100, deadline=None)
@given(query_times, known_times, st.sampled_from([PATIENT, OTHER]))
def test_result_equals_a_world_where_later_messages_do_not_exist(at, known_at, patient):
    past = {
        path: file for path, file in FILES.items() if datetime.fromisoformat(file[1]) <= known_at
    }
    with tempfile.TemporaryDirectory() as everything, tempfile.TemporaryDirectory() as only_past:
        full = build(everything, FILES, [list(FILES)])
        cut = build(only_past, past, [list(past)])
        try:
            assert query(full, at, known_at, patient) == query(cut, at, known_at, patient)
        finally:
            full.close()
            cut.close()


@settings(max_examples=60, deadline=None)
@given(
    st.permutations(sorted(FILES)),
    st.lists(st.sampled_from(sorted(FILES)), unique=True),
    query_times,
    known_times,
)
def test_import_order_and_repetition_do_not_change_the_result(order, first, at, known_at):
    with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
        expected = build(one, FILES, [sorted(FILES)])
        shuffled = build(two, FILES, [first, order, order])
        try:
            assert query(shuffled, at, known_at) == query(expected, at, known_at)
        finally:
            expected.close()
            shuffled.close()


# Two times


def test_match_and_conflict_appear_only_when_the_second_source_arrives(ask):
    files = {"hl7/1.hl7": BOX, "fhir/1.json": NURSE}

    before = ask(files, known_at="2026-10-24T09:40:01+02:00")["administrations"]
    assert groups(before) == [["hl7/1.hl7"]]
    assert before[0]["match"] == "single_source"
    assert before[0]["conflicts"] == []

    after = ask(files, known_at="2026-10-24T09:40:02+02:00")["administrations"]
    assert groups(after) == [["fhir/1.json", "hl7/1.hl7"]]
    assert after[0]["match"] == "matched"
    assert after[0]["conflicts"] == [
        {
            "field": "dose",
            "between": "sources",
            "values": [
                {"value": {"value": "2.5", "unit": "mg"}, "message_ids": ["fhir/1.json"]},
                {"value": {"value": "5", "unit": "mg"}, "message_ids": ["hl7/1.hl7"]},
            ],
        }
    ]


def test_late_administration_is_not_visible_before_it_arrives(ask):
    files = {"hl7/1.hl7": (hl7(), "2026-10-24T15:30:00+02:00")}
    assert ask(files, known_at="2026-10-24T14:00:00+02:00")["administrations"] == []
    assert len(ask(files, known_at="2026-10-24T15:30:00+02:00")["administrations"]) == 1


def test_retraction_is_visible_only_after_it_arrives(ask):
    files = {
        "fhir/1.json": (fhir(), "2026-10-24T09:00:00+02:00"),
        "fhir/2.json": (fhir(version="2", status="entered-in-error"), "2026-10-24T10:00:00+02:00"),
    }
    before = ask(files, known_at="2026-10-24T09:59:59+02:00")
    assert (len(before["administrations"]), len(before["not_given"])) == (1, 0)

    after = ask(files)
    assert after["administrations"] == []
    assert groups(after["not_given"]) == [["fhir/2.json"]]
    assert after["not_given"][0]["earlier_versions"][0]["message_id"] == "fhir/1.json"


def test_retraction_that_arrives_first_still_wins(ask):
    files = {
        "hl7/1.hl7": (hl7(created="20261024082500", action="D"), "2026-10-24T08:26:00+02:00"),
        "hl7/2.hl7": (hl7(created="20261024081200"), "2026-10-24T08:40:00+02:00"),
    }
    result = ask(files)
    assert result["administrations"] == []
    assert groups(result["not_given"]) == [["hl7/1.hl7"]]


# Matching


@pytest.mark.parametrize(
    ("nurse_time", "matched"),
    [
        ("2026-10-24T06:15:00Z", True),
        ("2026-10-24T06:15:01Z", False),
        ("2026-10-24T05:55:00Z", True),
        ("2026-10-24T05:54:59Z", False),
    ],
)
def test_match_limit_is_ten_minutes_both_ways(ask, nurse_time, matched):
    result = ask({"hl7/1.hl7": BOX, "fhir/1.json": (fhir(time=nurse_time), LATER)})
    assert len(result["administrations"]) == (1 if matched else 2)


def test_second_box_record_twelve_minutes_later_stays_separate(ask):
    result = ask(
        {
            "hl7/1.hl7": (hl7(time="20261024080300"), "2026-10-24T08:06:00+02:00"),
            "hl7/2.hl7": (
                hl7(record="BOX-2", time="20261024081500"),
                "2026-10-24T08:23:00+02:00",
            ),
            "fhir/1.json": (fhir(time="2026-10-24T06:03:00Z"), "2026-10-24T08:24:00+02:00"),
        }
    )
    assert groups(result["administrations"]) == [["fhir/1.json", "hl7/1.hl7"], ["hl7/2.hl7"]]


def test_several_candidates_are_not_merged(ask):
    result = ask(
        {
            "hl7/1.hl7": BOX,
            "hl7/2.hl7": (hl7(record="BOX-2", time="20261024081000"), BOX[1]),
            "fhir/1.json": NURSE,
        }
    )
    items = {min(message_ids(item)): item for item in result["administrations"]}
    assert set(items) == {"hl7/1.hl7", "hl7/2.hl7", "fhir/1.json"}
    assert {item["match"] for item in items.values()} == {"ambiguous"}
    possible = items["fhir/1.json"]["possible_matches"]
    assert [match["record_id"] for match in possible] == ["BOX-1", "BOX-2"]


def test_other_drug_is_not_matched(ask):
    result = ask({"hl7/1.hl7": BOX, "fhir/1.json": (fhir(code="76310"), NURSE[1])})
    assert len(result["administrations"]) == 2


def test_two_administrations_in_the_repeated_hour_stay_apart(ask):
    night = {"created": "20261025023700", "time": "20261025023000"}
    result = ask(
        {
            "hl7/1.hl7": (hl7(record="BOX-1", **night), "2026-10-25T02:38:00+02:00"),
            "hl7/2.hl7": (hl7(record="BOX-2", **night), "2026-10-25T02:41:00+01:00"),
            "fhir/1.json": (fhir(record="ma-1", time="2026-10-25T00:31:00Z"), LATER),
            "fhir/2.json": (fhir(record="ma-2", time="2026-10-25T01:33:00Z"), LATER),
        },
        at="2026-10-25T12:00:00+01:00",
    )
    assert groups(result["administrations"]) == [
        ["fhir/1.json", "hl7/1.hl7"],
        ["fhir/2.json", "hl7/2.hl7"],
    ]


def test_nurse_retraction_of_a_box_administration_is_a_conflict(ask):
    result = ask({"hl7/1.hl7": BOX, "fhir/1.json": (fhir(status="entered-in-error"), LATER)})
    [item] = result["administrations"]
    assert message_ids(item) == {"hl7/1.hl7", "fhir/1.json"}
    assert conflicts(item) == {("status", "sources")}


def test_retracted_record_does_not_compete_with_its_replacement(ask):
    result = ask(
        {
            "hl7/1.hl7": BOX,
            "fhir/1.json": (fhir(record="ma-1", status="entered-in-error"), LATER),
            "fhir/2.json": (fhir(record="ma-2"), LATER),
        }
    )
    assert groups(result["administrations"]) == [["fhir/2.json", "hl7/1.hl7"]]
    assert result["administrations"][0]["conflicts"] == []
    assert groups(result["not_given"]) == [["fhir/1.json"]]


# Doses


@pytest.mark.parametrize(
    ("dose", "unit", "conflict"),
    [
        ("0.005", "g", False),
        ("5.0", "mg", False),
        ("5000", "ug", False),
        ("0.0025", "g", True),
        ("5", "mL", True),  # cannot be converted
        ("1e9999999", "mg", True),
    ],
)
def test_doses_are_compared_after_unit_conversion(ask, dose, unit, conflict):
    result = ask({"hl7/1.hl7": BOX, "fhir/1.json": (fhir(dose=dose, unit=unit), LATER)})
    [item] = result["administrations"]
    assert conflicts(item) == ({("dose", "sources")} if conflict else set())
    assert item["reports"][0]["dose"] == {"value": dose, "unit": unit}  # as it arrived


def test_missing_dose_is_marked_and_is_not_a_conflict(ask):
    result = ask({"hl7/1.hl7": BOX, "fhir/1.json": (fhir(dose="a lot"), LATER)})
    [item] = result["administrations"]
    assert item["conflicts"] == []
    assert [report["missing"] for report in item["reports"]] == [["dose"], []]


# Time boundaries


@pytest.mark.parametrize(
    ("at", "inside"),
    [
        ("2026-10-24T08:04:59+02:00", False),
        ("2026-10-24T08:05:00+02:00", True),
        ("2026-10-25T07:04:59+01:00", True),  # the clocks went back in between
        ("2026-10-25T07:05:00+01:00", False),
    ],
)
def test_administration_window(ask, at, inside):
    assert len(ask({"hl7/1.hl7": BOX}, at=at)["administrations"]) == int(inside)


def test_pair_is_not_split_at_the_edge_of_the_window(ask):
    result = ask({"hl7/1.hl7": BOX, "fhir/1.json": NURSE}, at="2026-10-24T08:06:00+02:00")
    assert groups(result["administrations"]) == [["fhir/1.json", "hl7/1.hl7"]]


@pytest.mark.parametrize(
    ("at", "valid"),
    [
        ("2026-10-20T07:59:59+02:00", False),
        ("2026-10-20T08:00:00+02:00", True),
        ("2026-10-24T09:59:59+02:00", True),
        ("2026-10-24T10:00:00+02:00", False),
    ],
)
def test_order_validity(ask, at, valid):
    export = dasta(end="2026-10-24T10:00:00+02:00", status="ukoncena")
    assert len(ask({"dasta/1.xml": (export, NOON)}, at=at)["orders"]) == int(valid)


@pytest.mark.parametrize("limits", [{"end": "soon"}, {"start": "once"}, {"status": "ukoncena"}])
def test_order_with_an_unknown_limit_is_returned_and_flagged(ask, limits):
    [order] = ask({"dasta/1.xml": (dasta(**limits), NOON)})["orders"]
    assert order["reports"][0]["validity_uncertain"] is True


# A new version of an order that starts only after the moment we ask about

NEW_DOSING = {
    "dasta/1.xml": (dasta(dosing="1-0-0-0"), "2026-10-24T09:00:00+02:00"),
    "dasta/2.xml": (
        dasta(version="2", dosing="2-0-0-0", start="2026-10-25T08:00:00+01:00"),
        "2026-10-24T23:00:00+02:00",
    ),
}


@pytest.mark.parametrize(
    ("at", "known_at", "dosing", "newer"),
    [
        (NOON, "2026-10-24T22:59:59+02:00", "1-0-0-0", []),  # version 2 is not known yet
        (NOON, LATER, "1-0-0-0", ["dasta/2.xml"]),
        ("2026-10-25T07:59:59+01:00", LATER, "1-0-0-0", ["dasta/2.xml"]),
        ("2026-10-25T08:00:00+01:00", LATER, "2-0-0-0", []),
    ],
)
def test_version_that_starts_later_does_not_hide_the_one_before(ask, at, known_at, dosing, newer):
    [order] = ask(NEW_DOSING, at=at, known_at=known_at)["orders"]
    assert [report["dosing"] for report in order["reports"]] == [dosing]
    assert [version["message_id"] for version in order["newer_versions"]] == newer
    assert order["conflicts"] == []


def test_several_versions_that_start_later_are_all_named(ask):
    third = dasta(version="3", dosing="3-0-0-0", start="2026-10-26T08:00:00+01:00")
    [order] = ask(NEW_DOSING | {"dasta/3.xml": (third, LATER)})["orders"]
    assert order["reports"][0]["dosing"] == "1-0-0-0"
    newer = [(v["message_id"], v["version"], v["valid_from"]) for v in order["newer_versions"]]
    assert newer == [
        ("dasta/2.xml", 2, "2026-10-25T07:00:00.000000Z"),
        ("dasta/3.xml", 3, "2026-10-26T07:00:00.000000Z"),
    ]


def test_shortened_order_does_not_bring_back_the_version_without_an_end(ask):
    ended = dasta(version="2", end="2026-10-24T10:00:00+02:00")
    later = dasta(version="3", start="2026-10-25T08:00:00+01:00")
    files = {"dasta/1.xml": (dasta(), NOON), "dasta/2.xml": (ended, LATER)}
    assert ask(files)["orders"] == []
    assert ask(files | {"dasta/3.xml": (later, LATER)})["orders"] == []


def test_older_version_of_another_patient_is_not_returned(ask):
    files = NEW_DOSING | {"dasta/1.xml": (dasta(birth_number=OTHER_NUMBER), NOON)}
    assert ask(files)["orders"] == []


def test_administration_without_a_time_is_listed_separately(ask):
    result = ask({"hl7/1.hl7": (hl7(time="morning"), NOON)})
    assert result["administrations"] == []
    assert groups(result["undated"]) == [["hl7/1.hl7"]]


# Conflicts between versions


def test_same_order_version_with_other_content_is_a_conflict(ask):
    result = ask(
        {
            "dasta/1.xml": (dasta(), "2026-10-24T23:00:00+02:00"),
            "dasta/2.xml": (
                dasta(dosing="1-0-1-0", created="2026-10-25T23:00:00+01:00"),
                "2026-10-25T23:00:00+01:00",
            ),
        }
    )
    [order] = result["orders"]
    assert conflicts(order) == {("dosing", "versions")}
    assert [report["dosing"] for report in order["reports"]] == ["1-0-0-0", "1-0-1-0"]


def test_order_that_only_changed_its_state_is_not_a_conflict(ask):
    end = "2026-10-26T10:00:00+01:00"
    result = ask(
        {
            "dasta/1.xml": (dasta(end=end), "2026-10-24T23:00:00+02:00"),
            "dasta/2.xml": (
                dasta(end=end, status="ukoncena", created="2026-10-26T23:00:00+01:00"),
                "2026-10-26T23:00:00+01:00",
            ),
        }
    )
    [order] = result["orders"]
    assert order["conflicts"] == []
    assert message_ids(order) == {"dasta/1.xml", "dasta/2.xml"}


def test_order_is_returned_if_any_conflicting_version_is_valid(ask):
    ended = dasta(end="2026-10-24T10:00:00+02:00", created="2026-10-25T23:00:00+01:00")
    result = ask({"dasta/1.xml": (dasta(), NOON), "dasta/2.xml": (ended, LATER)})
    assert conflicts(result["orders"][0]) == {("valid_to", "versions")}


@pytest.mark.parametrize(
    ("created", "arrival", "conflict"),
    [
        ("20261024081200", LATER, True),  # created at the same time
        ("unreadable", LATER, True),
        ("20261024081300", LATER, False),  # an ordinary correction
    ],
)
def test_box_versions_that_cannot_be_ordered_are_a_conflict(ask, created, arrival, conflict):
    result = ask({"hl7/1.hl7": BOX, "hl7/2.hl7": (hl7(created=created, dose="7"), arrival)})
    [item] = result["administrations"]
    assert conflicts(item) == ({("dose", "versions")} if conflict else set())
    assert ("7" in [report["dose"]["value"] for report in item["reports"]]) is True


def test_retraction_in_the_repeated_hour_is_not_hidden(ask):
    # The original was created at the first 02:50 but arrived late, so it is read as the
    # second 02:50, after the retraction from the second 02:10.
    result = ask(
        {
            "hl7/1.hl7": (
                hl7(created="20261025025000", time="20261025014000"),
                "2026-10-25T04:00:00+01:00",
            ),
            "hl7/2.hl7": (
                hl7(created="20261025021000", time="20261025014000", action="D"),
                "2026-10-25T02:11:00+01:00",
            ),
        },
        at="2026-10-25T12:00:00+01:00",
    )
    assert conflicts(result["administrations"][0]) == {("status", "versions")}


def test_message_delivered_in_both_repeated_hours_shows_both_times(ask):
    message = hl7(created="20261025023700", time="20261025023000")
    result = ask(
        {
            "hl7/1.hl7": (message, "2026-10-25T02:38:00+02:00"),
            "hl7/2.hl7": (message, "2026-10-25T02:41:00+01:00"),
        },
        at="2026-10-25T12:00:00+01:00",
    )
    [item] = result["administrations"]
    assert conflicts(item) == {("administered_at", "versions")}


def test_same_number_written_differently_is_not_a_conflict(ask):
    files = {
        "hl7/1.hl7": (hl7(dose="5", unit="mL"), NOON),
        "hl7/2.hl7": (hl7(dose="5.0", unit="mL"), NOON),
    }
    assert ask(files)["administrations"][0]["conflicts"] == []


def test_two_doses_without_a_unit_are_still_compared(ask):
    result = ask({"hl7/1.hl7": (hl7(unit=""), NOON), "hl7/2.hl7": (hl7(unit="", dose="7"), NOON)})
    assert conflicts(result["administrations"][0]) == {("dose", "versions")}


def test_repeated_delivery_is_one_report_with_both_messages(ask):
    [item] = ask({"hl7/1.hl7": BOX, "hl7/2.hl7": (BOX[0], NOON)})["administrations"]
    assert len(item["reports"]) == 1
    assert message_ids(item) == {"hl7/1.hl7", "hl7/2.hl7"}
    assert item["conflicts"] == []


# Unreadable corrections and changed patients


def test_correction_with_an_unreadable_dose_does_not_fall_back(ask):
    broken = fhir(version="2", dose="a lot")
    result = ask({"fhir/1.json": NURSE, "fhir/2.json": (broken, LATER)})
    [report] = result["administrations"][0]["reports"]
    assert report["dose"]["value"] is None
    assert report["missing"] == ["dose"]
    assert report["sources"][0]["problems"] == ["administration 1: invalid dose"]


def test_correction_with_an_unreadable_patient_stays_with_the_patient(ask):
    broken = fhir(version="2", birth_number="?")
    result = ask({"fhir/1.json": NURSE, "fhir/2.json": (broken, LATER)})
    [report] = result["administrations"][0]["reports"]
    assert report["sources"][0]["message_id"] == "fhir/2.json"
    assert report["missing"] == ["patient"]


def test_correction_to_another_patient_moves_the_administration(ask):
    files = {
        "fhir/1.json": NURSE,
        "fhir/2.json": (fhir(version="2", birth_number=OTHER_NUMBER), LATER),
    }
    assert ask(files)["administrations"] == []
    assert len(ask(files, patient=OTHER)["administrations"]) == 1


def test_conflict_about_the_patient_does_not_reveal_the_other_one(ask):
    files = {
        "dasta/1.xml": (dasta(), NOON),
        "dasta/2.xml": (dasta(birth_number=OTHER_NUMBER, hospital_id="FM-2"), NOON),
    }
    result = ask(files)
    assert ("patient", "versions") in conflicts(result["orders"][0])
    assert OTHER not in json.dumps(result)
    assert "FM-2" not in json.dumps(result)


def test_unreadable_correction_is_a_warning(ask):
    result = ask({"fhir/1.json": NURSE, "fhir/2.json": (fhir(version="two"), LATER)})
    assert groups(result["administrations"]) == [["fhir/1.json"]]
    assert [warning["message_id"] for warning in result["warnings"]] == ["fhir/2.json"]


@pytest.mark.parametrize(
    ("path", "content", "warned"),
    [
        ("hl7/9.hl7", b"broken", True),
        ("fhir/9.json", fhir(birth_number=""), True),
        ("dasta/9.xml", dasta(order=""), True),  # a skipped order
        ("fhir/9.json", fhir(birth_number=OTHER_NUMBER, dose="a lot"), False),
    ],
)
def test_message_that_may_concern_anyone_is_a_warning(ask, path, content, warned):
    result = ask({path: (content, NOON)}, known_at=NOON)
    assert [warning["message_id"] for warning in result["warnings"]] == ([path] if warned else [])
    result = ask({path: (content, NOON)}, known_at="2026-10-24T11:59:59+02:00")
    assert result["warnings"] == []


@pytest.mark.parametrize("broken", [{"time": "x"}, {"code": "x"}])
def test_retraction_with_an_unreadable_field_still_conflicts_with_the_box(ask, broken):
    retraction = fhir(version="2", status="entered-in-error", **broken)
    result = ask({"hl7/1.hl7": BOX, "fhir/1.json": NURSE, "fhir/2.json": (retraction, LATER)})
    [item] = result["administrations"]
    assert message_ids(item) == {"hl7/1.hl7", "fhir/2.json"}
    assert ("status", "sources") in conflicts(item)
    assert result["not_given"] == []


def test_unreadable_time_stays_empty_but_keeps_its_place(ask):
    files = {"fhir/1.json": NURSE, "fhir/2.json": (fhir(version="2", time="x"), LATER)}
    [report] = ask(files)["administrations"][0]["reports"]
    assert report["administered_at"] is None
    assert report["missing"] == ["administered_at"]
    assert ask(files, at="2026-10-01T12:00:00+02:00")["administrations"] == []


@pytest.mark.parametrize("order", [("", "000101 / 1234"), ("000101 / 1234", "")])
def test_record_with_a_patient_in_another_version_does_not_warn_others(ask, order):
    files = {
        "fhir/1.json": (fhir(birth_number=order[0]), "2026-10-24T09:00:00+02:00"),
        "fhir/2.json": (fhir(version="2", birth_number=order[1]), "2026-10-24T10:00:00+02:00"),
    }
    assert ask(files, patient=OTHER)["warnings"] == []
    early = ask(files, patient=OTHER, known_at="2026-10-24T09:30:00+02:00")["warnings"]
    assert len(early) == (0 if order[0] else 1)  # the correction was not known yet


# Orders that are not known yet


def test_order_becomes_known_when_its_export_arrives(ask):
    files = {"hl7/1.hl7": BOX, "dasta/1.xml": (dasta(), "2026-10-24T23:00:43+02:00")}

    before = ask(files, known_at="2026-10-24T23:00:42+02:00")
    assert before["orders_as_of"] is None
    assert before["orders"] == []
    assert before["administrations"][0]["reports"][0]["order_id"] == "ORD-1"
    assert before["administrations"][0]["reports"][0]["order_known"] is False

    after = ask(files, known_at="2026-10-24T23:00:43+02:00")
    assert after["orders_as_of"]["message_id"] == "dasta/1.xml"
    assert after["orders_as_of"]["created_at"] == "2026-10-24T21:00:00.000000Z"
    assert len(after["orders"]) == 1
    assert after["administrations"][0]["reports"][0]["order_known"] is True


def test_record_without_an_order_id_does_not_claim_an_unknown_order(ask):
    [item] = ask({"fhir/1.json": NURSE})["administrations"]
    assert item["reports"][0]["order_known"] is None


def test_drug_code_is_returned_also_as_it_arrived(ask):
    result = ask(
        {
            "hl7/1.hl7": BOX,
            "fhir/1.json": (fhir(), NURSE[1]),
            "dasta/1.xml": (dasta(code="94114"), "2026-10-24T09:30:00+02:00"),
        }
    )
    [item], [order] = result["administrations"], result["orders"]
    codes = {r["source"]: (r["sukl_code"], r["sukl_code_raw"]) for r in item["reports"]}
    assert codes == {"hl7": ("0094114", "0094114"), "fhir": ("0094114", "94114")}
    assert order["reports"][0]["sukl_code_raw"] == "94114"
    assert item["conflicts"] == []  # the same drug, only written differently


def test_unreadable_drug_code_is_missing_but_shown_as_it_arrived(ask):
    [item] = ask({"fhir/1.json": (fhir(code="94-114"), NURSE[1])})["administrations"]
    [report] = item["reports"]
    assert (report["sukl_code"], report["sukl_code_raw"]) == (None, "94-114")
    assert "sukl_code" in report["missing"]
