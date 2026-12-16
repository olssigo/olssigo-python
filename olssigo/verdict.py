"""The verdict (is the map still right for this page?) and bot-protection evidence.

Each unit gets one word, `blocked` > `stale` > `degraded` > `ok`, with its problems — each a `Problem` made with its
kind, area, field and numbers, never read back from the sentence; a page's word is the worst of its units'. With a
core (`Rules(core=…)`), a problem about a field or an area outside it is kept apart (`outside_core`) and gives no word.
Unknown values are never compared.
"""

from __future__ import annotations

from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional

from olssigo.constants import Area as A
from olssigo.constants import ProblemKind as K
from olssigo.problems import Problem

ORDER = ("ok", "degraded", "stale", "blocked")
BLOCKED_STATUS = (403, 429, 503)
MAX_REASONS = 20
KEY_CHARS = 40

#: Problems about the list itself: they count whatever the core says.
ALWAYS = frozenset({K.NO_LISTS, K.NO_RECORDS, K.RECORD_NOT_FOUND, K.RECORD_MATCHED_MANY, K.EVERY_FIELD_EMPTY,
                    K.FEWER_RECORDS, K.MORE_RECORDS})
#: The areas `core=` may name — the others always count.
CORE_AREAS = frozenset({A.LABEL, A.HEADER, A.HEADING, A.ACTION, A.PAGER, A.RENDERING})


class Core(NamedTuple):
    """What counts for a unit: its core field keys and the core areas. No field keys: every field counts."""
    fields: FrozenSet[str]
    areas: FrozenSet[A]


def core_for(core: Optional[Core], keys: Iterable[str]) -> Optional[Core]:
    """The core that applies to a unit with the field keys `keys`: None (everything counts) when there is no core,
    or when it names field keys and none of them is in this unit — a map without them is judged as before."""
    if core is None or not (core.fields or core.areas):
        return None
    have = set(keys)
    mine = frozenset(k for k in core.fields if k in have)
    if core.fields and not mine:
        return None
    return Core(mine, core.areas)


def counts(problem: Problem, core: Optional[Core]) -> bool:
    """Whether `problem` counts toward the word under `core`."""
    if core is None or problem.kind is None or problem.kind in ALWAYS or problem.area in (A.RECORDS, A.RESPONSE):
        return True
    if problem.kind is K.FIELDS_EMPTY:                   # counted over the core fields already (`judge`)
        return True
    if problem.area is A.FIELD:
        return not core.fields or problem.field in core.fields
    return problem.area in core.areas


class Judged(NamedTuple):
    """One unit's verdict, the problems that gave it and those kept apart by the core, in the rule table's order."""
    word: str
    problems: List[Problem]
    outside: List[Problem]

    @property
    def reasons(self) -> List[str]:
        return [p.text for p in self.problems]

    @property
    def kinds(self) -> List[Optional[K]]:
        return [p.kind for p in self.problems]

#: Each vendor's evidence, as the browser extension uses it: script addresses, cookie prefixes, headers, page text.
VENDORS: List[Dict[str, Any]] = [
    {"name": "cloudflare", "scripts": ["challenges.cloudflare.com", "/cdn-cgi/challenge-platform/"],
     "cookies": ["__cf_bm", "cf_clearance", "__cfruid"], "headers": [["cf-mitigated", ""]],
     "body": ["/cdn-cgi/challenge-platform/", "cf-browser-verification"]},
    {"name": "akamai", "scripts": ["/akam/"], "cookies": ["_abck", "ak_bmsc", "bm_sz", "bm_sv"], "headers": [], "body": []},  # noqa: E501
    {"name": "imperva", "scripts": ["/_Incapsula_Resource"], "cookies": ["incap_ses_", "visid_incap_", "reese84"],
     "headers": [["x-iinfo", ""]], "body": ["_Incapsula_Resource"]},
    {"name": "perimeterx", "scripts": ["px-cdn.net", "px-cloud.net", "perimeterx.net", "/px/client/"],
     "cookies": ["_pxhd", "_pxvid", "_px3", "pxcts"], "headers": [], "body": ["px-captcha"]},
    {"name": "datadome", "scripts": ["datadome.co"], "cookies": ["datadome"], "headers": [["x-datadome", ""], ["x-dd-b", ""]],  # noqa: E501
     "body": ["captcha-delivery.com"]},
    {"name": "kasada", "scripts": ["/ips.js"], "cookies": ["KP_UIDz"], "headers": [["x-kpsdk-ct", ""]], "body": []},
    {"name": "aws-waf", "scripts": ["awswaf.com"], "cookies": ["aws-waf-token"], "headers": [["x-amzn-waf-action", ""]],
     "body": ["awswaf.com"]},
]


