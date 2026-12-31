"""The medication endpoint, tested through the real importer and a real database file."""

import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st
from test_identity import written
from test_importer import BIRTH_NUMBER, KEY, dasta, fhir, hl7, squeezed, write
from test_timeline import (
    BOX,
    FILES,
    NURSE,
    OTHER,
    OTHER_NUMBER,
    PATIENT,
    build,
    known_times,
    message_ids,
    query_times,
)

from medtimeline import api, identity
from medtimeline.db import open_db
from medtimeline.importer import import_data

AT = "2026-10-24T12:00:00+02:00"
STRANGER = "0" * 64


def client(db_path):
    return TestClient(api.create_app(db_path), follow_redirects=False)


@pytest.fixture
def get(tmp_path):
    """Import files, given as path -> (content, arrival time), and call the endpoint."""
    conn = open_db(tmp_path / "test.db")

    def get(files=None, patient=PATIENT, **params):
        if files:
            write(tmp_path / "data", files)
            import_data(conn, tmp_path / "data", KEY)
        return client(tmp_path / "test.db").get(f"/patients/{patient}/medications", params=params)

    yield get
    conn.close()


@pytest.fixture
def clock(monkeypatch):
    def set_clock(text):
        monkeypatch.setattr(api, "current_time", lambda: datetime.fromisoformat(text))

    return set_clock


def administered(response):
    assert response.status_code == 200
    return [message_ids(item) for item in response.json()["administrations"]]


# known_at


def test_known_at_hides_a_later_message(get):
    files = {"hl7/1.hl7": BOX, "fhir/1.json": NURSE}  # received 08:12:30 and 09:40:02
    assert administered(get(files, at=AT, known_at="2026-10-24T08:12:29+02:00")) == []
    before = get(at=AT, known_at="2026-10-24T09:40:01+02:00")
    assert administered(before) == [{"hl7/1.hl7"}]
    assert "fhir" not in before.text
    after = get(at=AT, known_at="2026-10-24T09:40:02+02:00")
    assert administered(after) == [{"hl7/1.hl7", "fhir/1.json"}]


@settings(max_examples=40, deadline=None)
@given(query_times, known_times, st.sampled_from([PATIENT, OTHER, STRANGER]))
def test_response_equals_a_world_where_later_messages_do_not_exist(at, known_at, patient):
    past = {
        path: file for path, file in FILES.items() if datetime.fromisoformat(file[1]) <= known_at
    }
    params = {"at": at.isoformat(), "known_at": known_at.isoformat()}
    with tempfile.TemporaryDirectory() as everything, tempfile.TemporaryDirectory() as only_past:
        build(everything, FILES, [list(FILES)]).close()
        build(only_past, past, [list(past)]).close()
        full, cut = (
            client(Path(folder) / "test.db").get(f"/patients/{patient}/medications", params=params)
            for folder in (everything, only_past)
        )
    assert full.status_code == 200
    assert full.text == cut.text


def test_default_known_at_is_now(get, clock):
    clock("2026-10-24T08:12:29+02:00")
    assert administered(get({"hl7/1.hl7": BOX}, at=AT)) == []
    clock("2026-10-24T08:12:30+02:00")
    response = get(at=AT)
    assert administered(response) == [{"hl7/1.hl7"}]
    assert response.json()["known_at"] == "2026-10-24T06:12:30.000000Z"


def test_known_at_in_the_future_is_rejected_but_at_is_not(get, clock):
    clock("2026-10-24T08:00:00+02:00")
    assert get(at=AT, known_at="2026-10-24T08:00:00+02:00").status_code == 200
    assert get(at=AT, known_at="2026-10-24T08:00:01+02:00").status_code == 422


@pytest.mark.parametrize(
    "query",
    [
        f"at={quote(AT)}&knownat=2026-10-24T08:00:00Z",
        f"at={quote(AT)}&known_at=2026-10-24T08:00:00Z&known_at=2026-10-25T08:00:00Z",
        f"at={quote(AT)}&known_at=",
        "known_at=2026-10-24T08:00:00Z",
    ],
)
def test_unclear_parameters_do_not_fall_back_to_now(get, tmp_path, query):
    assert get(at=AT).status_code == 200
    url = f"/patients/{PATIENT}/medications?{query}"
    assert client(tmp_path / "test.db").get(url).status_code == 422


# Times


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-10-24T14:00:00Z", "2026-10-24T14:00:00"),
        ("2026-10-24T14:00:00+02:00", "2026-10-24T12:00:00"),
        ("2026-10-24T14:00:00 02:00", "2026-10-24T12:00:00"),  # + not encoded in the URL
        ("2026-10-24T14:00:00-05:00", "2026-10-24T19:00:00"),
        # without an offset: Prague, summer and winter time
        ("2026-10-24T14:00:00", "2026-10-24T12:00:00"),
        ("2026-10-24 14:00", "2026-10-24T12:00:00"),
        ("2026-10-26T14:00:00", "2026-10-26T13:00:00"),
        # the repeated hour is clear with an offset
        ("2026-10-25T02:30:00+02:00", "2026-10-25T00:30:00"),
        ("2026-10-25T02:30:00+01:00", "2026-10-25T01:30:00"),
    ],
)
def test_time_is_understood(get, text, expected):
    response = get(at=text, known_at=text)
    assert response.status_code == 200
    assert response.json()["at"] == response.json()["known_at"] == expected + ".000000Z"


