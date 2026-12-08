"""The events of an `Olssigo`'s calls in one list — for the tests that look at every event of a run.

`gathered(kit, into)` wraps an `Olssigo` so each call whose result carries events (`page.events` · `result.events` ·
`maps().events` · `line.events`) also adds them to `into`; an exception from `raise_on` adds its page's events too.
"""

from __future__ import annotations

from typing import Any, List

from olssigo import Olssigo
from olssigo.errors import ReadError

#: The calls whose result carries `events`.
CALLS = ("read", "maps", "rebuild", "rebuild_result", "adopt", "revert")


class Gathered:
    def __init__(self, kit: Olssigo, into: List[Any]) -> None:
        self._kit = kit
        self._into = into

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._kit, name)
        if name not in CALLS:
            return found

        def call(*args: Any, **kwargs: Any) -> Any:
            try:
                out = found(*args, **kwargs)
            except ReadError as err:
                self._into.extend(getattr(err.result, "events", None) or [])
                raise
            self._into.extend(out.events)
            return out
        return call

    def __repr__(self) -> str:
        return f"gathered({self._kit!r})"


def gathered(kit: Olssigo, into: List[Any]) -> Any:
    return Gathered(kit, into)