def _cookie_names(headers: Mapping[str, Any]) -> List[str]:
    names: List[str] = []
    for name, value in headers.items():
        if not isinstance(name, str) or name.lower() not in ("set-cookie", "cookie"):
            continue
        values = value if isinstance(value, (list, tuple)) else [value]
        for v in values:
            if not isinstance(v, str):
                continue
            # Set-Cookie: one cookie per header (folded ones are split on ", " before a name=); Cookie: "a=1; b=2".
            parts = v.split(";") if name.lower() == "cookie" else [p.split(";", 1)[0] for p in v.split("\n")]
            for part in parts:
                n = part.split("=", 1)[0].strip()
                if n:
                    names.append(n)
    return names


def vendors_seen(script_srcs: Iterable[str], body: str, headers: Optional[Mapping[str, Any]] = None) -> List[str]:
    """The vendors whose evidence shows: script addresses and page text from the HTML, headers and cookies only when
    the caller gave the response headers."""
    srcs = [s for s in script_srcs if isinstance(s, str)]
    lower = {k.lower(): v for k, v in (headers or {}).items() if isinstance(k, str)}
    cookies = _cookie_names(headers or {})
    out: List[str] = []
    for v in VENDORS:
        hit = any(any(mark in s for s in srcs) for mark in v["scripts"]) or any(mark in body for mark in v["body"])
        hit = hit or any(any(c.startswith(prefix) for c in cookies) for prefix in v["cookies"])
        for name, part in v["headers"]:
            got = lower.get(name)
            if got is not None and (part == "" or part in str(got)):
                hit = True
        if hit:
            out.append(v["name"])
    return out


# ── the verdict ─────────────────────────────────────────────────────────────────────────────────────────────────

def _get(d: Any, *path: str) -> Any:
    for p in path:
        if not isinstance(d, Mapping):
            return None
        d = d.get(p)
    return d


