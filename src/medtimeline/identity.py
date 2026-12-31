"""Birth number protection: derive a patient ID and clean free text.

Run as a command, it asks for a birth number and prints the patient ID for the API.
"""

import getpass
import hashlib
import hmac
import os
import re
import sys

MARKER = "[rodné číslo odstraněno]"

# An optional label (rč, r.č., RC, rodné číslo), then 6 digits and 3 or 4 more, with or without
# a slash between them. The slash can have spaces around it, as in the nurses' app.
# The number must not be a part of a longer run of digits.
BIRTH_NUMBER = re.compile(
    r"(?P<label>\b(?:r\.?\s*[čc]\.?|rodn\w+\s+[čc][íi]sl\w+)\s*:?\s*)?"
    r"(?<!\d)(?P<number>\d{6}(?:\s*/\s*)?\d{3,4})(?!\d)",
    re.IGNORECASE,
)

# Birth numbers with 9 digits end with people born in 1953, so they never start with 6 or 7.
# Czech mobile numbers do.
MOBILE_PHONE = re.compile(r"[67]\d{8}")


def patient_id(birth_number: str, key: bytes) -> str:
    """Return the same ID for every way of writing one birth number."""
    if not key:
        raise ValueError("patient ID key is empty")
    digits = re.sub(r"[\s/]", "", birth_number)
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


def main() -> int:
    # Hidden input, not an argument: arguments stay in the shell history.
    birth_number = getpass.getpass("Birth number (hidden): ")
    try:
        print(patient_id(birth_number, os.environ.get("PATIENT_ID_KEY", "").encode()))
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
