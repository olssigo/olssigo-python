"""What a read and a rebuild give: `Reading` (one read of a page) and `RebuildResult` (one rebuild), both plain JSON
with `to_dict()` · `to_json()`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Tuple

from olssigo.advice import advise
from olssigo.clock import parse_utc, utc_text
from olssigo.constants import (AdviceKind, Area, BuildReason, BuildStatus, LeftOutReason, RebuildReason,
                               RebuildStatus, RebuildUnit, UnitKind, Verdict)
from olssigo.place import UnitPlace
from olssigo.problems import Problem
from olssigo.reader import Document, Result, _node, _retry_after
from olssigo.response import ORDER as RESPONSE_WORDS

__all__ = ["Reading", "UnitReading", "RebuildResult", "BuildResult", "RebuildSkip", "LastRebuild", "reading_of",
           "no_map", "rebuilt", "USABLE"]

FORMAT = "olssigo.reading/1"
#: Verdicts whose data may be used — `reading.usable`.
USABLE = (Verdict.OK, Verdict.DEGRADED)
_NEEDS_BROWSER = ("the plain HTML has no records for this map — fetch it with your cookies if the page needs them, "
                  "or with a browser and pass rendered=True")


@dataclass(frozen=True)
class UnitReading:
    """What one read found of one unit — `reading.units`, in the map's order (lists, then single records).

    - `key` · `kind` (`UnitKind`) · `name` · `verdict` (`Verdict`).
    - `problems`: what gave the verdict (`Problem`s); `outside_core`: what was found about fields and areas outside the
      core, which gives no verdict; `core`: the core that applied — its field keys, then its areas (empty: everything
      counted).
    - `records_now`: the records on the page now, counted as the scan counted them; `records_scan`: the scan's count.
      `rows()` can hold fewer — boxes turned off, or only the visible ones read.
    - `boxes`: the boxes read (a single record: 1 when it was found, else 0).
    - `fields`: per field key that is on, `role` (`title` · `value` · `body` · None) and this read's signals —
      `fill_now` · `fill_scan` · `same_now` · `placeholder_now` · `shape_now` · `shape_scan`.
    - `place` (`UnitPlace`): where the unit was when the page was scanned; None in older maps.
    - `unfixed_since` (UTC `datetime`): when a rebuild last could not fix this unit — while it does not read, the page
      is `degraded`, not `stale` (`reading.unfixed`); None when none could not.
    - `replaces`: the key of the unfixed unit this one took the place of — a rebuild added it (`RebuildUnit.ADDED`);
      None for any other unit.
    - `rows()`: this unit's rows, the same as `reading.rows(unit=key, include_broken=True)`."""
    key: str
    kind: UnitKind
    name: Optional[str]
    verdict: Verdict
    problems: Tuple[Problem, ...]
    outside_core: Tuple[Problem, ...]
    core: Tuple[str, ...]
    records_now: Optional[int]
    records_scan: Optional[int]
    boxes: int
    fields: Dict[str, Dict[str, Any]]
    place: Optional[UnitPlace] = None
    unfixed_since: Optional[datetime] = None
    replaces: Optional[str] = None
    _reading: Any = field(default=None, repr=False, compare=False)

    def rows(self) -> List[Dict[str, Any]]:
        return self._reading.rows(unit=self.key, include_broken=True) if self._reading is not None else []


@dataclass(frozen=True)
class RebuildSkip:
    """Why `reading.should_rebuild` is False: `reason` (`RebuildReason` — `off` · `offline` · `not_broken` ·
    `interval` · `already_tried` · `blocked` · `sdk_too_old`) and `retry_at` (UTC `datetime`, for `interval` and
    `already_tried`: from when it may be sent; None: only with `force=True`)."""
    reason: RebuildReason
    retry_at: Optional[datetime] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"reason": self.reason.value, "retry_at": utc_text(self.retry_at) if self.retry_at else None}


