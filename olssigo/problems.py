"""`Problem`: one thing a read found wrong, as values — what (`kind`), about what (`area`, `field`), the scan's value
and this read's (`before`, `now`), which unit (`unit`) and the sentence for people (`text`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from olssigo.constants import Area, ProblemKind

__all__ = ["Problem"]


@dataclass(frozen=True)
class Problem:
    """One problem of a read. `kind` is None for the problem of a whole-page verdict (`gone` · `unavailable` ·
    `moved` · `needs_browser` · `no_map`) — the verdict says it. `before` · `now` mean what the kind says (the
    README's table); None when unknown. `str(problem)` is `text`."""
    kind: Optional[ProblemKind]
    area: Area
    text: str
    field: Optional[str] = None
    before: Optional[float] = None
    now: Optional[float] = None
    unit: Optional[str] = None

    def __str__(self) -> str:
        return self.text

    def to_dict(self) -> Dict[str, Any]:
        return {"kind": None if self.kind is None else self.kind.value, "area": self.area.value, "field": self.field,
                "before": self.before, "now": self.now, "unit": self.unit, "text": self.text}

    @classmethod
    def of(cls, value: Any) -> "Problem":
        """A `Problem` from its `to_dict()` form; a bare sentence (an older SDK's JSON) is a whole-page problem."""
        if isinstance(value, Problem):
            return value
        if isinstance(value, str):
            return cls(None, Area.RESPONSE, value)
        if not isinstance(value, Mapping):
            raise TypeError(f"a problem is a dict or a sentence, not {type(value).__name__}")
        kind = value.get("kind")
        return cls(ProblemKind(kind) if kind else None, Area(value.get("area") or Area.RESPONSE.value),
                   str(value.get("text") or ""), value.get("field"), value.get("before"), value.get("now"),
                   value.get("unit"))