def _num(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _key(k: str) -> str:
    return k[:KEY_CHARS]


_JUMPS = {("digits", "none", "most"), ("digits", "most", "none"), ("length", "short", "long"), ("length", "long", "short")}  # noqa: E501


def _shape_moved(was: Any, now: Any) -> Optional[bool]:
    """Whether every value's step is now far from the scan's shape — one value still near it means the field still
    reads what it did (a pinned notice among numbered posts is not a broken field). None when either side is unknown."""
    if not isinstance(was, Mapping) or not isinstance(now, list) or not now:
        return None
    return all(isinstance(step, Mapping) and any((part, was.get(part), step.get(part)) in _JUMPS
                                                 for part in ("digits", "length")) for step in now)


def _rate(b: Mapping[str, Any]) -> Optional[float]:
    v = _num(b.get("value_rate"))
    return v if v is not None else _num(b.get("match_rate"))


def field_emptied(rate: Optional[float], miss: Optional[float], count: Optional[float],
                  thresholds: Mapping[str, float]) -> bool:
    """Whether a field came back empty: it empties `field_drop` more often than at scan time, or it has no value at all
    while the scan's share times the records read now (`count` — the unit's rows, None when unknown) expects
    `field_empty_min_expected` or more (equal counts). Unknown values are never compared."""
    if miss is None or rate is None:
        return False
    if miss - (1 - rate) > thresholds["field_drop"]:
        return True
    least = thresholds.get("field_empty_min_expected")
    return miss >= 1 and rate > 0 and count is not None and least is not None and rate * count >= least


def _count(v: Any) -> Optional[int]:
    """A whole number 0 or more, else None (unknown)."""
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _p(kind: K, area: A, text: str, field: Optional[str] = None, before: Any = None, now: Any = None) -> Problem:
    """A problem; `before` · `now` as given — counts are whole numbers, shares are fractions."""
    return Problem(kind, area, text, field, before, now)


def other_page(baseline: Mapping[str, Any], before: Mapping[str, Any], after: Mapping[str, Any],
               thresholds: Mapping[str, float], single: bool) -> List[Problem]:
    """The `blocked` problem when the page read is not the map's page (a block, check, sign-in or maintenance screen),
    for a unit that already has a stale problem. ① The page shrank: its elements (body and below) against the map's
    size of the same kind — a rendered read against `rendered_elements` (`rendered_shrink_ratio`), a plain one against
    `raw_elements` (`page_shrink_ratio`). ② With no size to compare, a rendered page has fewer elements than the
    records the list had at scan time (counted on a rendered page — a plain shell of a script-drawn list is smaller
    and still the page). Unknown values are never compared."""
    elements = _count(_get(after, "fetch", "elements"))
    if elements is None:
        return []
    rendered = _get(after, "fetch", "rendered") is True
    size = _count(_get(before, "fetch", "rendered_elements" if rendered else "raw_elements"))
    if size is not None:
        ratio = thresholds["rendered_shrink_ratio" if rendered else "page_shrink_ratio"]
        return [_p(K.PAGE_SHRANK, A.RESPONSE, f"page elements {size} -> {elements}", before=size, now=elements)] \
            if elements < size * ratio else []
    records = _count(baseline.get("record_count"))
    if rendered and not single and records is not None and elements < records:
        return [_p(K.PAGE_SMALLER_THAN_RECORDS, A.RESPONSE, f"page elements {elements} < records {records}",
                   before=records, now=elements)]
    return []


def _fields_empty(judged: List[str], emptied: List[str], thresholds: Mapping[str, float]) -> Optional[Problem]:
    if judged and emptied and len(emptied) / len(judged) >= thresholds["stale_field_share"]:
        return _p(K.FIELDS_EMPTY, A.FIELD, f"{len(emptied)} of {len(judged)} fields empty", before=len(judged),
                  now=len(emptied))
    return None


def judge(baseline: Mapping[str, Any], observed: Mapping[str, Any], before: Mapping[str, Any], after: Mapping[str, Any],
          thresholds: Mapping[str, float], single: bool = False, counts_records: bool = True,
          core: Optional[Core] = None) -> Judged:
    """(verdict, problems, problems outside the core) for one unit. `counts_records=False` (page 2 and later) skips the
    record-count comparison, since a last page has fewer records by nature; zero records, empty fields and shapes
    still count. `core` is what counts for this unit (`core_for`) — None: everything."""
    baseline = baseline or {}
    observed = observed or {}
    stale: List[Problem] = []
    degraded: List[Problem] = []
    outside: List[Problem] = []

    # stale
    if single:
        count = _num(observed.get("match_count"))
        if count is not None and count == 0 and _num(baseline.get("match_count")) != 0:
            stale.append(_p(K.RECORD_NOT_FOUND, A.RECORDS, "record not found", now=0))
        elif count is not None and count >= 2:
            stale.append(_p(K.RECORD_MATCHED_MANY, A.RECORDS, f"record matched {int(count)}", now=int(count)))
    else:
        if _num(observed.get("list_count")) == 0 and _num(baseline.get("list_count")) != 0:
            stale.append(_p(K.NO_LISTS, A.RECORDS, "no lists matched"))
        count = _num(observed.get("record_count"))
        if count is not None and count == 0 and _num(baseline.get("record_count")) != 0:
            stale.append(_p(K.NO_RECORDS, A.RECORDS, "no records matched"))
    if observed.get("all_empty") is True:
        stale.append(_p(K.EVERY_FIELD_EMPTY, A.FIELD, "every field empty"))
    b_fields = baseline.get("fields") or {}
    o_fields = observed.get("fields") or {}
    judged = [k for k, b in b_fields.items() if isinstance(b, Mapping) and (_rate(b) or 0) > 0 and _num(o_fields.get(k)) is not None]  # noqa: E501
    emptied = [k for k in judged if _num(o_fields[k]) >= 1.0]  # type: ignore[operator]
    every = _fields_empty(judged, emptied, thresholds)
    if core is not None and core.fields:
        mine = _fields_empty([k for k in judged if k in core.fields], [k for k in emptied if k in core.fields],
                             thresholds)
        if mine is not None:
            stale.append(mine)
        if every is not None and (mine is None or every.text != mine.text):
            outside.append(every)
    elif every is not None:
        stale.append(every)
    b_count = _num(baseline.get("match_count" if single else "record_count"))
    o_count = _num(observed.get("match_count" if single else "record_count"))
    b_hash, o_hashes = baseline.get("structure_hash"), observed.get("structure_hashes")
    shape_gone = isinstance(b_hash, str) and isinstance(o_hashes, list) and bool(o_hashes) and b_hash not in o_hashes

    # degraded
    if counts_records and not single and b_count and o_count is not None and o_count > 0:
        ratio = o_count / b_count
        if ratio < thresholds["record_ratio_low"]:
            degraded.append(_p(K.FEWER_RECORDS, A.RECORDS, f"records {int(b_count)} -> {int(o_count)}",
                               before=int(b_count), now=int(o_count)))
        if shape_gone and ratio > thresholds["record_ratio_high"]:
            degraded.append(_p(K.MORE_RECORDS, A.RECORDS, f"more records {int(b_count)} -> {int(o_count)}",
                               before=int(b_count), now=int(o_count)))
    shapes = observed.get("shapes") or {}
    same = observed.get("same_values") or {}
    for k, b in b_fields.items():
        if not isinstance(b, Mapping):
            continue
        miss = _num(o_fields.get(k))
        rate = _rate(b)
        if field_emptied(rate, miss, None if single else _num(observed.get("row_count")), thresholds):
            degraded.append(_p(K.FIELD_MISS, A.FIELD, f"field {_key(k)} miss {miss:.2f}", field=k,
                               before=round(1 - rate, 4) if rate is not None else None, now=miss))
        moved = _shape_moved(b.get("shape"), shapes.get(k))
        if moved:
            degraded.append(_p(K.FIELD_SHAPE, A.FIELD, f"field {_key(k)} shape changed", field=k))
        if b.get("same_in_all") is False and same.get(k) is True and moved is not False:
            degraded.append(_p(K.FIELD_SAME, A.FIELD, f"field {_key(k)} same in all rows", field=k))
    hashes = observed.get("hashes") or {}
    for group, word, area, field in (("headers", "header", A.HEADER, "text_hash"),
                                     ("fields", "label", A.LABEL, "label_hash"),
                                     ("headings", "heading", A.HEADING, "label_hash"),
                                     ("actions", "action", A.ACTION, "label_hash")):
        for k, b in (baseline.get(group) or {}).items():
            was = b.get(field) if isinstance(b, Mapping) else None
            now = (hashes.get(group) or {}).get(k)
            if isinstance(was, str) and isinstance(now, str) and was != now:
                degraded.append(_p(K.TEXT_CHANGED, area, f"{word} {_key(str(k))} changed",
                                   field=str(k) if area is A.LABEL else None))
    r_before, r_after = _get(before, "fetch", "js_rendered"), _get(after, "fetch", "js_rendered")
    if isinstance(r_before, bool) and isinstance(r_after, bool) and r_before != r_after:
        degraded.append(_p(K.RENDERING_CHANGED, A.RENDERING, "rendering changed", before=int(r_before),
                           now=int(r_after)))
    pagers = baseline.get("paginations") or {}
    if _num(observed.get("pagers_found")) == 0 and any(
            (_num(_get(p, "last_linked_page")) or 0) >= thresholds["pager_min_pages"] for p in pagers.values()):
        degraded.append(_p(K.PAGER_GONE, A.PAGER, "pager gone"))

    if core is not None:
        outside += [p for p in stale + degraded if not counts(p, core)]
        stale = [p for p in stale if counts(p, core)]
        degraded = [p for p in degraded if counts(p, core)]

    # blocked
    blocked: List[Problem] = []
    if _get(after, "permission", "robots", "disallowed") is True and _get(before, "permission", "robots", "disallowed") is not True:  # noqa: E501
        blocked.append(_p(K.ROBOTS, A.RESPONSE, "robots.txt now disallows"))
    if _get(after, "identity", "session", "required") is True and _get(before, "identity", "session", "required") is not True:  # noqa: E501
        blocked.append(_p(K.SIGN_IN, A.RESPONSE, "sign-in now required"))
    if stale and _get(after, "network", "antibot", "detected") is True and \
            _get(before, "network", "antibot", "detected") is not True:
        blocked.append(_p(K.BOT_PROTECTION, A.RESPONSE, "bot protection appeared"))
    blocked.extend(other_page(baseline, before, after, thresholds, single) if stale else [])
    status = _get(after, "fetch", "status")
    if status in BLOCKED_STATUS:
        blocked.append(_p(K.HTTP_STATUS, A.RESPONSE, f"http {status}", now=status))

    problems = (blocked + stale + degraded)[:MAX_REASONS]
    word = "blocked" if blocked else "stale" if stale else "degraded" if degraded else "ok"
    return Judged(word, problems, outside[:MAX_REASONS])


def worst(words: Iterable[str]) -> str:
    words = list(words)
    return max(words, key=ORDER.index) if words else "ok"
