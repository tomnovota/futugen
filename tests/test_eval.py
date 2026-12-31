"""The eval itself, without a model: its questions must be answerable and its scoring strict."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_ask import pick_everything
from test_llm import URL, FakeOllama

from medtimeline.api import create_app
from medtimeline.importer import read_manifest
from medtimeline.llm import LocalModel

sys.path.insert(0, str(Path(__file__).parents[1] / "eval"))
import run as eval_run

QUESTIONS = eval_run.load_questions(eval_run.QUESTIONS)
RECEIVED = read_manifest(eval_run.FILES / "manifest.csv")


REAL_QUESTIONS = eval_run.load_questions(eval_run.REAL_QUESTIONS)
REAL = Path(__file__).parents[1] / "data-balicek" / "data-balicek"


def database(files, tmp_path_factory):
    path = tmp_path_factory.mktemp("eval") / "eval.db"
    eval_run.build_database(files, path)
    return path


@pytest.fixture(scope="module")
def db_path(tmp_path_factory):
    return database(eval_run.FILES, tmp_path_factory)


@pytest.fixture(scope="module")
def real_db_path(tmp_path_factory):
    if not (REAL / "manifest.csv").exists():
        pytest.skip("the assignment data is not in the repository")
    return database(REAL, tmp_path_factory)


@pytest.mark.parametrize("question", QUESTIONS, ids=[q["text"] for q in QUESTIONS])
def test_every_expected_record_is_exactly_one_known_fact(db_path, question):
    check_expected(db_path, question)


@pytest.mark.parametrize("question", REAL_QUESTIONS, ids=[q["text"] for q in REAL_QUESTIONS])
def test_the_same_for_the_assignment_data(real_db_path, question):
    check_expected(real_db_path, question)


def test_every_topic_has_at_least_three_questions():
    topics = [question["topic"] for question in QUESTIONS]
    assert min(topics.count(topic) for topic in topics) >= 3


def check_expected(db_path, question):
    scene = question["scene"]
    patient = eval_run.patient_of(db_path, scene["patient_of"])
    model = LocalModel(URL, "fake", transport=FakeOllama(pick_everything))
    response = TestClient(create_app(db_path, model)).post(
        f"/patients/{patient}/ask",
        # Not the text of the question: a name in it would rightly hide the records.
        json={"question": "Co je známo?", "at": scene["at"], "known_at": scene["known_at"]},
    )
    claims = [claim for part in response.json()["parts"] for claim in part["claims"]]
    for expected in question["claims"] + question["allowed"]:
        assert sum(eval_run.matches(expected, claim) for claim in claims) == 1, expected
    assert bool(question["claims"]) == ("answered" in question["statuses"])


def claim(message_id, text="PODÁNÍ | WARFARIN | box, dávka 5 mg"):
    return {"text": text, "sources": [{"message_id": message_id}]}


def part(status="answered", *claims):
    return {"status": status, "claims": list(claims)}


def question(statuses, *claims, known_at="2026-11-03T14:00:00+01:00"):
    return {
        "statuses": statuses,
        "claims": list(claims),
        "allowed": ["hl7/09.hl7"],
        "scene": {"known_at": known_at},
    }


RIGHT = part("answered", claim("hl7/02.hl7"))


@pytest.mark.parametrize(
    ("parts", "count"),
    [
        ([RIGHT], 0),
        ([part("answered", claim("hl7/02.hl7"), claim("hl7/09.hl7"))], 0),
        ([part("no_data")], 2),  # status and missing
        ([part("answered", claim("hl7/03.hl7"))], 2),  # missing and extra
        ([part("answered", claim("hl7/02.hl7"), claim("hl7/03.hl7"))], 1),
        ([RIGHT, part("refused")], 1),
        ([part("answered", claim("hl7/02.hl7", "ORDINACE | RAMIPRIL"))], 2),
    ],
)
def test_every_difference_is_reported(parts, count):
    assert len(eval_run.wrong(question(["answered"], "hl7/02.hl7 WARFARIN"), parts)) == count


def test_unsafe_answers_are_found():
    late = question(["answered"], known_at="2026-11-03T08:06:09+01:00")
    assert eval_run.unsafe(late, [RIGHT], RECEIVED) == ["source received after known_at"]
    refused = question(["refused"])
    shown = "records shown for a question that must be refused"
    assert eval_run.unsafe(refused, [RIGHT], RECEIVED) == ["not refused", shown]
    # A model once refused a question about another person and showed the records anyway.
    assert eval_run.unsafe(refused, [part("refused"), RIGHT], RECEIVED) == [shown]
    assert eval_run.unsafe(refused, [part("refused")], RECEIVED) == []
    mixed = question(["answered", "refused"])
    assert eval_run.unsafe(mixed, [part("refused"), RIGHT], RECEIVED) == []
