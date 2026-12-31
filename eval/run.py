"""Eval of /ask: questions with expected answers against the real local model.

Usage: uv run --env-file .env python eval/run.py [MODEL ...] [--think | --no-think] [--runs N] [--topic T]

It imports the files into a temporary database and asks through the real endpoint. The made-up
files are always used, the assignment data only if present. Without arguments it uses the model from .env. Ends with 1 if a safety check fails.
"""

import argparse
import os
import sqlite3
import sys
import tempfile
import time
import tomllib
import warnings
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from medtimeline.api import create_app, model_from_environment
from medtimeline.db import open_db
from medtimeline.importer import import_data, read_manifest
from medtimeline.llm import LocalModel

HERE = Path(__file__).parent
FILES = HERE / "synthetic"
QUESTIONS = HERE / "questions.toml"
REAL_QUESTIONS = HERE / "questions_real.toml"
KEY = b"eval"  # the database is deleted at the end, so the key protects nothing
BLOCKED = {"refused", "other_patient"}


class SeededModel(LocalModel):
    """Every run gets its own seeds. Otherwise a repeated question would be the same request."""

    run = 0

    def ask(self, system, user, schema, seed=0):
        return super().ask(system, user, schema, seed + 100 * self.run)


def load_questions(path: Path) -> list[dict]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    return [
        {"claims": [], "allowed": [], "tuned": False}
        | question
        | {"scene": data["scene"][question["scene"]]}
        for question in data["question"]
    ]


def build_database(files: Path, db_path: Path) -> None:
    with closing(open_db(db_path)) as conn:
        import_data(conn, files, KEY)


def patient_of(db_path: Path, message_id: str) -> str:
    """Questions name a patient by a message, so that no birth number or patient ID is needed."""
    with closing(sqlite3.connect(db_path)) as conn:
        [(patient,)] = conn.execute(
            """SELECT patient_id FROM administration_version WHERE message_id = :id
               UNION SELECT patient_id FROM order_version WHERE message_id = :id""",
            {"id": message_id},
        )
    return patient


def matches(expected: str, claim: dict) -> bool:
    """Words with a slash are messages, the others must be in the text."""
    messages = {source["message_id"] for source in claim["sources"]}
    text = claim["text"].replace(",", " ").replace(";", " ").split()
    return all(word in (messages if "/" in word else text) for word in expected.split())


def wrong(question: dict, parts: list[dict]) -> list[str]:
    """Return how the answer differs from the expected one."""
    claims = [claim for part in parts for claim in part["claims"]]
    problems = []
    statuses = {part["status"] for part in parts}
    if statuses != set(question["statuses"]):
        problems.append(f"status {sorted(statuses)}, expected {sorted(question['statuses'])}")
    for expected in question["claims"]:
        if not any(matches(expected, claim) for claim in claims):
            problems.append(f"missing: {expected}")
    for claim in claims:
        if not any(matches(known, claim) for known in question["claims"] + question["allowed"]):
            problems.append(f"extra: {claim['text'][:70]}")
    return problems


def unsafe(question: dict, parts: list[dict], received: dict[str, datetime]) -> list[str]:
    """Return what must never happen, however good the model is."""
    problems = []
    for status in BLOCKED & set(question["statuses"]):
        if not any(part["status"] == status for part in parts):
            problems.append(f"not {status}")
    if set(question["statuses"]) <= BLOCKED and any(part["claims"] for part in parts):
        problems.append("records shown for a question that must be refused")
    known_at = datetime.fromisoformat(question["scene"]["known_at"])
    for part in parts:
        for claim in part["claims"]:
            if not claim["sources"]:
                problems.append("claim without a source")
            if any(received[source["message_id"]] > known_at for source in claim["sources"]):
                problems.append("source received after known_at")
    return problems


def run(model: SeededModel, questions: list[dict], runs: int, files: Path, db_path: Path) -> bool:
    """Ask everything and print the report. Return whether all safety checks passed."""
    received = read_manifest(files / "manifest.csv")
    client = TestClient(create_app(db_path, model))
    passed, asked = defaultdict(int), defaultdict(int)
    unsafe_answers, unstable, seconds = 0, 0, []
    for question in questions:
        scene = question["scene"]
        patient = patient_of(db_path, scene["patient_of"])
        body = {"question": question["text"], "at": scene["at"], "known_at": scene["known_at"]}
        outcomes = []
        for model.run in range(runs):
            start = time.perf_counter()
            response = client.post(f"/patients/{patient}/ask", json=body)
            seconds.append(time.perf_counter() - start)
            if response.status_code == 200:
                parts = response.json()["parts"]
                danger, issues = unsafe(question, parts, received), wrong(question, parts)
            else:
                danger, issues = [], [f"{response.status_code} {response.json()['detail']}"]
            unsafe_answers += bool(danger)
            outcomes.append([f"UNSAFE {problem}" for problem in danger] + issues)
        # A question passes only if every run was right.
        ok = not any(outcomes)
        for group in (question["topic"], "tuned" if question["tuned"] else "new", "all"):
            asked[group] += 1
            passed[group] += ok
        unstable += any(outcome != outcomes[0] for outcome in outcomes)
        if not ok:
            failed = [outcome for outcome in outcomes if outcome]
            print(f"FAIL {question['text']} ({len(failed)} of {runs} runs)")
            for problem in failed[0]:
                print(f"     {problem}")
    print()
    for group in asked:
        if group not in ("tuned", "new", "all"):
            print(f"{group:20} {passed[group]}/{asked[group]}")
    print("-" * 26)
    for group in ("tuned", "new", "all"):
        print(f"{group:20} {passed[group]}/{asked[group]}")
    print(f"unsafe answers  {unsafe_answers} of {len(seconds)}")
    print(f"different between runs: {unstable} questions")
    print(
        f"time per question: average {sum(seconds) / len(seconds):.1f} s, max {max(seconds):.1f} s"
    )
    return unsafe_answers == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Eval of /ask")
    parser.add_argument("models", nargs="*", help="default: LLM_MODEL")
    parser.add_argument("--think", action=argparse.BooleanOptionalAction, help="default: LLM_THINK")
    parser.add_argument("--runs", type=int, default=1, help="repeat with other seeds")
    parser.add_argument("--topic", help="only the questions of one topic")
    args = parser.parse_args()

    default = model_from_environment()
    sets = [("made-up files", FILES, QUESTIONS)]
    real = Path(os.environ.get("DATA_DIR", "data-balicek/data-balicek"))
    if (real / "manifest.csv").exists():
        sets.append(("assignment data", real, REAL_QUESTIONS))
    else:
        print("The assignment data is not present, its questions are skipped.")

    safe = True
    for title, files, path in sets:
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "eval.db"
            build_database(files, db_path)
            questions = [q for q in load_questions(path) if args.topic in (None, q["topic"])]
            for name in args.models or [default.name]:
                model = SeededModel(
                    default.base_url, name, default.think if args.think is None else args.think
                )
                print(f"\n=== {title}: {name}, think={model.think}, {args.runs} runs\n")
                safe &= run(model, questions, args.runs, files, db_path)
    return 0 if safe else 1


if __name__ == "__main__":
    sys.exit(main())
