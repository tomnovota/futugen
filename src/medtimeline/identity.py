"""Birth number protection: derive a patient ID and clean free text."""

import hashlib
import hmac
import re

MARKER = "[rodné číslo odstraněno]"

# Characters people write between the digits: spaces, slash, dot, hyphen, en dash.
SEPARATORS = r"[\s/.\-–]*"

# An optional label (rč, r.č., RC, rodné číslo), then YY MM DD and 3 or 4 more digits.
# The number must not be a part of a longer run of digits.
BIRTH_NUMBER = re.compile(
    r"(?P<label>\b(?:r\.?\s*[čc]\.?|rodn\w+\s+[čc][íi]sl\w+)\s*:?\s*)?"
    rf"(?<!\d)(?P<number>\d\d{SEPARATORS}\d\d{SEPARATORS}\d\d{SEPARATORS}\d{{3,4}})(?!\d)",
    re.IGNORECASE,
)

# Birth numbers with 9 digits end with people born in 1953, so they never start with 6 or 7.
# Czech mobile numbers do.
MOBILE_PHONE = re.compile(r"[67]\d{8}")


def patient_id(birth_number: str, key: bytes) -> str:
    """Return the same ID for every way of writing one birth number."""
    if not key:
        raise ValueError("patient ID key is empty")
    digits = re.sub(SEPARATORS, "", birth_number)
    if not re.fullmatch(r"[0-9]{9,10}", digits):
        raise ValueError("birth number does not have 9 or 10 digits")  # never include the value
    return hmac.new(key, digits.encode(), hashlib.sha256).hexdigest()


def remove_birth_numbers(text: str) -> str:
    """Replace everything that looks like a birth number, valid or not, with a marker."""
    return BIRTH_NUMBER.sub(_replace, text)


def protect_id(text: str, key: bytes) -> str:
    """Hide a record ID that contains a birth number, but keep different IDs different."""
    if remove_birth_numbers(text) == text:
        return text
    return "hmac-" + hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def _replace(match: re.Match) -> str:
    label = match["label"] or ""
    if not label and MOBILE_PHONE.fullmatch(match["number"]):
        return match[0]
    return label + MARKER