@pytest.mark.parametrize("name", ["at", "known_at"])
@pytest.mark.parametrize(
    "text",
    [
        "",
        "yesterday",
        "2026-10-23",
        "20261023",
        "1792843200",
        "0001011234",
        "2026-13-24T14:00:00",
        "2026-10-25T02:30:00",  # happened twice in Prague
        "2026-03-29T02:30:00",  # skipped in Prague
        "0001-01-01T00:00:00",
        "0001-01-01T12:00:00Z",
        "9999-12-31T23:59:59-02:00",
    ],
)
def test_unclear_time_is_rejected_without_repeating_it(get, name, text):
    response = get(**({"at": AT, "known_at": AT} | {name: text}))
    assert response.status_code == 422
    assert response.json()["detail"].startswith(f"{name}: ")
    assert not text or text not in response.text


# Unknown patient


def test_patient_who_arrives_later_looks_like_one_who_never_existed(get):
    files = {
        "hl7/1.hl7": BOX,
        "hl7/2.hl7": (b"broken", "2026-10-24T08:00:00+02:00"),
        "fhir/1.json": (fhir(birth_number=OTHER_NUMBER), "2026-10-24T11:00:00+02:00"),
    }
    early = "2026-10-24T10:00:00+02:00"
    later = get(files, patient=OTHER, at=AT, known_at=early)
    never = get(patient=STRANGER, at=AT, known_at=early)
    assert later.status_code == never.status_code == 200
    assert later.json() | {"patient_id": STRANGER} == never.json()
    assert never.json()["patient_known"] is False
    assert [w["message_id"] for w in never.json()["warnings"]] == ["hl7/2.hl7"]
    assert get(patient=OTHER, at=AT, known_at=AT).json()["patient_known"] is True


def test_patient_known_only_from_an_order(get):
    files = {"dasta/1.xml": (dasta(), "2026-10-24T09:30:00+02:00")}
    assert get(files, at=AT, known_at=AT).json()["patient_known"] is True


# Birth number


@pytest.mark.parametrize("number", ["0001011234", "000101/1234", "000101 / 1234"])
def test_no_readable_birth_number_from_the_data(get, number):
    files = {
        "fhir/1.json": (fhir(note=f"Pacient (rč {number}) užil.", birth_number=number), NURSE[1]),
        "fhir/2.json": (fhir(record=number, name=number, unit=number), NURSE[1]),
        "hl7/1.hl7": (hl7(pid=f"{number}^^^RC", order=number), BOX[1]),
        "hl7/2.hl7": (hl7(pid=f"{number}^^^XX", record=number, dose=number), BOX[1]),
        "hl7/3.hl7": (number.encode(), BOX[1]),
        "dasta/1.xml": (dasta(hospital_id=number, dosing=number, route=number), NURSE[1]),
    }
    response = get(files, at=AT, known_at=AT)
    assert response.json()["orders"] and response.json()["administrations"]
    assert response.json()["warnings"]
    assert "užil" in response.text
    assert BIRTH_NUMBER not in squeezed(response.text)


@pytest.fixture(scope="module")
def empty_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("api") / "test.db"
    open_db(path).close()
    return path


@settings(max_examples=100, deadline=None)
@given(
    written(),
    st.sampled_from(
        [
            "/patients/{}/medications?at=2026-10-24T14:00:00Z",
            "/patients/{}/medications",
            "/patients/{}/medications/?at=2026-10-24T14:00:00Z",
            f"/patients/{PATIENT}/medications?at={{}}",
            f"/patients/{PATIENT}/medications?at=2026-10-24T14:00:00Z&known_at={{}}",
            f"/patients/{PATIENT}/medications?at=2026-10-24T14:00:00Z&{{}}=1",
            "/{}",
        ]
    ),
    st.booleans(),
)
def test_birth_number_in_a_request_is_not_repeated(empty_db, case, url, encode_slash):
    digits, text = case
    response = client(empty_db).get(url.format(quote(text, safe="" if encode_slash else "/")))
    assert response.status_code in (404, 422)
    assert digits not in squeezed(response.text)
    assert digits not in squeezed(repr(response.headers))


def test_server_does_not_log_requests(empty_db, monkeypatch):
    started = {}
    monkeypatch.setenv("DB_PATH", str(empty_db))
    monkeypatch.setattr(api.uvicorn, "run", lambda app, **options: started.update(options))
    assert api.main() == 0
    assert started["access_log"] is False


# Database


def test_server_does_not_start_without_a_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "missing.db"))
    monkeypatch.setattr(api.uvicorn, "run", lambda *args, **options: pytest.fail("started"))
    assert api.main() == 1
    assert "Run the import first" in capsys.readouterr().err
    assert not (tmp_path / "missing.db").exists()


# The command that prints a patient ID


def test_command_prints_the_id_the_import_uses(monkeypatch, capsys):
    monkeypatch.setenv("PATIENT_ID_KEY", KEY.decode())
    monkeypatch.setattr(identity.getpass, "getpass", lambda prompt: "000101 / 1234")
    assert identity.main() == 0
    assert capsys.readouterr().out.strip() == PATIENT


@pytest.mark.parametrize(("key", "number"), [("", BIRTH_NUMBER), ("key", BIRTH_NUMBER + "5")])
def test_command_does_not_repeat_a_rejected_number(monkeypatch, capsys, key, number):
    monkeypatch.setenv("PATIENT_ID_KEY", key)
    monkeypatch.setattr(identity.getpass, "getpass", lambda prompt: number)
    assert identity.main() == 1
    output = capsys.readouterr()
    assert output.err and number not in output.out + output.err
