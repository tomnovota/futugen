import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from medtimeline.identity import MARKER, patient_id, remove_birth_numbers

KEY = b"test key"

# Made-up numbers. Those with 9 digits belong to people born up to 1953.
digits_10 = st.from_regex(r"[0-9]{10}", fullmatch=True)
digits_9 = st.from_regex(r"[0-5][0-9]{8}", fullmatch=True)
birth_numbers = digits_10 | digits_9
separators = st.sampled_from(["", "/", " / ", "/ ", " /", "\u00a0/\u00a0"])
words = st.text(alphabet="abcčdeřžABC ,;()", max_size=20)


@st.composite
def written(draw, numbers=birth_numbers):
    """A birth number and one of the ways to write it."""
    digits = draw(numbers)
    return digits, digits[:6] + draw(separators) + digits[6:]


@given(written())
def test_every_way_of_writing_gives_the_same_patient(case):
    digits, text = case
    assert patient_id(text, KEY) == patient_id(digits, KEY)


@given(birth_numbers, birth_numbers)
def test_different_birth_numbers_give_different_patients(a, b):
    assert (patient_id(a, KEY) == patient_id(b, KEY)) == (a == b)


def test_patient_id_depends_on_the_key():
    assert patient_id("0001011234", KEY) != patient_id("0001011234", b"another key")


def test_empty_key_is_rejected():
    with pytest.raises(ValueError):
        patient_id("0001011234", b"")


@pytest.mark.parametrize("bad", ["", "lůžko 4", "00010112", "00010112345", "000101/123X"])
def test_malformed_birth_number_is_rejected_without_repeating_it(bad):
    with pytest.raises(ValueError) as error:
        patient_id(bad, KEY)
    assert not re.search(r"\d{3}", str(error.value))


@given(words, written(), words)
def test_birth_number_is_removed_from_any_text(before, case, after):
    _, text = case
    cleaned = remove_birth_numbers(before + text + after)
    assert cleaned == before + MARKER + after


@given(st.lists(written(), min_size=2, max_size=4))
def test_several_birth_numbers_are_all_removed(cases):
    cleaned = remove_birth_numbers(", ".join(text for _, text in cases))
    assert cleaned == ", ".join([MARKER] * len(cases))


@given(words, written(), words)
def test_cleaning_twice_changes_nothing_more(before, case, after):
    once = remove_birth_numbers(before + case[1] + after)
    assert remove_birth_numbers(once) == once


@pytest.mark.parametrize("label", ["rč ", "r.č. ", "RČ: ", "RC", "r. č. ", "rodné číslo "])
@pytest.mark.parametrize("number", ["780101123", "780101/1234", "7801011234"])
def test_labelled_number_is_removed_even_if_it_looks_like_a_phone(label, number):
    assert remove_birth_numbers(f"Pacient ({label}{number})") == f"Pacient ({label}{MARKER})"


@pytest.mark.parametrize(
    "text",
    [
        "Kontakt na dceru 604 123 456.",
        "Kontakt na dceru 604123456.",
        "Kontakt +420604123456, +420 777123456",
        "Podáno 2026-10-24 v 08:05, dávka 2.5 mg",
        "Podáno 24.10.2026 v 08:05",
        "Dostal 24. 10. 2026 500 mg amoxicilinu?",
        "Dostal 24.10.26 500 mg amoxicilinu?",
        "Podáno 24.10.26 1000 ml",
        "SÚKL 0094114, ORD-771, BOX-41004",
        "Užito po snídani.",
        "",
    ],
)
def test_other_text_stays_as_written(text):
    assert remove_birth_numbers(text) == text
