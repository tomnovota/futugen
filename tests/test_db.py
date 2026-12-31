import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from medtimeline.db import open_db, to_utc_text

T1 = "2026-10-24T06:00:00.000000Z"
T2 = "2026-10-25T06:00:00.000000Z"

aware_times = st.datetimes(
    min_value=datetime(1900, 1, 1),
    max_value=datetime(2100, 1, 1),
    timezones=st.integers(-14 * 60, 14 * 60).map(lambda m: timezone(timedelta(minutes=m))),
)


@pytest.fixture
def conn(tmp_path):
    conn = open_db(tmp_path / "test.db")
    yield conn
    conn.close()


def insert(conn, table, **values):
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", list(values.values()))


def add_message(conn, message_id, **values):
    row = {"source": "test", "received_at": T1, "content_hmac": "x"} | values
    insert(conn, "message", message_id=message_id, **row)


def add_order(conn, message_id, **values):
    row = {
        "item_no": 1,
        "order_id": "O1",
        "version_no": 1,
        "state": "active",
        "status_raw": "a",
    } | values
    insert(conn, "order_version", message_id=message_id, **row)


def add_administration(conn, message_id, **values):
    row = {"item_no": 1, "record_id": "R1", "state": "given", "status_raw": "a"} | values
    insert(conn, "administration_version", message_id=message_id, **row)


@given(aware_times, aware_times)
def test_text_order_is_time_order(a, b):
    assert (to_utc_text(a) < to_utc_text(b)) == (a < b)
    assert (to_utc_text(a) == to_utc_text(b)) == (a == b)


@given(aware_times)
def test_text_keeps_the_exact_moment(moment):
    assert datetime.fromisoformat(to_utc_text(moment)) == moment


def test_both_half_past_two_on_the_clock_change_stay_different():
    summer = datetime.fromisoformat("2026-10-25T02:30:00+02:00")
    winter = datetime.fromisoformat("2026-10-25T02:30:00+01:00")
    assert to_utc_text(summer) == "2026-10-25T00:30:00.000000Z"
    assert to_utc_text(winter) == "2026-10-25T01:30:00.000000Z"


def test_time_without_zone_is_rejected():
    with pytest.raises(ValueError):
        to_utc_text(datetime(2026, 10, 25, 2, 30))


def test_reopening_keeps_the_data(tmp_path):
    path = tmp_path / "test.db"
    first = open_db(path)
    add_message(first, "a")
    first.commit()
    first.close()

    second = open_db(path)
    ids = [row["message_id"] for row in second.execute("SELECT message_id FROM message")]
    second.close()
    assert ids == ["a"]


def test_same_order_version_can_be_reported_with_a_different_state(conn):
    add_message(conn, "export-1", received_at=T1)
    add_message(conn, "export-2", received_at=T2)
    add_order(conn, "export-1", version_no=1, state="active")
    add_order(conn, "export-2", version_no=1, state="ended")

    rows = conn.execute("SELECT state FROM order_version ORDER BY message_id")
    assert [row["state"] for row in rows] == ["active", "ended"]


def test_one_message_can_hold_several_administrations(conn):
    add_message(conn, "a")
    add_administration(conn, "a", item_no=1, record_id="R1")
    add_administration(conn, "a", item_no=2, record_id="R2")
    assert conn.execute("SELECT count(*) FROM administration_version").fetchone()[0] == 2


def test_one_message_can_list_the_same_order_twice(conn):
    add_message(conn, "a")
    add_order(conn, "a", item_no=1, version_no=1)
    add_order(conn, "a", item_no=2, version_no=2)
    assert conn.execute("SELECT count(*) FROM order_version").fetchone()[0] == 2


def test_end_of_an_order_cannot_be_both_known_and_unknown(conn):
    add_message(conn, "a")
    with pytest.raises(sqlite3.IntegrityError):
        add_order(conn, "a", valid_to=T1, valid_to_unknown=1)


def test_administration_is_stored_before_its_order_and_without_a_patient(conn):
    add_message(conn, "a")
    add_administration(conn, "a", order_id="not-here-yet", patient_id=None)
    row = conn.execute("SELECT order_id, patient_id FROM administration_version").fetchone()
    assert tuple(row) == ("not-here-yet", None)


def test_same_message_cannot_be_stored_twice(conn):
    add_message(conn, "a")
    with pytest.raises(sqlite3.IntegrityError):
        add_message(conn, "a")


@pytest.mark.parametrize("add", [add_order, add_administration])
def test_every_fact_needs_a_stored_message(conn, add):
    with pytest.raises(sqlite3.IntegrityError):
        add(conn, "missing")


@pytest.mark.parametrize("add", [add_order, add_administration])
def test_unknown_state_is_rejected(conn, add):
    add_message(conn, "a")
    with pytest.raises(sqlite3.IntegrityError):
        add(conn, "a", state="made-up")


@pytest.mark.parametrize("bad_time", ["2026-10-24T08:00:00+02:00", "2026-10-24T06:00:00Z", ""])
def test_times_in_another_format_are_rejected(conn, bad_time):
    add_message(conn, "a")
    with pytest.raises(sqlite3.IntegrityError):
        add_message(conn, "b", received_at=bad_time)
    with pytest.raises(sqlite3.IntegrityError):
        add_message(conn, "c", created_at=bad_time)
    for column in ("valid_from", "valid_to", "recorded_at"):
        with pytest.raises(sqlite3.IntegrityError):
            add_order(conn, "a", **{column: bad_time})
    with pytest.raises(sqlite3.IntegrityError):
        add_administration(conn, "a", administered_at=bad_time)
