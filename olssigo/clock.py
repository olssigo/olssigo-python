"""Times the SDK gives out and compares — always UTC (`…Z`)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional


def utc_now() -> datetime:
    """Now, in UTC (one place, so a test can set the clock)."""
    return datetime.now(timezone.utc)


def parse_utc(value: Any) -> Optional[datetime]:
    """An ISO-8601 time (`…Z` or with an offset) as a UTC `datetime`; None when it is not one (or has no zone)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        at = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return at.astimezone(timezone.utc) if at.tzinfo is not None else None


def utc_text(at: datetime) -> str:
    """A UTC `datetime` as ISO-8601 with milliseconds and `Z` — the server's form."""
    return at.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
