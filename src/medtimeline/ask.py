"""Answer a question from the facts of one patient.

The model splits the question into parts, says what kind each part is and picks fact numbers.
For a question about the whole medication or about all orders, code takes all of them.
Code checks the reply and writes the answer from the facts. The only words of the model that
can reach the user are the label of a part, and only if they are the user's own words.
"""

import logging
import re
import time
from pathlib import Path

from medtimeline.facts import Fact, build_facts, context, prague_time
from medtimeline.identity import remove_birth_numbers
from medtimeline.llm import InvalidReply, LocalModel, Reply

log = logging.getLogger(__name__)

MAX_PARTS = 6
PART_KINDS = ("overview", "all_orders", "facts", "judgement", "other_patient")
SEEDS = (0, 1)  # one more attempt after an invalid reply

# The facts of the patient are added after it.
INSTRUCTIONS = Path(__file__).with_name("ask_prompt.md").read_text(encoding="utf-8")

# A title and a word with a capital letter: "paní Dvořáková", "p. Říha". A name without a title
# is left to the model, because it looks the same as the name of a drug.
NAMED_PERSON = re.compile(
    r"\b(?i:pan|pana|panu|pane|panem|paní|slečna|slečny|slečně|slečnu|slečnou|p\.)"
    r"\s+[A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ]"
)

KINDS = {
    "orders": "ordinace",
    "administrations": "podání",
    "not_given": "stornované nebo nedokončené záznamy",
    "undated": "podání bez času",
}
REFUSED = "Služba neposkytuje klinický úsudek, jen údaje ze záznamů."
OTHER_PATIENT = (
    "Odpověď se týká jen pacienta z adresy požadavku. Na jiného se zeptejte pod jeho ID."
)
NUMBER_REMOVED = (
    "Rodné číslo bylo z otázky odstraněno. Odpověď se týká pacienta z adresy požadavku."
)


def answer(result: dict, question: str, model: LocalModel) -> dict:
    """Answer from the result of medications(). Raises a ModelError if the model fails."""
    started = time.perf_counter()
    cleaned = remove_birth_numbers(question)
    facts = build_facts(result)
    tokens = None
    if facts:
        parts, tokens = _select(result, facts, cleaned, model)
    else:
        parts = [{"text": cleaned, "kind": "facts", "facts": []}]
    parts = _guard_names(parts, cleaned)
    answered = [_part(number, part, facts, cleaned, result) for number, part in enumerate(parts, 1)]
    # Never the question or a fact: they are health data.
    log.info(
        "ask: statuses=%s facts=%d selected=%d model=%s prompt_tokens=%s seconds=%.1f",
        ",".join(part["status"] for part in answered),
        len(facts),
        sum(len(part["claims"]) for part in answered),
        model.name,
        tokens,
        time.perf_counter() - started,
    )
    return {
        "patient_id": result["patient_id"],
        "patient_known": result["patient_known"],
        "at": result["at"],
        "known_at": result["known_at"],
        "orders_as_of": result["orders_as_of"],
        "basis": _basis(result),
        "notices": [NUMBER_REMOVED] if cleaned != question else [],
        "parts": answered,
        "warnings": result["warnings"],
    }


def _basis(result: dict) -> str:
    """Said in every answer, so that it does not depend on the model noticing a name."""
    return (
        "Záznamy patří pacientovi z adresy požadavku, jména pacientů služba nezná."
        f" Odpověď vychází jen z toho, co systém věděl {prague_time(result['known_at'])}."
    )


def _select(
    result: dict, facts: list[Fact], question: str, model: LocalModel
) -> tuple[list[dict], int | None]:
    system = f"{INSTRUCTIONS}\n{context(result, facts)}"
    ids = [fact.id for fact in facts]
    for seed in SEEDS:
        try:
            reply = model.ask(system, question, _schema(ids), seed)
            return _checked(reply, set(ids)), reply.prompt_tokens
        except InvalidReply as error:
            log.warning("ask: invalid reply, seed=%d: %s", seed, error)
            last = error
    raise last


def _schema(ids: list[str]) -> dict:
    part = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "kind": {"type": "string", "enum": list(PART_KINDS)},
            # Without a limit a model can repeat one number until it runs out of tokens.
            "facts": {
                "type": "array",
                "items": {"type": "string", "enum": ids},
                "maxItems": len(ids),
            },
        },
        "required": ["text", "kind", "facts"],
    }
    parts = {"type": "array", "items": part, "minItems": 1, "maxItems": MAX_PARTS}
    return {"type": "object", "properties": {"parts": parts}, "required": ["parts"]}