class Reading(Document):
    """One read of a page. JSON with attributes (`reading.verdict`, `reading["verdict"]`); `to_dict()` gives it plain.

    - `verdict` (`Verdict`) · `usable` (`ok` or `degraded`: the rows can be used).
    - `problems`: what gave the verdict (`Problem`s — the whole page's first, then each unit's); `outside_core`: what
      was found outside the core, which gives no verdict; `unfixed`: the units a rebuild could not fix — one that does
      not read makes the page `degraded`, not `stale`.
    - `rows(unit=None, include_broken=False)`: the rows of the units that read (`ok` · `degraded`); `units`: one
      `UnitReading` per unit.
    - What to do next: `try_browser` (fetching with a browser may help) · `retry_after` (seconds the site asked to
      wait) · `needs_rescan` (a unit no rebuild could fix does not read — scan the page again in the extension; the
      `problems` name the unit) · `should_rebuild` (rebuilding is on, due, and a unit needs it) with `rebuild_skip`
      (why not) · `rebuild(captured)`.
    - `next_page` (the next page's address, when the map has a pager) · `page_id` · `page_key` · `map_id` · `map_role`
      (`MapRole` — the current map or a spare read it) · `url` · `page_no` · `same_page` · `vendors_seen` ·
      `challenge_marks` · `read_without` · `read_units` · `events`."""

    def rows(self, *, unit: Optional[str] = None, include_broken: bool = False) -> List[Dict[str, Any]]:
        """Flat rows, each led by `list_key`. By default only the units that read (`ok` · `degraded`), so a page with a
        broken unit still gives the others' rows; `include_broken=True` gives every unit's. `unit=` keeps one unit."""
        rows = self["_all_rows"] if include_broken else self["rows"]
        return [row for row in rows if unit is None or row.get("list_key") == unit]

    @property
    def units(self) -> Tuple[UnitReading, ...]:
        """One `UnitReading` per unit read, in the map's order. Not in the JSON: it repeats `lists` ·
        `single_records`."""
        roles = self.get("_roles") or {}
        places = self.get("_places") or {}
        out: List[UnitReading] = []
        for kind, items in ((UnitKind.LIST, self["lists"]), (UnitKind.RECORD, self["single_records"])):
            for item in items:
                key = item["key"]
                signals = item.get("signals") or {}
                counts = signals.get("records") or {}
                mine = roles.get(key) or {}
                out.append(UnitReading(
                    key=key, kind=kind, name=item.get("name"), verdict=Verdict(item["verdict"]),
                    problems=tuple(Problem.of(p) for p in item.get("problems") or ()),
                    outside_core=tuple(Problem.of(p) for p in item.get("outside_core") or ()),
                    core=tuple(item.get("core") or ()),
                    records_now=counts.get("now"), records_scan=counts.get("scan"),
                    boxes=len(item.get("boxes") or ()) if kind is UnitKind.LIST else int(item.get("row") is not None),
                    fields={k: {"role": mine.get(k), **dict(v)} for k, v in (signals.get("fields") or {}).items()},
                    place=places.get(key), unfixed_since=parse_utc(item.get("unfixed_since")),
                    replaces=item.get("replaces"), _reading=self))
        return tuple(out)

    def rebuild(self, captured: Mapping[str, Any], *, units: Optional[Any] = None,
                force: bool = False) -> "RebuildResult":
        """Rebuild this page's map from `captured` — what `page.capture_script()` returned, run in your browser on the
        page (`tab.evaluate(script)` · `driver.execute_script("return " + script)` · any browser). The SDK never drives
        a browser. Sends nothing when `should_rebuild` is False (`skipped`, with `rebuild_skip`'s reason) — so check
        `should_rebuild` before capturing.

        The captured page is read with the map first; only the units `RebuildRules.when` names that it reads broken are
        sent — none: `skipped` (`not_broken`). The page's open rebuild (from any machine) is taken up first, with no
        credits. `units` sends those units as they are; `force=True` goes past `RebuildRules.every` and units tried
        lately (rebuilding off and block screens still send nothing). A rebuild never runs by itself."""
        page = self.get("_page")
        if page is None:
            raise ValueError("this reading has no page to rebuild")
        return page._rebuild(self, captured, units=units, force=force)


def _problems(items: List[Mapping[str, Any]], name: str) -> List[Problem]:
    """The units' problems under `name`, in the map's order."""
    return [Problem.of(p) for item in items for p in item.get(name) or []]


