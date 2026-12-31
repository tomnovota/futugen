import json
import tempfile
from datetime import datetime
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from medtimeline import importer
from medtimeline.db import open_db
from medtimeline.identity import MARKER, patient_id
from medtimeline.importer import ImportStopped, import_data

KEY = b"test key"
BIRTH_NUMBER = "0001011234"  # made up
RECEIVED = "2026-10-24T08:12:30+02:00"


def hl7(
    *,
    pid="000101/1234^^^RC",
    order="ORD-1",
    record="BOX-1",
    time="20261024080500",
    created="20261024081200",
    drug="0094114^WARFARIN^SUKL",
    dose="5",
    unit="mg",
    completion="CP",
    action="A",
    message_id="MSG1",
):
    segments = [
        f"MSH|^~\\&|BOX|A|B|FN|{created}||RAS^O17^RAS_O17|{message_id}|P|2.5",
        f"PID|||{pid}||NOVAK^JAN",
        f"ORC|RE|{order}|{record}",
        f"RXA|0|1|{time}|{time}|{drug}|{dose}|{unit}" + "|" * 13 + f"{completion}|{action}",
    ]
    return "\r".join(segments).encode()


def fhir(
    *,
    record="ma-1",
    version="1",
    status="completed",
    updated="2026-10-24T08:20:00+02:00",
    time="2026-10-24T06:07:00Z",
    code="94114",
    name="WARFARIN",
    birth_number="000101 / 1234",
    dose="5",
    unit="mg",
    note="Podáno.",
):
    coding = {"system": "https://example.cz/kod-sukl", "code": code, "display": name}
    identifier = {"system": "https://example.cz/rodne-cislo", "value": birth_number}
    resource = {
        "resourceType": "MedicationAdministration",
        "id": record,
        "meta": {"versionId": version, "lastUpdated": updated},
        "status": status,
        "medicationCodeableConcept": {"coding": [coding]},
        "subject": {"identifier": identifier},
        "effectiveDateTime": time,
        "dosage": {"dose": {"value": dose, "unit": unit}},
        "note": [{"text": note}],
    }
    return json.dumps(resource).encode()


def dasta(
    *,
    export="E1",
    created="2026-10-24T23:00:00+02:00",
    birth_number=BIRTH_NUMBER,
    hospital_id="FM-1",
    order="ORD-1",
    version="1",
    status="platna",
    code="0094114",
    name="WARFARIN",
    dosing="1-0-0-0",
    route="p.o.",
    start="2026-10-20T08:00:00+02:00",
    end="",
    recorded="2026-10-20T07:50:00+02:00",
):
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<dasta xmlns="urn:cz-mzcr:ns:dasta:ds4:ds_dasta" id_soubor="{export}" dat_vb="{created}">
  <is icz="1"><ip id_pac="{hospital_id}" rodcis="{birth_number}">
    <jmeno>{birth_number}</jmeno>
    <ordinace id="{order}" verze="{version}" stav="{status}">
      <kod_sukl>{code}</kod_sukl><nazev>{name}</nazev><davkovani>{dosing}</davkovani>
      <cesta>{route}</cesta><platnost_od>{start}</platnost_od><platnost_do>{end}</platnost_do>
      <zapsano>{recorded}</zapsano>
    </ordinace>
  </ip></is>
