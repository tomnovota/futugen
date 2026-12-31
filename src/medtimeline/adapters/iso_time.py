"""ISO 8601 times, shared by the DASTA and FHIR adapters."""

from datetime import datetime


def parse_iso_time(text: str | None) -> datetime | None:
    """Read a time with an offset. A date alone or a time without an offset is not enough."""
    try:
        moment = datetime.fromisoformat(text or "")
    except ValueError:
        return None
    return moment if moment.utcoffset() is not None else None
