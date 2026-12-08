"""`UnitPlace`: where a unit was on its page when the page was scanned — from the map alone."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence

__all__ = ["UnitPlace", "unit_place"]

#: Decimal places of the shares.
_SHARE_DIGITS = 4


def _int(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _share(part: float, whole: Optional[float]) -> Optional[float]:
    return round(part / whole, _SHARE_DIGITS) if whole else None


@dataclass(frozen=True)
class UnitPlace:
    """Where the unit was when the page was scanned, in that window — a hint, not where it is now.

    The map maker's browser measured it once, at the window size of the scan; a responsive page lays out differently
    in another window (compare `window_width`), and the page may have changed since. Facts only — telling a main list
    from a sidebar is your code's call.

    - `x` · `y` · `width` · `height`: the rectangle around the unit's records, in document pixels — a list around all
      of its records (every box), a single record its own box. A unit whose sets are layouts the page switches between
      gets one rectangle around all of them.
    - `page_width` · `page_height`: the document's size at the scan. `window_width` · `window_height`: the scan's
      window (`page.identity.viewport`), None when the map does not say.
    - Worked out from those (None when a number is missing): `width_share` (unit width ÷ document width),
      `area_share` (unit area ÷ document area), `left_share` (left edge ÷ document width), `top_share` (top edge ÷
      document height) and `in_first_screen` (its top edge was within the first window height).
    """
    x: int
    y: int
    width: int
    height: int
    page_width: Optional[int]
    page_height: Optional[int]
    window_width: Optional[int]
    window_height: Optional[int]

    @property
    def width_share(self) -> Optional[float]:
        return _share(self.width, self.page_width)

    @property
    def area_share(self) -> Optional[float]:
        if not self.page_width or not self.page_height:
            return None
        return _share(self.width * self.height, self.page_width * self.page_height)

    @property
    def left_share(self) -> Optional[float]:
        return _share(self.x, self.page_width)

    @property
    def top_share(self) -> Optional[float]:
        return _share(self.y, self.page_height)

    @property
    def in_first_screen(self) -> Optional[bool]:
        return None if self.window_height is None else self.y < self.window_height

    def to_dict(self) -> Dict[str, Optional[int]]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height, "page_width": self.page_width,
                "page_height": self.page_height, "window_width": self.window_width,
                "window_height": self.window_height}


def unit_place(set_ids: Sequence[Any], baselines: Mapping[str, Any], viewport: Any) -> Optional[UnitPlace]:
    """The `UnitPlace` of a unit from its sets' baselines (`meta.baseline.units[<id>].place`) and the scan's window
    (`page.identity.viewport`). None when no set has a place (older maps, or records the scan could not measure)."""
    rects: List[Mapping[str, Any]] = []
    for sid in set_ids:
        base = baselines.get(sid) if isinstance(sid, str) else None
        place = base.get("place") if isinstance(base, Mapping) else None
        if isinstance(place, Mapping) and all(_int(place.get(k)) is not None for k in ("x", "y", "w", "h")):
            rects.append(place)
    if not rects:
        return None
    left = min(r["x"] for r in rects)
    top = min(r["y"] for r in rects)
    right = max(r["x"] + r["w"] for r in rects)
    bottom = max(r["y"] + r["h"] for r in rects)
    widths = [w for w in (_int(r.get("page_w")) for r in rects) if w]
    heights = [h for h in (_int(r.get("page_h")) for r in rects) if h]
    window = viewport if isinstance(viewport, Mapping) else {}
    return UnitPlace(x=left, y=top, width=right - left, height=bottom - top,
                     page_width=max(widths) if widths else None, page_height=max(heights) if heights else None,
                     window_width=_int(window.get("width")) or None, window_height=_int(window.get("height")) or None)
