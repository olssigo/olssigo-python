"""`Thresholds`: the verdict's thresholds, as one object (`Olssigo(thresholds=…)` · `PageOptions` · `read`)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any, Dict

from olssigo import settings

__all__ = ["Thresholds"]

_TABLE = settings.REISSUE_THRESHOLDS


@dataclass(frozen=True)
class Thresholds:
    """The verdict's thresholds; give only the ones to change, e.g. `Thresholds(field_drop=0.7)`. The defaults are
    the shared rule table's (`settings.REISSUE_THRESHOLDS`) — other values can give another verdict than the browser
    extension on the same page.

    - `record_ratio_low` (0–1): fewer records than this share of the scan's → `degraded`.
    - `record_ratio_high` (1 or more): the shape changed and more than this many times the records → `degraded`.
    - `field_drop` (0–1): a field empties this much more often than at scan time → `degraded`.
    - `stale_field_share` (0–1): this share of the judged fields all empty → `stale`.
    - `pager_min_pages` (a whole number, 1 or more): a pager that showed this many pages at scan time and is gone now
      → `degraded`.
    - `field_empty_min_expected` (0 or more): a list's field with no value at all, where the scan's share of records
      with a value times the records read now is at least this → `degraded`.
    - `page_shrink_ratio` (0–1): the page read (not rendered) has fewer elements than this share of the map's page at
      scan time, and the unit has a `stale` reason → `blocked` (another screen came instead of the page).
    - `rendered_shrink_ratio` (0–1): the same for a page read with `rendered=True`, against the map's rendered page.
    """
    record_ratio_low: float = _TABLE["record_ratio_low"]
    record_ratio_high: float = _TABLE["record_ratio_high"]
    field_drop: float = _TABLE["field_drop"]
    stale_field_share: float = _TABLE["stale_field_share"]
    pager_min_pages: int = int(_TABLE["pager_min_pages"])
    field_empty_min_expected: float = _TABLE["field_empty_min_expected"]
    page_shrink_ratio: float = _TABLE["page_shrink_ratio"]
    rendered_shrink_ratio: float = _TABLE["rendered_shrink_ratio"]

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"Thresholds.{f.name} is a number, not {value!r}")
        for name in ("record_ratio_low", "field_drop", "stale_field_share", "page_shrink_ratio",
                     "rendered_shrink_ratio"):
            if not 0 <= getattr(self, name) <= 1:
                raise ValueError(f"Thresholds.{name} is between 0 and 1, not {getattr(self, name)!r}")
        if self.field_empty_min_expected < 0:
            raise ValueError(f"Thresholds.field_empty_min_expected is 0 or more, not {self.field_empty_min_expected!r}")
        if self.record_ratio_high < 1:
            raise ValueError(f"Thresholds.record_ratio_high is 1 or more, not {self.record_ratio_high!r}")
        if not isinstance(self.pager_min_pages, int) or self.pager_min_pages < 1:
            raise ValueError(f"Thresholds.pager_min_pages is a whole number, 1 or more, not {self.pager_min_pages!r}")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def thresholds_of(value: Any) -> Any:
    """Validate a `thresholds=` argument: a `Thresholds` or None."""
    if value is None or isinstance(value, Thresholds):
        return value
    raise TypeError(f"thresholds is olssigo.Thresholds(...), not {type(value).__name__} — use Thresholds(...)")
