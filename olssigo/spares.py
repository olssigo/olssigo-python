"""Choosing the spare map that reads a page when its current map is `stale` (follows the shared spares rule table)."""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional


def choose_spare(spares: Iterable[Mapping[str, Any]]) -> Optional[str]:
    """The `map_id` of the newest spare whose verdict is `ok` (ties: the larger `map_id`), or None."""
    fits = [s for s in spares if s.get("verdict") == "ok"]
    if not fits:
        return None
    return max(fits, key=lambda s: (s.get("extracted_at") or "", s.get("map_id") or ""))["map_id"]
