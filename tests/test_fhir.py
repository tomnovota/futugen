import json
from datetime import UTC, datetime

import pytest

from medtimeline.adapters.fhir import parse
from medtimeline.parsed import UnreadableMessage

SUKL = "https://example.cz/kod-sukl"


def resource(**changes):
    """A complete resource. A change to None removes the field."""
    fields = {
        "resourceType": "MedicationAdministration",
        "id": "ma-1",
        "meta": {"versionId": "1", "lastUpdated": "2026-10-24T09:40:00+02:00"},
        "status": "completed",
        "medicationCodeableConcept": {"coding": [{"system": SUKL, "code": "94114"}]},
        "subject": {
            "identifier": {"system": "https://example.cz/rodne-cislo", "value": "000101 / 1234"}
        },
        "effectiveDateTime": "2026-10-24T06:07:00Z",
        "dosage": {"dose": {"value": 2.5, "unit": "mg"}},
        "note": [{"text": "Podáno."}],
    } | changes
    return {name: value for name, value in fields.items() if value is not None}


def read(**changes):
    return parse(json.dumps(resource(**changes)).encode())


def test_fields_are_read_as_they_arrived():
    parsed = read()
    [item] = parsed.administrations
    assert parsed.native_id == item.record_id == "ma-1"
    assert parsed.created_at == datetime(2026, 10, 24, 7, 40, tzinfo=UTC)
    assert (item.version_no, item.state, item.status_raw) == (1, "given", "completed")
    assert item.administered_at == datetime(2026, 10, 24, 6, 7, tzinfo=UTC)
    assert (item.sukl_code_raw, item.birth_number) == ("94114", "000101 / 1234")
    assert (item.dose_value, item.dose_unit, item.note) == ("2.5", "mg", "Podáno.")
    assert parsed.problems == []


@pytest.mark.parametrize("number", ["0.005", "5", "2.50", "0.1000000000000000055"])
def test_dose_keeps_the_exact_decimal(number):
    text = json.dumps(resource()).replace("2.5", number)
    assert parse(text.encode()).administrations[0].dose_value == number


def test_unit_code_is_preferred_to_its_label():
    dose = {"value": 1, "unit": "gram", "code": "g"}
    assert read(dosage={"dose": dose}).administrations[0].dose_unit == "g"


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("completed", "given"),
        ("entered-in-error", "retracted"),
        ("in-progress", "other"),
        ("not-done", "other"),
        ("on-hold", "other"),
        ("stopped", "other"),
        ("unknown", "other"),
        ("made-up", "other"),
    ],
)
def test_status(status, state):
    [item] = read(status=status).administrations
    assert (item.state, item.status_raw) == (state, status)


def test_drug_from_a_contained_medication():
    coding = [{"system": SUKL, "code": "94114", "display": "WARFARIN"}]
    parsed = read(
        medicationCodeableConcept=None,
        medicationReference={"reference": "#b"},
        contained=[
            {"resourceType": "Medication", "id": "a", "code": {"coding": []}},
            {"resourceType": "Medication", "id": "b", "code": {"coding": coding}},
        ],
    )
    [item] = parsed.administrations
    assert (item.sukl_code_raw, item.drug_name) == ("94114", "WARFARIN")
    assert parsed.problems == []


@pytest.mark.parametrize(
    "changes",
    [
        {"medicationCodeableConcept": None},
        {"medicationCodeableConcept": None, "medicationReference": {"reference": "#missing"}},
        {"medicationCodeableConcept": {"coding": [{"system": "atc", "code": "B01AA03"}]}},
        {
            "medicationCodeableConcept": {
                "coding": [{"system": SUKL, "code": "1"}, {"system": SUKL, "code": "2"}]
            }
        },
    ],
)
def test_missing_or_contradictory_drug_code_is_left_empty_and_noted(changes):
    parsed = read(**changes)
    assert parsed.administrations[0].sukl_code_raw is None
    assert parsed.problems == ["administration 1: no single SÚKL code"]


@pytest.mark.parametrize(
    "subject",
    [
        None,
        {"display": "pacient, lůžko 4"},
        {"identifier": {"system": "https://example.cz/other", "value": "0001011234"}},
    ],
)
def test_only_the_birth_number_system_identifies_the_patient(subject):
    assert read(subject=subject).administrations[0].birth_number is None


@pytest.mark.parametrize("time", [None, "2026-10-24", "2026-10-24T08:07:00", "ráno", 5, {}])
def test_unusable_time_is_left_empty_and_noted(time):
    parsed = read(effectiveDateTime=time)
    assert parsed.administrations[0].administered_at is None
    assert parsed.problems == ["administration 1: missing or invalid time"]


@pytest.mark.parametrize(
    "changes",
    [
        {"id": None},
        {"status": None},
        {"meta": {"lastUpdated": "2026-10-24T09:40:00+02:00"}},
        {"meta": {"lastUpdated": "2026-10-24T09:40:00+02:00", "versionId": "a"}},
        {"meta": {"lastUpdated": "2026-10-24T09:40:00+02:00", "versionId": "9" * 30}},
    ],
)
def test_record_that_cannot_be_versioned_is_skipped_and_noted(changes):
    parsed = read(**changes)
    assert parsed.administrations == []
    [problem] = parsed.problems
    assert "skipped" in problem


@pytest.mark.parametrize("wrong", ["text", 5, [], [1], {"x": 1}, True])
@pytest.mark.parametrize("name", ["medicationCodeableConcept", "subject", "dosage", "note"])
def test_retraction_survives_a_field_of_the_wrong_shape(name, wrong):
    [item] = read(status="entered-in-error", **{name: wrong}).administrations
    assert (item.record_id, item.state) == ("ma-1", "retracted")


def test_several_notes_are_kept():
    [item] = read(note=[{"text": "a"}, {"text": "b"}]).administrations
    assert item.note == "a\nb"


@pytest.mark.parametrize(
    "changes",
    [
        {"statusReason": [{"text": "x"}]},
        {"dosage": {"dose": {"value": 1, "unit": "mg"}, "text": "x"}},
        {"note": [{"author": "x"}]},
        {"note": "x"},
    ],
)
def test_content_that_is_not_imported_is_noted(changes):
    assert len(read(**changes).problems) == 1


@pytest.mark.parametrize(
    "content",
    [b"", b"\xff", b"{", b"[]", b"5", b'{"resourceType": "Patient"}', b'{"id": "\\ud800"}'],
)
def test_unreadable_message(content):
    with pytest.raises(UnreadableMessage):
        parse(content)
