"""`FetchHints` (how to fetch a page — the map's fetch hints) and `ScanFacts` (what the scan saw: each unit and its
fields, on or off), from the map alone."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from olssigo import engine
from olssigo.clock import parse_utc, utc_text
from olssigo.constants import FetchMode, PagerKind, RobotsState, UnitKind
from olssigo.mapinfo import fetch_mode, hints, info, pages
from olssigo.observe import baseline_of
from olssigo.place import UnitPlace, unit_place
from olssigo.reader import _header_column, _node, unrepaired_at
from olssigo.rules import off_by
from olssigo.signals import field_scan

__all__ = ["FetchHints", "ScanFacts", "ScanUnit", "fetch_hints_of", "scan_of"]


def _m(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value))


def _pager(kind: Any) -> Optional[PagerKind]:
    try:
        return PagerKind(kind) if kind else None
    except ValueError:
        return None


@dataclass(frozen=True)
class FetchHints:
    """How the page was fetched when its map was made — hints for your fetching (`page.hints`).

    Measured once, in the map maker's browser: from your address or region it may differ. The SDK never fetches your
    pages.

    - `browser`: True — fetch with a browser (a list or a field was not in the plain HTML, or the page is drawn by
      scripts); False — a plain request had everything; None — not measured.
    - `wait_for`: in a browser, a selector to wait for (a text field filled in every record at scan time), or None.
    - `viewport` · `locale`: the screen size and languages of the scan — open the page with them.
    - `delay`: seconds to leave between requests to this site — robots.txt's crawl-delay or the delay you set in the
      extension, the larger; None when neither is known.
    - `robots` (`RobotsState`) · `sign_in` (was sign-in needed) · `proxy` (`required` · `country`, when you set one) ·
      `antibot` (bot protection vendors seen) · `charset` · `pager` (`PagerKind` of the first pager) · `measured_at`.
    - `grew_on_scroll`: the keys of the lists whose records grew when the scan scrolled to the bottom once — the HTML
      you fetch may hold only their first batch; whether to scroll is up to your code.
    - `evidence`: the measurements behind these, for a closer look.
    - `pages(upto=None)`: a numbered pager's page addresses `[{n, url}]`.
    """
    browser: Optional[bool]
    wait_for: Optional[str]
    viewport: Optional[Dict[str, Any]]
    locale: Optional[List[str]]
    delay: Optional[float]
    robots: RobotsState
    sign_in: Optional[bool]
    proxy: Optional[Dict[str, Any]]
    antibot: Tuple[str, ...]
    charset: Optional[str]
    pager: Optional[PagerKind]
    grew_on_scroll: Tuple[str, ...]
    measured_at: Optional[str]
    evidence: Dict[str, Any]
    _map: Mapping[str, Any] = field(default_factory=dict, repr=False, compare=False)
    _url: Optional[str] = field(default=None, repr=False, compare=False)
    _paged: bool = field(default=True, repr=False, compare=False)

    def pages(self, upto: Optional[int] = None) -> List[Dict[str, Any]]:
        """Page addresses `[{n, url}]` from a numbered pager's address pattern — up to `upto`, by default the last page
        seen at scan time. Empty without such a pager, or with `Rules(pagination=False)`."""
        if not self._paged:
            return []
        return pages(self._map, upto=upto, url=self._url)

    def to_dict(self) -> Dict[str, Any]:
        return {"browser": self.browser, "wait_for": self.wait_for, "viewport": self.viewport, "locale": self.locale,
                "delay": self.delay, "robots": self.robots.value, "sign_in": self.sign_in, "proxy": self.proxy,
                "antibot": list(self.antibot), "charset": self.charset,
                "pager": self.pager.value if self.pager else None, "grew_on_scroll": list(self.grew_on_scroll),
                "measured_at": self.measured_at, "evidence": self.evidence}


@dataclass(frozen=True)
class ScanUnit:
    """One unit the map reads (`page.scan.units`): `key`, `kind` (`UnitKind`), `name`, `fields`, `columns` (the keys
    of a row of `reading.rows()`, in order), `expected_records` · `expected_boxes` (at scan time), `pager`
    (`PagerKind`), `has_headers` (a list with header places), `actions` (the keys of its buttons and links that are
    actions, not values), `place` (`UnitPlace` — where it was when the page was scanned; None in older maps),
    `unfixed_since` (UTC `datetime` — when a rebuild last could not fix it; None when none could not) and `link_keys`
    (the fields that read an address — for telling rows apart).

    Each field, on or off (`f.key` or `f["key"]`): `key` · `type` · `attr` · `many` · `pair` · `role` (`title` ·
    `value` · `body`; None for the main link and in older maps) · `off` · `off_by` (None · `"map"` — its owner, in the
    extension · `"rule:<name>"` — a map rule, the map's or yours · `"fields_off"` — `FieldRules(off=…)`) and from the
    scan `fill_scan` (share of records with a value), `hidden_scan` (share of records where its place was hidden),
    `same_in_all` (every record held the same value — lists only) and `image_size` (`icon` · `avatar` · `larger`, images
    only). None when the map does not say."""
    key: str
    kind: UnitKind
    name: Optional[str]
    fields: Tuple[Dict[str, Any], ...]
    columns: Tuple[str, ...]
    expected_records: Optional[int]
    expected_boxes: Optional[int]
    pager: Optional[PagerKind]
    has_headers: bool = False
    actions: Tuple[str, ...] = ()
    place: Optional[UnitPlace] = None
    unfixed_since: Optional[datetime] = None

    @property
    def link_keys(self) -> Tuple[str, ...]:
        """The keys of the fields that are on and read an address (type URL, or read from `href`)."""
        return tuple(f["key"] for f in self.fields
                     if not f["off"] and (f.get("type") == "URL" or f.get("attr") == "href"))

    def to_dict(self) -> Dict[str, Any]:
        return {"key": self.key, "kind": self.kind.value, "name": self.name,
                "fields": [dict(f) for f in self.fields], "columns": list(self.columns),
                "expected_records": self.expected_records, "expected_boxes": self.expected_boxes,
                "pager": self.pager.value if self.pager else None, "has_headers": self.has_headers,
                "actions": list(self.actions), "place": self.place.to_dict() if self.place else None,
                "unfixed_since": utc_text(self.unfixed_since) if self.unfixed_since else None,
                "link_keys": list(self.link_keys)}


@dataclass(frozen=True)
class ScanFacts:
    """What the scan saw (`page.scan`) — to make your tables, and choose units, before you fetch. `units`: one
    `ScanUnit` per unit that is on, with the fields as your `Rules` turn them on and off."""
    map_id: Optional[str]
    units: Tuple[ScanUnit, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {"map_id": self.map_id, "units": [u.to_dict() for u in self.units]}


def _delay(hinted: Mapping[str, Any]) -> Optional[float]:
    crawl = _m(_m(hinted.get("permission")).get("robots")).get("crawl_delay")
    yours = _m(hinted.get("network")).get("delay_ms")
    known = [float(crawl)] if isinstance(crawl, (int, float)) and not isinstance(crawl, bool) else []
    if isinstance(yours, (int, float)) and not isinstance(yours, bool):
        known.append(yours / 1000.0)
    return max(known) if known else None


def fetch_hints_of(raw: Mapping[str, Any], url: Optional[str], *, pagination: bool = True) -> FetchHints:
    """The `FetchHints` of a map file, for `url` (default: the saved address)."""
    hinted = _plain(hints(raw).to_dict())
    fetch, identity = _m(hinted.get("fetch")), _m(hinted.get("identity"))
    robots = _m(_m(hinted.get("permission")).get("robots")).get("state")
    try:
        robots_state = RobotsState(robots) if robots else RobotsState.UNKNOWN
    except ValueError:
        robots_state = RobotsState.UNKNOWN
    proxy = _m(hinted.get("network")).get("proxy")
    waits = [r.get("filled_selector") for r in hinted.get("ready") or [] if r.get("filled_selector")]
    pagers = hinted.get("pagination") or []
    evidence = {k: v for k, v in hinted.items() if k not in ("pagination", "url")}
    mode = FetchMode(fetch_mode(hinted))
    return FetchHints(
        browser=None if mode is FetchMode.UNKNOWN else mode is FetchMode.BROWSER,
        wait_for=waits[0] if waits else None,
        viewport=identity.get("viewport"), locale=identity.get("locale"), delay=_delay(hinted), robots=robots_state,
        sign_in=fetch.get("needs_sign_in"),
        proxy={"required": proxy.get("required"), "country": proxy.get("country")} if proxy else None,
        antibot=tuple(_m(_m(hinted.get("network")).get("antibot")).get("vendors_seen") or ()),
        charset=fetch.get("charset"), pager=_pager(pagers[0].get("kind")) if pagers and pagination else None,
        grew_on_scroll=tuple(dict.fromkeys(r["unit"] for r in hinted.get("ready") or []
                                           if r.get("grew_on_scroll") is True and isinstance(r.get("unit"), str))),
        measured_at=_m(hinted.get("access_check")).get("checked_at"), evidence=evidence,
        _map=raw, _url=url or hinted.get("url"), _paged=pagination)


def _columns(unit: engine.Unit, list_headers: bool) -> Tuple[str, ...]:
    """The keys of a row of `reading.rows()` for this unit, in order — from the same reading the rows come from
    (`engine`): the box number, the header slots per box, the list name, the box key, then each set's fields."""
    out: List[str] = ["list_key"]
    if unit.kind == "list" and unit.list_selector:
        out.append("_list")
        for sfx, _h in unit.meta:
            out += [f"_list_title{sfx}", f"_list_href{sfx}"]
        if unit.name_header is not None and unit.name_relative:
            out.append("_list_name")
        if unit.identity is not None:
            out.append("_list_key")
    if unit.name_header is not None and "_list_name" not in out:
        out.append("_list_name")
    for s in unit.sets:
        out += [f["key"] for f in s.fields if f["key"] not in out]
    return tuple(c for c in out if list_headers or not _header_column(c))


def _has_headers(unit: engine.Unit) -> bool:
    return unit.kind == "list" and any(isinstance(h, Mapping) and h.get("selector")
                                       for h in unit.list.get("headers") or [])


def _scan_field(f: Mapping[str, Any], sets: Sequence[Mapping[str, Any]], bases: Sequence[Mapping[str, Any]],
                single: bool) -> Dict[str, Any]:
    scanned = field_scan(sets, bases, f["key"], single, live_only=False)
    return _node({"key": f["key"], "type": f.get("type"), "attr": f.get("attr") or "text", "many": bool(f.get("many")),
                  "pair": bool(f.get("pair")), "off": bool(f.get("off")), "off_by": off_by(f),
                  "role": f.get("role") if isinstance(f.get("role"), str) else None, "fill_scan": scanned["fill"],
                  "hidden_scan": scanned["hidden"], "same_in_all": scanned["same_in_all"],
                  "image_size": scanned["size"] if f.get("type") == "IMAGE" else None})


def scan_of(raw: Mapping[str, Any], *, list_headers: bool = True, pagination: bool = True) -> ScanFacts:
    """The `ScanFacts` of a map file — the map as the caller's rules switched it."""
    described = {u["key"]: u for u in _plain(info(raw).to_dict())["units"]}
    baselines = _m(_m(_m(raw.get("meta")).get("baseline")).get("units"))
    viewport = _m(_m(raw.get("page")).get("identity")).get("viewport")
    units = []
    for unit in engine.units_of(raw.get("extract") or {}):
        if unit.key not in described or not unit.sets:
            continue
        d = described[unit.key]
        single = unit.kind == "record"
        sets = [s.raw for s in unit.sets]
        bases = [baseline_of(_m(baselines.get(s.id or "")), s.raw) for s in unit.sets]
        seen: Dict[str, Dict[str, Any]] = {}
        for s in sets:
            for f in s.get("fields") or []:
                if isinstance(f, Mapping) and isinstance(f.get("key"), str) and f["key"] not in seen:
                    seen[f["key"]] = _scan_field(f, sets, bases, single)
        pager = _pager((d.get("pagination") or {}).get("kind")) if pagination else None
        units.append(ScanUnit(key=unit.key, kind=UnitKind(unit.kind), name=d.get("name"), fields=tuple(seen.values()),
                              columns=_columns(unit, list_headers), expected_records=d.get("expected_records"),
                              expected_boxes=d.get("expected_boxes"), pager=pager,
                              has_headers=_has_headers(unit),
                              actions=tuple(dict.fromkeys(d.get("actions") or [])),
                              place=unit_place([s.id for s in unit.sets], baselines, viewport),
                              unfixed_since=parse_utc(unrepaired_at([s.id for s in unit.sets], baselines))))
    return ScanFacts(map_id=(raw.get("meta") or {}).get("id"), units=tuple(units))