</dasta>""".encode()


def write(data_dir, files, listed=None):
    """files: path -> (content, arrival time). Only the listed paths go to the manifest."""
    lines = ["soubor;prijato"]
    for path in files if listed is None else listed:
        lines.append(f"{path};{files[path][1]}")
    for path, (content, _) in files.items():
        (data_dir / path).parent.mkdir(parents=True, exist_ok=True)
        (data_dir / path).write_bytes(content)
    (data_dir / "manifest.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def contents(conn):
    return {
        table: sorted((tuple(row) for row in conn.execute(f"SELECT * FROM {table}")), key=repr)
        for table in ("message", "order_version", "administration_version")
    }


def rows(conn):
    return conn.execute(
        "SELECT * FROM administration_version ORDER BY message_id, item_no"
    ).fetchall()


@pytest.fixture
def conn(tmp_path):
    conn = open_db(tmp_path / "test.db")
    yield conn
    conn.close()


@pytest.fixture
def load(conn, tmp_path):
    """Import files, given as path -> (content, arrival time)."""

    def load(files, listed=None):
        write(tmp_path / "data", files, listed)
        return import_data(conn, tmp_path / "data", KEY)

    (tmp_path / "data").mkdir()
    return load


FILES = {
    # the correction arrives before its original
    "hl7/1.hl7": (hl7(action="D", created="20261024082000"), "2026-10-24T08:21:00+02:00"),
    "hl7/2.hl7": (hl7(), "2026-10-24T08:40:00+02:00"),
    # the same message delivered twice
    "hl7/3.hl7": (hl7(record="BOX-2", message_id="M2"), "2026-10-24T08:13:00+02:00"),
    "hl7/4.hl7": (hl7(record="BOX-2", message_id="M2"), "2026-10-24T08:18:00+02:00"),
    # the repeated hour, a broken field and a broken file
    "hl7/5.hl7": (hl7(record="BOX-3", time="20261025023000"), "2026-10-25T02:41:30+01:00"),
    "hl7/6.hl7": (hl7(record="BOX-4", time="yesterday"), RECEIVED),
    "hl7/7.hl7": (b"\xff\xfe", RECEIVED),
    # FHIR: a correction before its original, an unknown status and a broken file
    "fhir/1.json": (fhir(version="2", status="entered-in-error"), "2026-10-24T09:30:00+02:00"),
    "fhir/2.json": (fhir(), "2026-10-24T11:02:00+02:00"),
    "fhir/3.json": (fhir(record="ma-2", status="new-status"), RECEIVED),
    "fhir/4.json": (b"{", RECEIVED),
    # DASTA: the same version with another state, a newer version and a broken file
    "dasta/1.xml": (dasta(), "2026-10-24T23:00:43+02:00"),
    "dasta/2.xml": (dasta(status="ukoncena"), "2026-10-25T23:00:40+01:00"),
    "dasta/3.xml": (dasta(version="2", status="nova"), "2026-10-26T23:00:40+01:00"),
    "dasta/4.xml": (b"<dasta>", RECEIVED),
}


@settings(max_examples=40, deadline=None)
@given(st.lists(st.lists(st.sampled_from(sorted(FILES)), unique=True), max_size=4), st.data())
def test_order_and_repetition_do_not_change_the_database(runs, data):
    last_run = data.draw(st.permutations(sorted(FILES)))
    with tempfile.TemporaryDirectory() as folder:
        expected = open_db(":memory:")
        write(Path(folder), FILES)
        import_data(expected, Path(folder), KEY)

        conn = open_db(":memory:")
        for listed in [*runs, last_run]:
            write(Path(folder), FILES, listed)
            import_data(conn, Path(folder), KEY)
        assert contents(conn) == contents(expected)
        assert len(contents(conn)["message"]) == len(FILES)
        conn.close()
        expected.close()


def test_correction_before_its_original_is_kept(conn, load):
    correction = {"hl7/1.hl7": FILES["hl7/1.hl7"]}
    load(correction)
    assert [row["state"] for row in rows(conn)] == ["retracted"]
    load(correction | {"hl7/2.hl7": FILES["hl7/2.hl7"]})
    assert [(row["record_id"], row["state"]) for row in rows(conn)] == [
        ("BOX-1", "retracted"),
        ("BOX-1", "given"),
    ]


def test_fhir_correction_before_its_original_is_kept(conn, load):
    correction = {"fhir/1.json": FILES["fhir/1.json"]}
    load(correction)
    assert [row["state"] for row in rows(conn)] == ["retracted"]
    load(correction | {"fhir/2.json": FILES["fhir/2.json"]})
    assert [(row["record_id"], row["version_no"], row["state"]) for row in rows(conn)] == [
        ("ma-1", 2, "retracted"),
        ("ma-1", 1, "given"),
    ]


def test_both_sources_give_the_same_patient_code_and_time_format(conn, load):
    load({"hl7/1.hl7": (hl7(), RECEIVED), "fhir/1.json": (fhir(), RECEIVED)})
    nurse, box = rows(conn)
    assert nurse["patient_id"] == box["patient_id"] == patient_id(BIRTH_NUMBER, KEY)
    assert nurse["sukl_code"] == box["sukl_code"] == "0094114"
    assert (nurse["sukl_code_raw"], box["sukl_code_raw"]) == ("94114", "0094114")
    assert nurse["administered_at"] == "2026-10-24T06:07:00.000000Z"
    assert box["administered_at"] == "2026-10-24T06:05:00.000000Z"


def test_every_export_keeps_its_own_row_for_an_order(conn, load):
    load({path: FILES[path] for path in ("dasta/3.xml", "dasta/2.xml", "dasta/1.xml")})
    stored = conn.execute("SELECT version_no, state FROM order_version ORDER BY message_id")
    assert [tuple(row) for row in stored] == [(1, "active"), (1, "ended"), (2, "other")]


def test_order_is_stored_in_the_common_form(conn, load):
    message = dasta(start="2026-10-25T02:30:00+01:00")
    load({"dasta/1.xml": (message, "2026-10-25T23:00:00+01:00"), "hl7/1.hl7": (hl7(), RECEIVED)})
    [order] = conn.execute("SELECT * FROM order_version")
    [administration] = rows(conn)
    for column in ("patient_id", "sukl_code", "order_id"):
        assert order[column] == administration[column]
    assert order["valid_from"] == "2026-10-25T01:30:00.000000Z"
    assert (order["valid_to"], order["valid_to_unknown"]) == (None, 0)
    assert (order["dosing"], order["hospital_patient_id"]) == ("1-0-0-0", "FM-1")


@pytest.mark.parametrize("end", ["zítra", "2026-10-25", "0001-01-01T00:00:00+02:00"])
def test_unreadable_end_does_not_look_like_no_end(conn, load, end):
    report = load({"dasta/1.xml": (dasta(end=end), RECEIVED)})
    [order] = conn.execute("SELECT * FROM order_version")
    assert (order["valid_to"], order["valid_to_unknown"]) == (None, 1)
    assert len(report.problems) == 1


@pytest.mark.parametrize(
    "changed", [(hl7(dose="6"), RECEIVED), (hl7(), "2026-10-24T09:00:00+02:00")]
)
def test_known_path_with_other_content_or_arrival_stops_and_saves_nothing(conn, load, changed):
    load({"hl7/2.hl7": (hl7(), RECEIVED)})
    before = contents(conn)
    with pytest.raises(ImportStopped, match="hl7/2.hl7"):
        load({"hl7/1.hl7": (hl7(record="NEW"), RECEIVED), "hl7/2.hl7": changed})
    assert contents(conn) == before


@pytest.mark.parametrize(
    ("received", "expected", "ambiguous"),
    [
        # only the first 02:30 had happened
        ("2026-10-25T02:38:50+02:00", "2026-10-25T00:30:00.000000Z", 0),
        # both had happened: the later one, flagged
        ("2026-10-25T02:41:30+01:00", "2026-10-25T01:30:00.000000Z", 1),
        # neither had happened: the earlier one, flagged
        ("2026-10-25T02:20:00+02:00", "2026-10-25T00:30:00.000000Z", 1),
    ],
)
def test_repeated_half_past_two(conn, load, received, expected, ambiguous):
    message = hl7(time="20261025023000", created="20261025023000")
    load({"hl7/1.hl7": (message, received)})
    [row] = rows(conn)
    assert (row["administered_at"], row["time_ambiguous"]) == (expected, ambiguous)
    [stored] = conn.execute("SELECT created_at, created_at_ambiguous FROM message")
    assert tuple(stored) == (expected, ambiguous)


@pytest.mark.parametrize(
    ("time", "expected"),
    [
        ("20261024080500", "2026-10-24T06:05:00.000000Z"),  # summer, +02:00
        ("20261026080500", "2026-10-26T07:05:00.000000Z"),  # winter, +01:00
        ("20260329023000", None),  # skipped when clocks went forward
        ("00010101000000", None),  # before the calendar starts in UTC
    ],
)
def test_local_time_is_converted_to_utc(conn, load, time, expected):
    report = load({"hl7/1.hl7": (hl7(time=time), "2026-10-26T09:00:00+01:00")})
    [row] = rows(conn)
    assert (row["administered_at"], row["administered_at_raw"]) == (expected, time)
    assert bool(report.problems) == (expected is None)


def test_retraction_with_a_broken_time_dose_and_patient_still_retracts(conn, load):
    message = hl7(action="D", time="2026", dose="five", pid="12^^^RC", drug="ABC^X^SUKL")
    report = load({"hl7/1.hl7": (message, RECEIVED)})
    [row] = rows(conn)
    assert (row["record_id"], row["state"]) == ("BOX-1", "retracted")
    for column in ("administered_at", "dose_value", "patient_id", "sukl_code"):
        assert row[column] is None
    [(message_id, error)] = report.problems
    assert message_id == "hl7/1.hl7"
    for text in ("time", "dose", "birth number", "SÚKL code"):
        assert text in error
    assert "five" not in error


def test_unreadable_message_is_stored_and_reported_again(conn, load):
    files = {"hl7/1.hl7": (b"rubbish", RECEIVED), "hl7/2.hl7": (hl7(), RECEIVED)}
    first = load(files)
    second = load(files)
    assert (first.imported, second.imported, second.already_stored) == (2, 0, 2)
    assert [path for path, _ in first.problems] == ["hl7/1.hl7"]
    assert second.problems == first.problems
    assert len(rows(conn)) == 1


def test_unexpected_parser_error_does_not_reveal_the_text(conn, load, monkeypatch):
    def broken(content):
        raise RuntimeError(BIRTH_NUMBER)

    monkeypatch.setitem(importer.ADAPTERS, "hl7", broken)
    report = load({"hl7/1.hl7": (hl7(), RECEIVED)})
    assert report.problems == [("hl7/1.hl7", "unreadable: unexpected RuntimeError")]


def test_files_that_cannot_be_stored_are_reported(conn, load, tmp_path):
    files = {
        "hl7/1.hl7": (hl7(), RECEIVED),
        "hl7/2.hl7": (hl7(), RECEIVED),
        "fax/1.txt": (b"", RECEIVED),
    }
    write(tmp_path / "data", files, ["hl7/1.hl7", "fax/1.txt"])
    (tmp_path / "data/hl7/1.hl7").unlink()
    report = import_data(conn, tmp_path / "data", KEY)
    assert {path for path, _ in report.not_stored} == {"hl7/1.hl7", "hl7/2.hl7", "fax/1.txt"}
    assert contents(conn)["message"] == []

    assert load(files, ["hl7/1.hl7"]).imported == 1  # picked up once it is there


@pytest.mark.parametrize(
    "text",
    [
        "",
        "file;received\n",
        "soubor;prijato\nhl7/1.hl7\n",
        "soubor;prijato\nhl7/1.hl7;2026-10-24T08:00:00\n",
        "soubor;prijato\n../1.hl7;2026-10-24T08:00:00+02:00\n",
        "soubor;prijato\nhl7/0001011234.hl7;2026-10-24T08:00:00+02:00\n",
        "soubor;prijato\na;2026-10-24T08:00:00+02:00\na;2026-10-24T09:00:00+02:00\n",
    ],
)
def test_broken_manifest_stops_the_import(conn, tmp_path, text):
    (tmp_path / "manifest.csv").write_text(text, encoding="utf-8")
    with pytest.raises(ImportStopped) as error:
        import_data(conn, tmp_path, KEY)
    assert BIRTH_NUMBER not in str(error.value)


def test_empty_key_stops_the_import(conn, tmp_path):
    with pytest.raises(ImportStopped):
        import_data(conn, tmp_path, b"")


def squeezed(text):
    return "".join(c for c in text if c not in " /.-–\n")


@pytest.mark.parametrize("number", ["0001011234", "000101/1234", "000101 / 1234"])
def test_no_readable_birth_number_after_import(conn, load, tmp_path, number):
    fields = ["order", "record", "message_id", "time", "created", "dose", "unit", "completion"]
    files = {f"hl7/{f}.hl7": (hl7(**{f: number}), RECEIVED) for f in [*fields, "action"]}
    files["hl7/pid.hl7"] = (hl7(pid=f"{number}^^^RC"), RECEIVED)
    files["hl7/code.hl7"] = (hl7(drug=f"{number}^{number}^SUKL"), RECEIVED)
    files["hl7/broken.hl7"] = (number.encode(), RECEIVED)
    report = load(files)
    assert report.imported == len(files)

    dump = "\n".join(conn.iterdump())
    assert BIRTH_NUMBER not in squeezed(dump)
    assert BIRTH_NUMBER not in squeezed(repr(report))
    for file in tmp_path.glob("test.db*"):  # also what SQL does not show
        raw = file.read_bytes()
        assert number.encode() not in raw and BIRTH_NUMBER.encode() not in raw
    # the patient is still recognised
    patients = {row["patient_id"] for row in rows(conn)}
    assert patients == {patient_id(BIRTH_NUMBER, KEY)}


@pytest.mark.parametrize("number", ["0001011234", "000101/1234", "000101 / 1234"])
def test_no_readable_birth_number_after_fhir_import(conn, load, tmp_path, number):
    names = ["record", "version", "status", "updated", "time", "code", "name", "dose", "unit"]
    files = {f"fhir/{n}.json": (fhir(**{n: number}), RECEIVED) for n in names}
    files["fhir/patient.json"] = (fhir(birth_number=number), RECEIVED)
    files["fhir/note.json"] = (fhir(note=f"Pacient (rč {number}) užil s jídlem."), RECEIVED)
    files["fhir/broken.json"] = (number.encode(), RECEIVED)
    report = load(files)
    assert report.imported == len(files)

    assert BIRTH_NUMBER not in squeezed("\n".join(conn.iterdump()))
    assert BIRTH_NUMBER not in squeezed(repr(report))
    for file in tmp_path.glob("test.db*"):
        raw = file.read_bytes()
        assert number.encode() not in raw and BIRTH_NUMBER.encode() not in raw
    [note] = [row["note"] for row in rows(conn) if row["message_id"] == "fhir/note.json"]
    assert note == f"Pacient (rč {MARKER}) užil s jídlem."


@pytest.mark.parametrize("number", ["0001011234", "000101/1234", "000101 / 1234"])
def test_no_readable_birth_number_after_dasta_import(conn, load, tmp_path, number):
    names = ["export", "created", "birth_number", "hospital_id", "order", "version", "status"]
    names += ["code", "name", "dosing", "route", "start", "end", "recorded"]
    files = {f"dasta/{n}.xml": (dasta(**{n: number}), RECEIVED) for n in names}
    files["dasta/broken.xml"] = (number.encode(), RECEIVED)
    report = load(files)
    assert report.imported == len(files)

    assert BIRTH_NUMBER not in squeezed("\n".join(conn.iterdump()))
    assert BIRTH_NUMBER not in squeezed(repr(report))
    for file in tmp_path.glob("test.db*"):
        raw = file.read_bytes()
        assert number.encode() not in raw and BIRTH_NUMBER.encode() not in raw
    patients = {row["patient_id"] for row in conn.execute("SELECT patient_id FROM order_version")}
    assert patients == {patient_id(BIRTH_NUMBER, KEY)}


def test_different_ids_with_birth_numbers_stay_different(conn, load):
    load(
        {
            "hl7/1.hl7": (hl7(record="0001011234"), RECEIVED),
            "hl7/2.hl7": (hl7(record="0001011235"), RECEIVED),
            "hl7/3.hl7": (hl7(record="0001011234"), RECEIVED),
        }
    )
    first, second, third = (row["record_id"] for row in rows(conn))
    assert first == third != second


def test_arrival_time_is_the_one_in_the_manifest(conn, load):
    load({"hl7/1.hl7": (hl7(), RECEIVED)})
    [row] = conn.execute("SELECT received_at FROM message")
    assert datetime.fromisoformat(row["received_at"]) == datetime.fromisoformat(RECEIVED)
