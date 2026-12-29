"""Rebuilding a map: a capture script collects the page's nodes in your browser, the server builds a candidate map,
and the SDK checks it locally on the captured HTML. Only nodes, address, viewport and the structure of the page as
fetched without cookies (tags, classes, positions, value shape steps and node numbers — no text, no addresses) leave
the SDK; the HTML never does. The server measures the candidate from that structure.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

from olssigo import settings
from olssigo.measure import DIGITS_MOST_MIN, LENGTH_MID_MAX, LENGTH_SHORT_MAX

__all__ = ["RescanSpec", "Ticket", "Outcome", "rescan_spec", "key_changes", "CAPTURE_VERSION"]

#: The capture result version this SDK reads (the script's `version`).
CAPTURE_VERSION = 2
_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capture.js")
_OPTIONS = "__OLSSIGO_OPTIONS__"


@dataclass(frozen=True)
class RescanSpec:
    """What to run in your browser: open the page with `viewport` and `locale`, wait for it, then run `script`,
    which returns the capture."""
    script: str
    viewport: Optional[Dict[str, int]]
    locale: List[str]
    ready: List[Dict[str, Any]]
    node_limit: int
    map_id: Optional[str]
    url: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return {"script": self.script, "viewport": self.viewport, "locale": list(self.locale), "ready": self.ready,
                "node_limit": self.node_limit, "map_id": self.map_id, "url": self.url}


@dataclass(frozen=True)
class Ticket:
    """A submitted rebuild. Store `to_dict()` (JSON, no page text) and restore it with `Ticket.from_dict()`."""
    id: str
    map_id: Optional[str]
    job_id: Optional[str]
    page_key: Optional[str]
    url: Optional[str]
    submitted_at: str
    deduped: bool = False
    page_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "map_id": self.map_id, "job_id": self.job_id, "page_id": self.page_id,
                "page_key": self.page_key, "url": self.url, "submitted_at": self.submitted_at, "deduped": self.deduped}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Ticket":
        if not isinstance(data, Mapping) or not isinstance(data.get("id"), str):
            raise ValueError("not a rescan ticket (to_dict() of one)")
        return cls(id=data["id"], map_id=data.get("map_id"), job_id=data.get("job_id"), page_key=data.get("page_key"),
                   url=data.get("url"), submitted_at=data.get("submitted_at") or "", deduped=bool(data.get("deduped")),
                   page_id=data.get("page_id"))


@dataclass(frozen=True)
class Outcome:
    """The internal result of a rebuild. `status`: `pending`, `ready`, `adopted` (`map` is the page's current map),
    `rejected` or `failed`. `candidate_hash`: the server's hash of the checked candidate (the server measured it from
    the material the rebuild sent — `map.meta.measured`)."""
    status: str
    ticket: Ticket
    map: Any = None
    previous_map_id: Optional[str] = None
    key_changes: Optional[Dict[str, Any]] = None
    reason: Optional[str] = None
    checked: bool = False
    unmatched_names: List[Any] = field(default_factory=list)
    candidate_hash: Optional[str] = None
    #: a candidate that fixed only the units that did not read: key → `kept` · `repaired` · `unrepaired`, and
    #: `added` for a new one in the place of an `unrepaired` one; None for a candidate built whole
    units: Optional[Dict[str, str]] = None
    #: the fixes and added units the check left out (key → `not_read` · `keys_lost`) — asked again with `without`,
    #: adopted with it
    left_out: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {"status": self.status, "ticket": self.ticket.to_dict(),
                "map_id": getattr(self.map, "id", None), "previous_map_id": self.previous_map_id,
                "key_changes": self.key_changes, "reason": self.reason, "checked": self.checked,
                "unmatched_names": list(self.unmatched_names),
                "measured": _measured(self.map), "units": dict(self.units) if self.units is not None else None,
                "left_out": dict(self.left_out)}


def _measured(the_map: Any) -> Optional[str]:
    """The map's `meta.measured` (`full` · `partial` · `none`), or None without a map."""
    if the_map is None:
        return None
    measured = ((getattr(the_map, "raw", None) or {}).get("meta") or {}).get("measured")
    return measured if measured in ("full", "partial") else "none"


def _raw(the_map: Any) -> Mapping[str, Any]:
    raw = getattr(the_map, "raw", the_map)
    if not isinstance(raw, Mapping):
        raise TypeError("expected a Map or a map file (dict)")
    return raw


