"""Events: what happened during a call, returned on its result (`page.events`, `result.events`, `maps().events`)
and logged to the `olssigo` logger at or above `Olssigo(log_level=...)`. A raised read keeps them in
`err.result.events`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from olssigo.constants import EventKind

log = logging.getLogger("olssigo")

#: Every event kind (`olssigo.EventKind`).
KINDS = tuple(k.value for k in EventKind)


@dataclass(frozen=True)
class Event:
    """One event: `kind`, `page_id` and `alias` (None when not about a page or read with a map file), `map_id`,
    `reasons` (sentences for people), `unit` (a unit key, or None for the whole page) and `data` (kind-specific)."""
    kind: str
    map_id: Optional[str]
    reasons: Tuple[str, ...] = ()
    unit: Optional[str] = None
    data: Mapping[str, Any] = field(default_factory=dict)
    page_id: Optional[str] = None
    alias: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """The event as plain JSON types."""
        return {"kind": self.kind, "page_id": self.page_id, "alias": self.alias, "map_id": self.map_id,
                "unit": self.unit, "reasons": list(self.reasons), "data": _plain(self.data)}


Handler = Callable[[Event], Any]


def emit(handler: Optional[Handler], event: Event) -> None:
    """Pass `event` to `handler`, or log it as a warning when there is none (used by `olssigo.reader.read`)."""
    if handler is not None:
        handler(event)
        return
    where = " ".join(x for x in (event.map_id, event.unit) if x)
    log.warning("olssigo %s%s: %s", event.kind, f" ({where})" if where else "", "; ".join(event.reasons))


def _plain(value: Any) -> Any:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value
