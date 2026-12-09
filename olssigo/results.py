"""What `Olssigo` returns: `Page` (one read) and `Rebuild` (one rebuild), both convertible to plain JSON
(`to_dict()`, `to_json()`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple, Union

from olssigo.advice import advise
from olssigo.constants import UnitKind, Verdict
from olssigo.place import UnitPlace
from olssigo.reader import Document, Result, _node, _retry_after
from olssigo.rescan import _measured
from olssigo.response import ORDER as RESPONSE_WORDS
from olssigo.verdict import worst

__all__ = ["Page", "UnitResult", "Rebuild", "page_of", "no_map", "rebuilt", "USABLE", "NOT_OK"]

FORMAT = "olssigo.page/1"
#: Verdicts whose data may be used — `page.ok`.
USABLE = (Verdict.OK, Verdict.DEGRADED)
#: Verdicts a script may ask to get as exceptions (`raise_on=`).
NOT_OK = tuple(v for v in Verdict if v not in USABLE)
_NEEDS_BROWSER = "the plain HTML has no records for this map — fetch it with a browser and pass rendered=True"
#: Verdicts about the whole page, not its units — `verdict_for` gives them back whatever units are kept.
_PAGE_WIDE = (Verdict.GONE, Verdict.UNAVAILABLE, Verdict.MOVED, Verdict.NEEDS_BROWSER, Verdict.NO_MAP)


@dataclass(frozen=True)
class UnitResult:
    """What one read found of one unit — `page.units`, in the map's order (lists, then single records).

    - `list_key` · `kind` (`olssigo.UnitKind`) · `name` · `verdict` (`olssigo.Verdict`) · `reasons`.
    - `records_now`: the records on the page now, counted as the scan counted them (`signals[key]["records"]["now"]`);
      `records_scan`: the scan's count. `rows()` can hold fewer — boxes turned off, or only the visible ones read.
    - `boxes`: the boxes read (a single record: 1 when it was found, else 0).
    - `fields`: per field key, `role` (`title` · `value` · `body` · None) and this read's signals — `fill_now` ·
      `fill_scan` · `same_now` · `placeholder_now` · `shape_now` · `shape_scan`.
    - `place` (`olssigo.UnitPlace`): where the unit was when the page was scanned, in that window — the same as
      `schema(map)` gives (this read draws no page, so it cannot say where the unit is now); None in older maps.
    - `rows()`: this unit's rows, the same as `page.records(list_key=…, all_units=True)`.

    A view of `page.lists`, `page.single_records` and `page.signals` — not in the page's JSON."""
    list_key: str
    kind: UnitKind
    name: Optional[str]
    verdict: Verdict
    reasons: Tuple[str, ...]
    records_now: Optional[int]
    records_scan: Optional[int]
    boxes: int
    fields: Dict[str, Dict[str, Any]]
    place: Optional[UnitPlace] = None
    _page: Any = field(default=None, repr=False, compare=False)

    def rows(self) -> List[Dict[str, Any]]:
        return self._page.records(list_key=self.list_key, all_units=True) if self._page is not None else []