def rescan_spec(the_map: Any, node_limit: Optional[int] = None) -> RescanSpec:
    """The capture script and how to open the page for it, from the map alone. `node_limit` defaults to
    `settings.CAPTURE_NODE_LIMIT`."""
    from olssigo.mapinfo import hints
    raw = _raw(the_map)
    page = raw.get("page") or {}
    identity = page.get("identity") or {}
    limit = int(node_limit or settings.CAPTURE_NODE_LIMIT)
    ready = [{"unit": r["unit"], "selector": r["selector"], "expected_records": r["expected_records"]}
             for r in (hints(raw).get("ready") or [])]
    viewport = identity.get("viewport") if isinstance(identity.get("viewport"), Mapping) else None
    locale = [x for x in identity.get("locale") or [] if isinstance(x, str)]
    return RescanSpec(script=capture_script(limit), viewport=dict(viewport) if viewport else None, locale=locale,
                      ready=ready, node_limit=limit, map_id=(raw.get("meta") or {}).get("id"), url=page.get("url"))


def capture_script(node_limit: int, page: Optional[Mapping[str, Any]] = None) -> str:
    """The capture script, with its options filled in. `page`: what a first map measures besides (`building`) —
    without it the script collects for a rebuild, and neither asks for robots.txt nor moves the window."""
    options = {"max_nodes": node_limit, "max_hidden_nodes": settings.CAPTURE_HIDDEN_NODE_LIMIT,
               "sensitive_query": list(settings.SENSITIVE_QUERY_NAMES),
               "wait_ms": int(settings.CAPTURE_WAIT_SECONDS * 1000),
               "poll_ms": int(settings.CAPTURE_POLL_SECONDS * 1000),
               "raw": {"timeout_ms": int(settings.CAPTURE_RAW_TIMEOUT_SECONDS * 1000),
                       "max_bytes": settings.CAPTURE_RAW_MAX_BYTES, "max_elements": settings.CAPTURE_RAW_MAX_ELEMENTS,
                       "shape": {"digits_most_min": DIGITS_MOST_MIN, "length_short_max": LENGTH_SHORT_MAX,
                                 "length_mid_max": LENGTH_MID_MAX}}}
    if page is not None:
        options["page"] = dict(page)
    with open(_SCRIPT, encoding="utf-8") as handle:
        return handle.read().replace(_OPTIONS, json.dumps(options))


def _units(raw: Mapping[str, Any]) -> Dict[str, Dict[str, List[str]]]:
    extract = raw.get("extract") or {}
    lists = {}
    for lst in extract.get("lists") or []:
        keys: List[str] = []
        for s in lst.get("sets") or []:
            for f in s.get("fields") or []:
                if f.get("key") not in keys:
                    keys.append(f.get("key"))
        lists[lst.get("key")] = keys
    records = {r.get("key"): [f.get("key") for f in r.get("fields") or []] for r in extract.get("records") or []}
    return {"lists": lists, "records": records}


def _diff(before: List[str], after: List[str]) -> Dict[str, List[str]]:
    return {"kept": [k for k in before if k in after], "added": [k for k in after if k not in before],
            "removed": [k for k in before if k not in after]}


def key_changes(previous: Any, candidate: Any) -> Dict[str, Any]:
    """Which list, record and field keys are kept, added or removed from `previous` to `candidate`."""
    a, b = _units(_raw(previous)), _units(_raw(candidate))
    out: Dict[str, Any] = {"lists": _diff(list(a["lists"]), list(b["lists"])),
                           "records": _diff(list(a["records"]), list(b["records"])), "fields": {}}
    for part in ("lists", "records"):
        for unit in a[part]:
            if unit in b[part]:
                out["fields"][unit] = _diff(a[part][unit], b[part][unit])
    return out


class KeepCore(str):
    """`Adopt.IF_CORE_KEPT` as the rebuilding code takes it: equal to `"if_core_kept"`, carrying the core field keys
    (`core` — empty: every field key counts)."""
    core: frozenset

    def __new__(cls, core: Any = ()) -> "KeepCore":
        made = super().__new__(cls, "if_core_kept")
        made.core = frozenset(core)
        return made


def lost_keys(change: Mapping[str, Any], core: Any = frozenset()) -> list:
    """The field keys a unit's change loses that count: its core field keys when it had any of them, else all."""
    removed = list(change.get("removed") or [])
    had = set(change.get("kept") or []) | set(removed)
    mine = set(core) & had
    return [k for k in removed if k in mine] if mine else removed


def keys_kept(changes: Mapping[str, Any], core: Any = frozenset()) -> bool:
    """Whether every list and record key of the previous map carries over, and every field key that counts — the core
    field keys of a unit that had any of them, else every field key (new keys are allowed)."""
    return not changes["lists"]["removed"] and not changes["records"]["removed"] and \
        all(not lost_keys(f, core) for f in changes["fields"].values())