def _next_page(lists: List[Mapping[str, Any]]) -> Optional[str]:
    for lst in lists:
        nxt = ((lst.get("pagination") or {}).get("next") or {}).get("url")
        if nxt:
            return nxt
    return None


def _usable_rows(rows: List[Dict[str, Any]], units: List[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    usable = {u["key"] for u in units if u.get("verdict") in USABLE}
    return [row for row in rows if row.get("list_key") in usable]


def _sdk_version() -> str:
    from olssigo import __version__
    return __version__


def reading_of(result: Result, *, status: Optional[int] = None, headers: Optional[Mapping[str, str]] = None,
               page_key: Optional[str] = None, page_id: Optional[str] = None, rendered: bool = False,
               final_url: Optional[str] = None, hints: Optional[Mapping[str, Any]] = None,
               read_units: Optional[List[str]] = None) -> Reading:
    """The `Reading` of a reader `Result`. `needs_browser` replaces the verdict unless it is `blocked` or a response
    word. `hints` are the map's fetch hints, for `try_browser`. `read_units`: the units `read(units=…)` chose."""
    inner = result["page"]
    verdict = inner["verdict"]
    plain = result.to_dict()
    lists, singles = plain["lists"], plain["records"]
    for item in lists + singles:                                  # the map file's `unrepaired_at`, in the SDK's words
        item["unfixed_since"] = item.pop("unrepaired_at", None)
    problems = _problems(lists + singles, "problems")
    if inner["needs_browser"] and verdict not in ("blocked",) + RESPONSE_WORDS:
        verdict = "needs_browser"
        problems = [Problem(None, Area.RESPONSE, _NEEDS_BROWSER)] + problems
    retry = None
    if (verdict == "blocked" and status in (429, 503)) or verdict == "unavailable":
        retry = _retry_after(headers)
    vendors = list(inner["vendors_seen"])
    known = set((hints or {}).get("antibot") or ())
    marks = bool(inner.get("challenge_marks"))
    advice = [] if verdict in USABLE else advise(
        verdict, list(dict.fromkeys(p.text for p in problems)), status=status, retry_after=retry, rendered=rendered,
        marks=marks, vendors=vendors, new_vendors=[v for v in vendors if v not in known], hints=hints,
        final_url=final_url)
    used = result.get("map_used") or {}
    rows = [dict(row) for row in result.flat()]
    reading = Reading(_node({
        "format": FORMAT, "sdk": _sdk_version(), "url": inner["url"],
        "verdict": verdict, "usable": verdict in USABLE, "problems": problems,
        "outside_core": _problems(lists + singles, "outside_core"),
        "unfixed": [item["key"] for item in lists + singles if item.get("unfixed_since")],
        "page_id": page_id, "page_key": page_key,
        "rows": _usable_rows(rows, lists + singles), "_all_rows": rows,
        "lists": lists, "single_records": singles, "next_page": _next_page(lists),
        "map_id": used.get("map_id", inner.get("map_id")), "map_role": used.get("role"),
        "try_browser": not rendered and any(a.kind == AdviceKind.RENDER for a in advice),
        "retry_after": retry, "needs_rescan": inner["needs_rescan"],
        "should_rebuild": False, "rebuild_skip": RebuildSkip(RebuildReason.OFF),
        "same_page": inner["same_page"], "page_no": inner["page_no"],
        "vendors_seen": vendors, "challenge_marks": marks, "read_without": list(inner["read_without"]),
        "read_units": None if read_units is None else list(read_units), "events": [],
    }))
    dict.__setitem__(reading, "_roles", dict(result.get("_roles") or {}))
    dict.__setitem__(reading, "_places", dict(result.get("_places") or {}))
    return reading


def no_map(url: Optional[str], why: str, page_no: int = 1, *, page_id: Optional[str] = None,
           page_key: Optional[str] = None, read_units: Optional[List[str]] = None) -> Reading:
    """The `Reading` of a page this SDK has no map to read with — its map file was not downloaded, or is newer than
    this SDK reads."""
    return Reading(_node({
        "format": FORMAT, "sdk": _sdk_version(), "url": url,
        "verdict": Verdict.NO_MAP.value, "usable": False, "problems": [Problem(None, Area.RESPONSE, why)],
        "outside_core": [], "unfixed": [], "page_id": page_id, "page_key": page_key,
        "rows": [], "_all_rows": [], "lists": [], "single_records": [], "next_page": None,
        "map_id": None, "map_role": None, "try_browser": False, "retry_after": None,
        "needs_rescan": False, "should_rebuild": False, "rebuild_skip": RebuildSkip(RebuildReason.BLOCKED),
        "same_page": None, "page_no": page_no, "vendors_seen": [], "challenge_marks": False,
        "read_without": [], "read_units": None if read_units is None else list(read_units), "events": [],
    }))


@dataclass(frozen=True)
class LastRebuild:
    """When the page was last submitted for a rebuild by the SDK, from any machine (`m.last_rebuild`). `at` is a UTC
    `datetime`; the JSON gives it as ISO-8601 with `Z`. `id` is that rebuild's id — the next `rebuild()` of the page
    resumes it while it is open (None for a rebuild the server recorded without one). How it went (adopted or not)
    is not kept: an adopted map shows as the line's new map."""
    at: datetime
    id: Optional[str] = None

    @classmethod
    def of(cls, value: Any) -> Optional["LastRebuild"]:
        """From a line's `last_rebuild` (`{"at": "…Z", "id": …}`); None when there is none or it cannot be read."""
        at = parse_utc(value.get("at")) if isinstance(value, Mapping) else None
        if at is None:
            return None
        rid = value.get("id")
        return cls(at, rid if isinstance(rid, str) and rid else None)

    def to_dict(self) -> Dict[str, Any]:
        return {"at": utc_text(self.at), "id": self.id}


@dataclass(frozen=True)
class RebuildResult:
    """One rebuild (`reading.rebuild()`, `result.adopt()`).

    - `status` (`RebuildStatus`): `adopted` (the page's map now) · `ready` (passed the check — `result.adopt()`) ·
      `rejected` · `skipped` (nothing sent) · `failed` · `pending` (being built — the next `rebuild()` of the page takes
      it up, on any machine, for three days). `reason` (`RebuildReason`) says why it was rejected or skipped.
    - `reading`: the captured page read with the map in use when the call ended — the new map when adopted, else the
      current one; None when nothing was captured. So the screen need not be read again.
    - `charged`: credits were spent by this call (a rebuild submitted — not one taken up, not one already under way).
    - `key_changes`: which list and field keys carry over; `units`: what it did with each unit (key → `RebuildUnit`:
      `kept` · `fixed` · `unfixed` · `added`) — None when the map was built anew; `left_out`: the fixes and added units
      the check did not use (key → `LeftOutReason`).
    - `retry_at` (UTC `datetime`): when a rebuild `skipped` for `interval` or `already_tried` may go (None: only with
      `force=True`); `resumed`: it took up the page's open rebuild; `map_id` (the candidate) · `previous_map_id` ·
      `page_id` · `events`; `id`: the rebuild's id (`page.last_rebuild.id` while it is open) — None when nothing was
      submitted or taken up."""
    status: RebuildStatus
    reason: Optional[RebuildReason] = None
    id: Optional[str] = None
    reading: Optional[Reading] = field(default=None, compare=False)
    charged: bool = False
    key_changes: Optional[Dict[str, Any]] = None
    map_id: Optional[str] = None
    previous_map_id: Optional[str] = None
    page_id: Optional[str] = None
    retry_at: Optional[datetime] = None
    units: Optional[Dict[str, RebuildUnit]] = None
    left_out: Dict[str, LeftOutReason] = field(default_factory=dict)
    resumed: bool = False
    events: Tuple[Any, ...] = ()
    _outcome: Any = field(default=None, repr=False, compare=False)
    _page: Any = field(default=None, repr=False, compare=False)
    _screen: Any = field(default=None, repr=False, compare=False)

    def adopt(self) -> "RebuildResult":
        """Make a `ready` candidate the page's map; returns it `adopted`. A candidate that changed on the server since
        its check is checked again, and is `rejected` if it fails."""
        if self._page is None or self._outcome is None or self.status not in (RebuildStatus.READY,
                                                                              RebuildStatus.ADOPTED):
            raise ValueError(f"nothing to adopt — the rebuild is {self.status.value!r}")
        return self._page._adopt(self)

    def to_dict(self) -> Dict[str, Any]:
        return {"status": self.status.value, "reason": self.reason.value if self.reason else None, "id": self.id,
                "charged": self.charged, "page_id": self.page_id, "key_changes": self.key_changes,
                "map_id": self.map_id, "previous_map_id": self.previous_map_id,
                "retry_at": utc_text(self.retry_at) if self.retry_at else None,
                "units": {k: v.value for k, v in self.units.items()} if self.units is not None else None,
                "left_out": {k: v.value for k, v in self.left_out.items()}, "resumed": self.resumed,
                "events": [e.to_dict() for e in self.events]}

    def to_json(self, **kwargs: Any) -> str:
        kwargs.setdefault("ensure_ascii", False)
        return json.dumps(self.to_dict(), **kwargs)


@dataclass(frozen=True)
class BuildResult:
    """One `pages.build()`, or one address of `pages.build_status()` — what happened, as values.

    - `status` (`BuildStatus`): `pending` (taken, the map is being made) · `created` (the map was made —
      `pages.refresh()` brings it in) · `nothing_found` (no list and no record: no map) · `failed` (the service could
      not make it) · `skipped` (not sent, or not taken — `reason`, a `BuildReason`; `build()` only).
    - `url`: the address you gave, as you gave it. `final_url` · `http_status` · `title`: the screen that was open —
      whether it is a sign-in page the SDK does not know; its title tells you. None from `build_status()`: the screen is
      not kept.
    - `credits`: spent, as the server counts them — 0 when `build()` was given an earlier one's result. None when not
      known: still being made, or `skipped` with `server` — it did not answer and may have taken the page.
    - `code`: with `reason` `refused`, the server's error code.
    - `events`: the one `build` event, whose `data` is `to_dict()` — so `to_dict()` leaves `events` out. Empty from
      `build_status()`."""
    status: BuildStatus
    reason: Optional[BuildReason] = None
    url: str = ""
    final_url: Optional[str] = None
    http_status: Optional[int] = None
    title: Optional[str] = None
    credits: Optional[int] = None
    code: Optional[str] = None
    events: Tuple[Any, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {"status": self.status.value, "reason": self.reason.value if self.reason else None, "url": self.url,
                "final_url": self.final_url, "http_status": self.http_status, "title": self.title,
                "credits": self.credits, "code": self.code}

    def to_json(self, **kwargs: Any) -> str:
        kwargs.setdefault("ensure_ascii", False)
        return json.dumps(self.to_dict(), **kwargs)


#: The rebuilding code's words → the public ones.
_REASON = {"keys_changed": RebuildReason.CORE_LOST}
_UNIT = {"repaired": RebuildUnit.FIXED, "unrepaired": RebuildUnit.UNFIXED}
_LEFT = {"keys_lost": LeftOutReason.CORE_LOST}


def status_of(word: str) -> RebuildStatus:
    return RebuildStatus(word)


def reason_of(word: Optional[str]) -> Optional[RebuildReason]:
    return None if word is None else _REASON.get(word) or RebuildReason(word)


def rebuilt(outcome: Any, **extra: Any) -> RebuildResult:
    """The `RebuildResult` of a `rescan.Outcome`."""
    ticket = outcome.ticket.to_dict() if outcome.ticket is not None else None
    return RebuildResult(status=status_of(outcome.status), reason=reason_of(outcome.reason),
                         id=(ticket or {}).get("id"),
                         key_changes=outcome.key_changes, map_id=getattr(outcome.map, "id", None),
                         previous_map_id=outcome.previous_map_id or (ticket or {}).get("map_id"),
                         page_id=(ticket or {}).get("page_id"),
                         units=None if outcome.units is None else {k: _UNIT.get(v) or RebuildUnit(v)
                                                                   for k, v in outcome.units.items()},
                         left_out={k: _LEFT.get(v) or LeftOutReason(v) for k, v in outcome.left_out.items()},
                         _outcome=outcome, **extra)
