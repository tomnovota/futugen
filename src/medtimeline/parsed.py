"""What an adapter returns: the content of one message, independent of its format.

Adapters do not protect birth numbers or resolve local times. The importer does both.
A datetime without a zone means hospital local time.
Problems are fixed texts and must never contain a value from the file.
"""

from dataclasses import dataclass, field
from datetime import datetime


class UnreadableMessage(Exception):
    """Nothing in the message can be used. The text must not contain values from the file."""


@dataclass
class Administration:
    item_no: int  # position in the message, from 1
    record_id: str
    version_no: int | None
    state: str  # given, retracted or other
    status_raw: str
    birth_number: str | None = field(repr=False)
    order_id: str | None
    sukl_code_raw: str | None
    drug_name: str | None
    dose_value: str | None
    dose_unit: str | None
    administered_at: datetime | None
    administered_at_raw: str | None
    note: str | None = field(default=None, repr=False)  # may still contain a birth number


@dataclass
class ParsedMessage:
    native_id: str | None = None
    created_at: datetime | None = None
    administrations: list[Administration] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