class Page(Document):
    """One read with a map. Rows come from `records()`; the SDK gives rows no identity.

    Attributes: `verdict` (`olssigo.Verdict`), `ok` (the data may be used), `reasons`, `candidates` (Page IDs when
    several maps match a `no_map` address; read with `map=`), `page_id` (None for a map file), `page_key`, `lists` and
    `single_records` (per unit: verdict, reasons, boxes and rows, signals), `signals`, `units` (the same per unit, one
    `UnitResult` each), `next_page`, `map_id`, `map_role` (`olssigo.MapRole`), `retry_after`, `same_page`, `page_no`,
    `vendors_seen`, `challenge_marks` (the page looks like a human check — see `olssigo.advice`), `read_without`,
    `advice` (`olssigo.Advice`s — what to try next, cheapest first; empty when the data is usable) and `events`
    (`olssigo.Event`s). The JSON holds the usable rows under `records`."""

    def records(self, *, list_key: Optional[str] = None, all_units: bool = False) -> List[Dict[str, Any]]:
        """Flat rows, each led by `list_key`. By default only units whose verdict is `ok` or `degraded`, so a `stale`
        page still gives the rows of the units that fit; `all_units=True` gives every unit's rows. `list_key=` keeps
        one unit's rows."""
        rows = self["_all_records"] if all_units else self["records"]
        return [row for row in rows if list_key is None or row.get("list_key") == list_key]

    @property
    def units(self) -> Tuple[UnitResult, ...]:
        """One `UnitResult` per unit read, in the map's order — what `lists`, `single_records` and `signals` say of
        each, in one place. Not in the JSON (`to_dict()`): it repeats those."""
        roles = self.get("_roles") or {}
        places = self.get("_places") or {}
        out: List[UnitResult] = []
        for kind, items in ((UnitKind.LIST, self["lists"]), (UnitKind.RECORD, self["single_records"])):
            for item in items:
                key = item["key"]
                signals = item.get("signals") or {}
                counts = signals.get("records") or {}
                mine = roles.get(key) or {}
                out.append(UnitResult(
                    list_key=key, kind=kind, name=item.get("name"), verdict=Verdict(item["verdict"]),
                    reasons=tuple(item.get("reasons") or ()), records_now=counts.get("now"),
                    records_scan=counts.get("scan"),
                    boxes=len(item.get("boxes") or ()) if kind is UnitKind.LIST else int(item.get("row") is not None),
                    fields={k: {"role": mine.get(k), **dict(v)} for k, v in (signals.get("fields") or {}).items()},
                    place=places.get(key), _page=self))
        return tuple(out)

    def verdict_for(self, units: Union[UnitResult, str, Iterable[Union[UnitResult, str]]]) -> Verdict:
        """The page's verdict over only the units you keep — `UnitResult`s of `units`, or their `list_key`s. It changes
        nothing: the page's own `verdict` and `ok` stay as they are.

        A verdict about the whole page (`gone` · `unavailable` · `moved` · `needs_browser` · `no_map`, and `blocked`
        when every unit is) is given back as it is. Otherwise it is the worst of the kept units' verdicts, in the order
        `ok` < `degraded` < `stale` < `blocked`. Keeping none is `stale`: nothing on the page is usable. A key that is
        not one of this page's units raises `ValueError`."""
        page = Verdict(self["verdict"])
        mine = {u.list_key: u for u in self.units}
        if page in _PAGE_WIDE or (page is Verdict.BLOCKED and mine
                                  and all(u.verdict is Verdict.BLOCKED for u in mine.values())):
            return page
        given = [units] if isinstance(units, (str, UnitResult)) else list(units)
        keys = [u.list_key if isinstance(u, UnitResult) else u for u in given]
        unknown = [k for k in keys if k not in mine]
        if unknown:
            raise ValueError(f"{unknown[0]!r} is not a unit of this page — keep units of `page.units`")
        if not keys:
            return Verdict.STALE
        return Verdict(worst(mine[k].verdict.value for k in keys))


def _sdk_version() -> str:
    from olssigo import __version__
    return __version__


def _reasons(items: List[Mapping[str, Any]]) -> List[str]:
    out: List[str] = []
    for item in items:
        for r in item.get("reasons") or []:
            if r not in out:
                out.append(r)
    return out


def _next_page(lists: List[Mapping[str, Any]]) -> Optional[str]:
    for lst in lists:
        nxt = ((lst.get("pagination") or {}).get("next") or {}).get("url")
        if nxt:
            return nxt
    return None


