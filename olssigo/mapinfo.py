"""What a map says before you fetch: `info(map)` (what it extracts), `hints(map)` (how its page was fetched at scan
time) and `pages(map)` (page addresses from a pager's pattern). Values come from the map only; unknown is `None`.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple, cast

from olssigo.pagination import page_url
from olssigo.selector import SELF
from olssigo.reader import Document, _raw_map, document
from olssigo.verdict import BLOCKED_STATUS


def _m(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _live(parts: Any) -> List[Mapping[str, Any]]:
    return [p for p in (parts or []) if isinstance(p, Mapping) and not p.get("off")]


def _units(raw: Mapping[str, Any]):
    """(key, kind, list or None, live sets) for every unit that is on."""
    extract = _m(raw.get("extract"))
    for lst in extract.get("lists") or []:
        sets = _live(_m(lst).get("sets"))
        if sets:
            yield lst.get("key"), "list", lst, sets
    for rec in _live(extract.get("records")):
        yield rec.get("key"), "record", None, [rec]


def _combine(scope: Optional[str], record: Optional[str]) -> Optional[str]:
    if not record:
        return None
    if not scope:
        return record
    return ", ".join(f"{s.strip()} {r.strip()}" for s in scope.split(",") for r in record.split(","))


# ── info ────────────────────────────────────────────────────────────────────────────────────────────────────────

def info(the_map: Any) -> Document:
    """What the map extracts: the units that are on (lists and single records), their fields and how each is read."""
    raw = _raw_map(the_map)
    meta, page = _m(raw.get("meta")), _m(raw.get("page"))
    baselines = _m(_m(meta.get("baseline")).get("units"))
    units = []
    for key, kind, lst, sets in _units(raw):
        fields: List[Dict[str, Any]] = []
        seen = set()
        for s in sets:
            for f in _live(s.get("fields")):
                if f.get("key") in seen:
                    continue
                seen.add(f.get("key"))
                item: Dict[str, Any] = {"key": f.get("key"), "type": f.get("type"), "attr": f.get("attr") or "text"}
                if f.get("many"):
                    item["many"] = True
                if f.get("pair_selector") or f.get("pair_value_selector"):
                    item["pair"] = True
                fields.append(item)
        name = next((s.get("name") for s in sets if s.get("renamed") and s.get("name")), None)
        counts = [_m(baselines.get(s.get("set_id") or s.get("record_id"))) for s in sets]
        unit: Dict[str, Any] = {
            "key": key, "kind": kind, "name": name, "fields": fields,
            "headings": [h.get("key") for s in sets for h in (s.get("headings") or []) if isinstance(h, Mapping)],
            "actions": [a.get("key") for s in sets for a in _live(s.get("actions"))],
        }
        if kind == "list":
            ik = _m(lst.get("instance_key"))
            slot = ik.get("slot")
            unit["scoped"] = bool(lst.get("list_selector"))
            unit["box_identity"] = f"headers[{slot}].{ik.get('attr') or 'text'}" if isinstance(slot, int) else None
            known = [c.get("record_count") for c in counts if isinstance(c.get("record_count"), int)]
            unit["expected_records"] = sum(known) if known else None
            boxes = [c.get("list_count") for c in counts if isinstance(c.get("list_count"), int)]
            unit["expected_boxes"] = boxes[0] if boxes else (1 if not lst.get("list_selector") else None)
            unit["pagination"] = _info_pagination(lst, counts)
        else:
            unit["expected_records"] = 1
        units.append(unit)
    return document({"map_id": meta.get("id"),
                     "page": {"url": page.get("url"), "domain": page.get("domain"), "key": page.get("key")},
                     "saved_at": meta.get("saved_at"), "version": meta.get("version"), "units": units})


def _last_linked(counts: List[Mapping[str, Any]], i: int) -> Optional[int]:
    for c in counts:
        got = _m(_m(c.get("paginations")).get(str(i))).get("last_linked_page")
        if isinstance(got, int):
            return got
    return None


def _info_pagination(lst: Mapping[str, Any], counts: List[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    for i, p in enumerate(lst.get("paginations") or []):
        if isinstance(p, Mapping):
            return {"kind": p.get("kind"), "url_pattern": bool(p.get("url_pattern")),
                    "last_linked_page": _last_linked(counts, i)}
    return None


# ── hints ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _tri(values: List[Any]) -> Optional[bool]:
    """False if any value is False, else None if any is unknown, else True."""
    if any(v is False for v in values):
        return False
    if not values or any(v is not True for v in values):
        return None
    return True


def _filled(record: Optional[str], s: Mapping[str, Any], baseline: Mapping[str, Any]) -> Optional[str]:
    """Selector of a text field filled in every record at scan time, to wait on for pages that fill rows late."""
    if not record:
        return None
    fields = _m(baseline.get("fields"))
    for f in s.get("fields") or []:
        if not isinstance(f, Mapping) or f.get("off") or (f.get("attr") or "text") not in ("text", "md"):
            continue
        sel = f.get("selector")
        b = _m(fields.get(cast(str, f.get("key"))))
        rate = b.get("value_rate", b.get("match_rate"))
        if isinstance(sel, str) and sel and sel != SELF and rate == 1:
            return ", ".join(f"{r.strip()} {x.strip()}" for r in record.split(",") for x in sel.split(","))
    return None


def hints(the_map: Any) -> Document:
    """How the map's page was fetched at scan time: plain HTTP or a browser (`fetch`), robots rules (`permission`),
    bot protection, proxy and delay (`network`), when a browser page is ready (`ready`) and its pagers (`pagination`).
    Measured once in the map maker's browser, so a plain request that worked then may still be blocked for you.

    `ready[i]["grew_on_scroll"]` (lists only): at scan time the window was scrolled to the bottom once and more of that
    list's records appeared — the HTML you fetch may hold only the first batch, and whether to scroll is up to your
    code. `False` means none appeared then, not that the page never loads more; `None` when it was not measured (page
    checks off, an older map, a single record)."""
    raw = _raw_map(the_map)
    meta, page = _m(raw.get("meta")), _m(raw.get("page"))
    fetch, identity = _m(page.get("fetch")), _m(page.get("identity"))
    permission, network = _m(page.get("permission")), _m(page.get("network"))
    ready, pagination, in_raw, missing = _readiness(raw, _m(page.get("units")),
                                                    _m(_m(meta.get("baseline")).get("units")))
    fields_in_raw: Optional[bool] = None
    if any(isinstance(m, list) and m for m in missing):
        fields_in_raw = False
    elif missing and all(m == [] for m in missing):
        fields_in_raw = True
    plain = None
    if fetch.get("method") == "raw_html_compare":
        status = fetch.get("status")
        plain = {"status": status, "blocked": status in BLOCKED_STATUS if isinstance(status, int) else None,
                 "final_url": fetch.get("final_url"), "redirected": fetch.get("redirected")}
    robots = _m(permission.get("robots"))
    proxy = _m(network.get("proxy"))
    rate = _m(network.get("rate"))
    session = _m(identity.get("session"))
    return document({
        "url": page.get("url"),
        "access_check": {"measured": meta.get("measured"), "measured_in": "user_browser",
                         "checked_at": page.get("checked_at"),
                         "cookie_recheck": session.get("method") == "credentials_omit_fetch" if session else None},
        "fetch": {"in_raw_html": _tri(in_raw), "fields_in_raw_html": fields_in_raw,
                  "js_rendered": fetch.get("js_rendered"), "needs_sign_in": session.get("required"),
                  "plain_request": plain, "charset": fetch.get("charset")},
        "identity": {"viewport": identity.get("viewport"), "locale": identity.get("locale")},
        "permission": {
            "robots": {"state": robots.get("state"), "rule": robots.get("rule"),
                       "crawl_delay": robots.get("crawl_delay")}
            if robots else None,
            "meta_robots": permission.get("meta_robots"), "x_robots_tag": permission.get("x_robots_tag")},
        "network": {"antibot": {"vendors_seen": list(_m(network.get("antibot")).get("vendors") or [])},
                    "proxy": {"required": proxy.get("required"), "country": proxy.get("country"), "by": "user"}
                    if proxy.get("source") == "user" else None,
                    "delay_ms": rate.get("delay_ms"), "delay_by": rate.get("source")},
        "ready": ready,
        "pagination": pagination,
    })


def fetch_mode(hinted: Mapping[str, Any]) -> str:
    """`http` when every unit was in the plain HTML at scan time and no field is known to have been missing; `browser`
    when a unit or a field was not, or whether the units were is unknown and the page was rendered by scripts; else
    `unknown`. `hinted` is what `hints` gives."""
    fetch = _m(hinted.get("fetch"))
    units = [r.get("in_raw_html") for r in hinted.get("ready") or [] if isinstance(r, Mapping)]
    fields = fetch.get("fields_in_raw_html")
    if units and all(u is True for u in units) and fields is not False:
        return "http"
    if any(u is False for u in units) or fields is False:
        return "browser"
    if fetch.get("js_rendered") is True:
        return "browser"
    return "unknown"


# ── pages ───────────────────────────────────────────────────────────────────────────────────────────────────────

def pages(the_map: Any, upto: Optional[int] = None, unit: Optional[str] = None,
          url: Optional[str] = None) -> List[Dict[str, Any]]:
    """Page addresses `[{n, url}]` from 1 to `upto` (default: the last page seen at scan time), built from the first
    pager with an address pattern (of `unit`, if given) for `url` (default: the map's address). Empty without one."""
    if url is None:
        url = (_raw_map(the_map).get("page") or {}).get("url")
    for p in hints(the_map)["pagination"]:
        if unit is not None and p["unit"] != unit:
            continue
        if not p["url_template"]:
            continue
        pattern = {"template": p["url_template"], "first": p["first"], "step": p["step"]}
        last = upto if upto is not None else (p["last_linked_page"] or 1)
        out = [{"n": n, "url": page_url(pattern, n, url)} for n in range(1, last + 1)]
        return [x for x in out if x["url"]]
    return []

def _readiness(raw: Mapping[str, Any], access: Mapping[str, Any],
               baselines: Mapping[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Any], List[Any]]:
    """Per unit set: readiness hints, pagers, and whether the scan found it (and which fields) in the plain HTML."""
    ready: List[Dict[str, Any]] = []
    pagination: List[Dict[str, Any]] = []
    in_raw: List[Any] = []
    missing: List[Any] = []
    for key, _kind, lst, sets in _units(raw):
        for s in sets:
            uid = s.get("set_id") or s.get("record_id")
            a = access.get(uid)
            a = a if isinstance(a, Mapping) else {}
            fields_missing = a.get("raw_missing_fields") if isinstance(a.get("raw_missing_fields"), list) else None
            in_raw.append(a.get("in_raw_html"))
            missing.append(fields_missing)
            b = _m(baselines.get(uid))
            record = _combine(lst.get("list_selector") if lst else None,
                              s.get("record_selector") if lst else s.get("selector"))
            grew = a.get("grew_on_scroll") if lst and isinstance(a.get("grew_on_scroll"), bool) else None
            ready.append({"unit": key, "in_raw_html": a.get("in_raw_html"), "raw_missing_fields": fields_missing,
                          "grew_on_scroll": grew,
                          "selector": record, "filled_selector": _filled(record, s, b),
                          "expected_records": b.get("record_count") if lst else b.get("match_count")})
        if lst:
            counts = [_m(baselines.get(s.get("set_id"))) for s in sets]
            for i, p in enumerate(lst.get("paginations") or []):
                if not isinstance(p, Mapping):
                    continue
                pattern = _m(p.get("url_pattern"))
                pagination.append({"unit": key, "kind": p.get("kind"), "url_template": pattern.get("template"),
                                   "first": pattern.get("first"), "step": pattern.get("step"),
                                   "last_linked_page": _last_linked(counts, i)})
    return ready, pagination, in_raw, missing
