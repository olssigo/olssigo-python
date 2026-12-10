"""`PageOptions`: one page's own settings, keyed by its Page ID or alias (`Olssigo(pages=[...])`).

A call's own argument wins, then the page's `PageOptions`, then the `Olssigo(...)` default.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Tuple

from olssigo.thresholds import Thresholds, thresholds_of

__all__ = ["PageOptions"]


@dataclass(frozen=True, eq=True)
class PageOptions:
    """One page's settings.

    - `page`: the Page ID (`pg_…`) or the alias you gave the page in the console. An alias shared by two pages
      raises `ValueError` when first used.
    - `url`: the address to fetch this page from, given back by `maps()` as `m.url`; defaults to the saved address.
    - `raise_on`, `spares`, `pagination`, `list_headers`, `thresholds`, `auto_replace`, `wait`, `rebuild_every`,
      `retry_unrepaired_every`: the `Olssigo(...)` settings, for this page only; `None` keeps the client's value
      (`rebuild_every=0` lets this page be rebuilt at any time). `pagination=False` is for a map that caught a
      wrong pager, `list_headers=False` for headers you do not want in the result.
    - `units`: read only these units of this page — `read(units=…)`, here for every read of the page (list keys, or
      `SchemaUnit`s of `olssigo.schema(m).units`). Checked against the page's map when it is read.
    - `extra`: your own values for this page (`m.options.extra`); the SDK never reads them.

    Every argument but `page` is keyword-only."""

    page: str
    url: Optional[str] = field(default=None, kw_only=True)
    raise_on: Optional[Tuple[Any, ...]] = field(default=None, kw_only=True)
    spares: Optional[bool] = field(default=None, kw_only=True)
    pagination: Optional[bool] = field(default=None, kw_only=True)
    list_headers: Optional[bool] = field(default=None, kw_only=True)
    thresholds: Optional[Thresholds] = field(default=None, kw_only=True)
    auto_replace: Any = field(default=None, kw_only=True)
    wait: Optional[float] = field(default=None, kw_only=True)
    rebuild_every: Any = field(default=None, kw_only=True)
    retry_unrepaired_every: Any = field(default=None, kw_only=True)
    units: Optional[Tuple[str, ...]] = field(default=None, kw_only=True)
    extra: Mapping[str, Any] = field(default_factory=dict, kw_only=True, hash=False)

    def __post_init__(self) -> None:
        from olssigo.client import _auto, _flag, _rebuild_every, _retry_unrepaired_every, _units, _verdicts, _wait
        if not isinstance(self.page, str):
            raise TypeError(f"page is a Page ID or an alias (text), not {type(self.page).__name__}")
        if not self.page.strip():
            raise ValueError("page is a Page ID or an alias — not empty")
        if self.page.lower().startswith(("http://", "https://")):
            raise ValueError(
                f"PageOptions points to a page — give its Page ID or alias, not an address ({self.page!r}); "
                "the address to fetch is url=")
        if self.url is not None and (not isinstance(self.url, str) or
                                     not self.url.lower().startswith(("http://", "https://"))):
            raise ValueError(f"url is an http(s) address, not {self.url!r}")
        if not isinstance(self.extra, Mapping):
            raise TypeError(f"extra is a dict of your own values, not {type(self.extra).__name__}")
        if self.raise_on is not None:
            object.__setattr__(self, "raise_on", _verdicts(self.raise_on))
        for name in ("spares", "pagination", "list_headers"):
            if getattr(self, name) is not None:
                _flag(getattr(self, name), name)
        thresholds_of(self.thresholds)
        if self.auto_replace is not None:
            object.__setattr__(self, "auto_replace", _auto(self.auto_replace))
        if self.wait is not None:
            object.__setattr__(self, "wait", _wait(self.wait))
        if self.rebuild_every is not None:
            object.__setattr__(self, "rebuild_every", _rebuild_every(self.rebuild_every))
        if self.retry_unrepaired_every is not None:
            object.__setattr__(self, "retry_unrepaired_every", _retry_unrepaired_every(self.retry_unrepaired_every))
        if self.units is not None:
            object.__setattr__(self, "units", _units(self.units))