def _usable_rows(rows: List[Dict[str, Any]], units: List[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    usable = {u["key"] for u in units if u.get("verdict") in USABLE}
    return [row for row in rows if row.get("list_key") in usable]


def page_of(result: Result, *, status: Optional[int] = None, headers: Optional[Mapping[str, str]] = None,
            page_key: Optional[str] = None, page_id: Optional[str] = None, rendered: bool = False,
            final_url: Optional[str] = None, hints: Optional[Mapping[str, Any]] = None) -> Page:
    """The `Page` of a reader `Result`. `needs_browser` replaces the verdict unless it is `blocked` or a response
    word (the same order as `reader.raise_for`). `hints` are the map's fetch hints for the advice (`viewport`,
    `locale`, `wait_for`, `delay`, `proxy`, `sign_in`, and `antibot` — the vendors the map already knew)."""
    inner = result["page"]
    verdict = inner["verdict"]
    plain = result.to_dict()
    lists, singles = plain["lists"], plain["records"]
    reasons = _reasons(lists + singles)
    if inner["needs_browser"] and verdict not in ("blocked",) + RESPONSE_WORDS:
        verdict = "needs_browser"
        reasons = [_NEEDS_BROWSER] + reasons
    retry = None
    if (verdict == "blocked" and status in (429, 503)) or verdict == "unavailable":
        retry = _retry_after(headers)
    vendors = list(inner["vendors_seen"])
    known = set((hints or {}).get("antibot") or ())
    marks = bool(inner.get("challenge_marks"))
    advice = [] if verdict in USABLE else advise(
        verdict, reasons, status=status, retry_after=retry, rendered=rendered, marks=marks, vendors=vendors,
        new_vendors=[v for v in vendors if v not in known], hints=hints, final_url=final_url)
    used = result.get("map_used") or {}
    signals = {item["key"]: item.get("signals") for item in lists + singles}
    rows = [dict(row) for row in result.flat()]
    page = Page(_node({
        "format": FORMAT, "sdk": _sdk_version(), "url": inner["url"],
        "verdict": verdict, "ok": verdict in USABLE, "reasons": reasons, "candidates": [],
        "page_id": page_id, "page_key": page_key,
        "records": _usable_rows(rows, lists + singles), "_all_records": rows,
        "lists": lists, "single_records": singles, "signals": signals,
        "next_page": _next_page(lists),
        "map_id": used.get("map_id", inner.get("map_id")), "map_role": used.get("role"),
        "retry_after": retry, "same_page": inner["same_page"], "page_no": inner["page_no"],
        "vendors_seen": vendors, "challenge_marks": marks, "read_without": list(inner["read_without"]),
        "advice": advice, "events": [],
    }))
    dict.__setitem__(page, "_roles", dict(result.get("_roles") or {}))
    dict.__setitem__(page, "_places", dict(result.get("_places") or {}))
    return page


def no_map(url: Optional[str], why: str, page_no: int = 1, candidates: Optional[List[str]] = None, *,
           missing: str = "none", group_id: Optional[str] = None) -> Page:
    """The `Page` for an address no map covers, or several do (`candidates`: their Page IDs). `missing` says why for
    the advice: `several`, `not_loaded` (its group `group_id` is not loaded), `too_new` or `none`."""
    return Page(_node({
        "format": FORMAT, "sdk": _sdk_version(), "url": url,
        "verdict": Verdict.NO_MAP.value, "ok": False, "reasons": [why], "candidates": list(candidates or []),
        "page_id": None, "page_key": None,
        "records": [], "_all_records": [], "lists": [], "single_records": [], "signals": {}, "next_page": None,
        "map_id": None, "map_role": None,
        "retry_after": None, "same_page": None, "page_no": page_no, "vendors_seen": [], "challenge_marks": False,
        "read_without": [],
        "advice": advise("no_map", [why], map_missing=missing, candidates=list(candidates or []), group_id=group_id),
        "events": [],
    }))


@dataclass(frozen=True)
class Rebuild:
    """One rebuild. `status` (`olssigo.RebuildStatus`): `replaced` (now the page's current map), `ready` (passed the
    check, not adopted: `olssigo.adopt(result)`), `rejected`, `skipped`, `failed` or `pending` (keep `ticket` and ask
    with `olssigo.rebuild_result(ticket)`). `reason` is an `olssigo.RebuildReason`. `map_id` is the candidate,
    `key_changes` which list and field keys carry over, `checked` whether it was checked on a captured page,
    `page_id` the page (None when no map was found) and `events` what happened during the call."""
    status: str
    reason: Optional[str] = None
    key_changes: Optional[Dict[str, Any]] = None
    map_id: Optional[str] = None
    previous_map_id: Optional[str] = None
    ticket: Optional[Dict[str, Any]] = None
    checked: bool = False
    measured: Optional[str] = None
    page_id: Optional[str] = None
    events: Tuple[Any, ...] = ()
    _outcome: Any = field(default=None, repr=False, compare=False)

    def to_dict(self) -> Dict[str, Any]:
        return {"status": self.status, "reason": self.reason, "page_id": self.page_id, "key_changes": self.key_changes,
                "events": [e.to_dict() for e in self.events], "map_id": self.map_id,
                "previous_map_id": self.previous_map_id, "ticket": self.ticket, "checked": self.checked,
                "measured": self.measured}

    def to_json(self, **kwargs: Any) -> str:
        kwargs.setdefault("ensure_ascii", False)
        return json.dumps(self.to_dict(), **kwargs)


def rebuilt(outcome: Any) -> Rebuild:
    """The `Rebuild` of a `rescan.Outcome`."""
    ticket = outcome.ticket.to_dict() if outcome.ticket is not None else None
    measured = _measured(outcome.map)
    return Rebuild(status=outcome.status, reason=outcome.reason, key_changes=outcome.key_changes,
                   map_id=getattr(outcome.map, "id", None),
                   previous_map_id=outcome.previous_map_id or (ticket or {}).get("map_id"), ticket=ticket,
                   checked=outcome.checked, measured=measured, page_id=(ticket or {}).get("page_id"),
                   _outcome=outcome)
