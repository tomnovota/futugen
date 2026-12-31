"""Local hospital time, which has no zone in the HL7 messages and may have none in a query."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

HOSPITAL_ZONE = ZoneInfo("Europe/Prague")


def utc_readings(moment: datetime) -> list[datetime]:
    """Return every UTC time that a local time without a zone can mean, earliest first.

    Two when clocks go back, none when they go forward, otherwise one. Raises OverflowError
    at the very edge of the calendar.
    """
    # Converting to UTC and back leaves only the readings that really exist.
    readings = {moment.replace(tzinfo=HOSPITAL_ZONE, fold=f).astimezone(UTC) for f in (0, 1)}
    return sorted(
        utc
        for utc in readings
        if utc.astimezone(HOSPITAL_ZONE).replace(tzinfo=None, fold=0) == moment
    )