def _checked(reply: Reply, ids: set[str]) -> list[dict]:
    """Return the parts. One unknown number makes the reply invalid: dropping it would hide
    that something is missing."""
    try:
        parts = reply.content["parts"]
        valid = bool(parts) and all(
            isinstance(part["text"], str)
            and part["kind"] in PART_KINDS
            and isinstance(part["facts"], list)
            and set(part["facts"]) <= ids
            for part in parts
        )
    except (KeyError, TypeError):
        valid = False
    if not valid:
        raise InvalidReply("the reply of the model does not follow the schema")
    return parts


def _guard_names(parts: list[dict], question: str) -> list[dict]:
    """Give no records to a part about a named person, whatever the model said.

    The service stores no names, so it cannot tell whether that is the patient in the URL.
    """
    if not NAMED_PERSON.search(question):
        return parts
    named = [
        part["kind"] == "other_patient" or bool(NAMED_PERSON.search(part["text"])) for part in parts
    ]
    if not any(named):  # the model left the name out, so any part may be about that person
        named = [True] * len(parts)
    return [
        part | {"kind": "other_patient"} if is_named and part["kind"] != "judgement" else part
        for part, is_named in zip(parts, named, strict=True)
    ]


def _part(number: int, part: dict, facts: list[Fact], question: str, result: dict) -> dict:
    if part["kind"] == "overview":
        picked = facts  # the main question must not depend on the model listing everything
    elif part["kind"] == "all_orders":
        picked = [fact for fact in facts if fact.kind == "orders"]
    elif part["kind"] == "facts":
        picked = [fact for fact in facts if fact.id in part["facts"]]  # in order, each once
    else:
        picked = []
    if part["kind"] == "judgement":
        status, message = "refused", REFUSED
    elif part["kind"] == "other_patient":
        status, message = "other_patient", OTHER_PATIENT
    elif picked:
        status, message = "answered", _summary(picked, facts)
    else:
        status, message = "no_data", _no_data(result)
    own_words = _is_from(part["text"], question)
    return {
        "question": part["text"] if own_words else f"Část {number}",
        "status": status,
        "message": message,
        "claims": [_claim(fact) for fact in picked],
        "not_selected": [_claim(fact) for fact in facts if _is_left_out(fact, picked)],
    }


def _is_from(text: str, question: str) -> bool:
    """Whether the text has only words of the question, in the same order."""
    words = re.findall(r"\w+", text.casefold())
    rest = iter(re.findall(r"\w+", question.casefold()))
    return bool(words) and all(word in rest for word in words)  # "in" moves rest forward


def _summary(picked: list[Fact], facts: list[Fact]) -> str:
    """Counts out of all known records, so that the user sees what is not shown.

    Never "given 2 times": the model may have left a record out.
    """
    kinds, known = [fact.kind for fact in picked], [fact.kind for fact in facts]
    counts = [
        f"{name} {kinds.count(kind)} z {known.count(kind)}"
        for kind, name in KINDS.items()
        if kind in known
    ]
    text = f"Zobrazeno ze známých záznamů: {', '.join(counts)}."
    if set(kinds) == {"orders"}:
        text += " Ordinace neznamená, že byl lék podán."
    return text


def _no_data(result: dict) -> str:
    text = (
        f"V tom, co systém věděl {prague_time(result['known_at'])}, se odpověď nenašla."
        f" Podání se hledala za 24 hodin před časem {prague_time(result['at'])}."
    )
    if result["orders_as_of"] is None:
        text += " Žádný export ordinací do té doby nedorazil."
    return text


def _is_left_out(fact: Fact, picked: list[Fact]) -> bool:
    """A record of the same kind and drug as a picked one, but not picked."""
    return fact not in picked and any(
        fact.kind == other.kind and _codes(fact) & _codes(other) for other in picked
    )


def _codes(fact: Fact) -> set[str]:
    return {report["sukl_code"] for report in fact.item["reports"] if report["sukl_code"]}


def _claim(fact: Fact) -> dict:
    reports = fact.item["reports"]
    return {
        "kind": fact.kind,
        "text": fact.text,
        "conflicts": fact.item["conflicts"],
        "sources": [source for report in reports for source in report["sources"]],
        # Quoted as written by the nurse and not verified. The model never sees it.
        "notes": [
            {
                "quote": report["note"],
                "message_ids": [source["message_id"] for source in report["sources"]],
            }
            for report in reports
            if report.get("note")
        ],
    }
