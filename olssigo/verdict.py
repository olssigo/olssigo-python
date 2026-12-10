"""The verdict (is the map still right for this page?) and bot-protection evidence.

Each unit gets one word, `blocked` > `stale` > `degraded` > `ok`, with its reasons and one `ReasonKind` per reason —
made together here, never read back from the sentence; a page's word is the worst of its units'. Unknown values are
never compared.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, NamedTuple, Optional, Tuple

from olssigo.constants import ReasonKind as K

ORDER = ("ok", "degraded", "stale", "blocked")
BLOCKED_STATUS = (403, 429, 503)
MAX_REASONS = 20
KEY_CHARS = 40

#: One reason: its kind and its sentence (the sentence is the rule table's).
Reason = Tuple[K, str]


class Judged(NamedTuple):
    """One unit's verdict, its reasons (the rule table's sentences) and their kinds, in the same order."""
    word: str
    reasons: List[str]
    kinds: List[K]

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


def other_page(baseline: Mapping[str, Any], before: Mapping[str, Any], after: Mapping[str, Any],
               thresholds: Mapping[str, float], single: bool) -> List[Reason]:
    """The `blocked` reason when the page read is not the map's page (a block, check, sign-in or maintenance screen),
    for a unit that already has a stale reason. ① The page shrank: its elements (body and below) against the map's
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
        return [(K.PAGE_SHRANK, f"page elements {size} -> {elements}")] if elements < size * ratio else []
    records = _count(baseline.get("record_count"))
    if rendered and not single and records is not None and elements < records:
        return [(K.PAGE_SMALLER_THAN_RECORDS, f"page elements {elements} < records {records}")]
    return []


def judge(baseline: Mapping[str, Any], observed: Mapping[str, Any], before: Mapping[str, Any], after: Mapping[str, Any],
          thresholds: Mapping[str, float], single: bool = False, counts: bool = True) -> Judged:
    """(verdict, reasons, kinds) for one unit. `counts=False` (page 2 and later) skips the record-count comparison,
    since a last page has fewer records by nature; zero records, empty fields and shapes still count."""
    baseline = baseline or {}
    observed = observed or {}
    stale: List[Reason] = []
    degraded: List[Reason] = []

    # stale
    if single:
        count = _num(observed.get("match_count"))
        if count is not None and count == 0 and _num(baseline.get("match_count")) != 0:
            stale.append((K.RECORD_NOT_FOUND, "record not found"))
        elif count is not None and count >= 2:
            stale.append((K.RECORD_MATCHED_MANY, f"record matched {int(count)}"))
    else:
        if _num(observed.get("list_count")) == 0 and _num(baseline.get("list_count")) != 0:
            stale.append((K.NO_LISTS, "no lists matched"))
        count = _num(observed.get("record_count"))
        if count is not None and count == 0 and _num(baseline.get("record_count")) != 0:
            stale.append((K.NO_RECORDS, "no records matched"))
    if observed.get("all_empty") is True:
        stale.append((K.EVERY_FIELD_EMPTY, "every field empty"))
    b_fields = baseline.get("fields") or {}
    o_fields = observed.get("fields") or {}
    judged = [k for k, b in b_fields.items() if isinstance(b, Mapping) and (_rate(b) or 0) > 0 and _num(o_fields.get(k)) is not None]  # noqa: E501
    emptied = [k for k in judged if _num(o_fields[k]) >= 1.0]  # type: ignore[operator]
    if judged and emptied and len(emptied) / len(judged) >= thresholds["stale_field_share"]:
        stale.append((K.FIELDS_EMPTY, f"{len(emptied)} of {len(judged)} fields empty"))
    b_count = _num(baseline.get("match_count" if single else "record_count"))
    o_count = _num(observed.get("match_count" if single else "record_count"))
    b_hash, o_hash = baseline.get("structure_hash"), observed.get("structure_hash")
    shape_changed = isinstance(b_hash, str) and isinstance(o_hash, str) and b_hash != o_hash
    if not single and shape_changed and b_count is not None and o_count is not None and o_count < b_count:
        stale.append((K.STRUCTURE_CHANGED, "structure changed"))

    # degraded
    if counts and not single and b_count and o_count is not None and o_count > 0:
        ratio = o_count / b_count
        if ratio < thresholds["record_ratio_low"]:
            degraded.append((K.FEWER_RECORDS, f"records {int(b_count)} -> {int(o_count)}"))
        if shape_changed and ratio > thresholds["record_ratio_high"]:
            degraded.append((K.MORE_RECORDS, f"more records {int(b_count)} -> {int(o_count)}"))
    shapes = observed.get("shapes") or {}
    same = observed.get("same_values") or {}
    for k, b in b_fields.items():
        if not isinstance(b, Mapping):
            continue
        miss = _num(o_fields.get(k))
        if field_emptied(_rate(b), miss, None if single else _num(observed.get("row_count")), thresholds):
            degraded.append((K.FIELD_MISS, f"field {_key(k)} miss {miss:.2f}"))
        was, now = b.get("shape"), shapes.get(k)
        if isinstance(was, Mapping) and isinstance(now, Mapping):
            if any((part, was.get(part), now.get(part)) in _JUMPS for part in ("digits", "length")):
                degraded.append((K.FIELD_SHAPE, f"field {_key(k)} shape changed"))
        if b.get("same_in_all") is False and same.get(k) is True:
            degraded.append((K.FIELD_SAME, f"field {_key(k)} same in all rows"))
    hashes = observed.get("hashes") or {}
    for group, word, field in (("headers", "header", "text_hash"), ("fields", "label", "label_hash"),
                               ("headings", "heading", "label_hash"), ("actions", "action", "label_hash")):
        for k, b in (baseline.get(group) or {}).items():
            was = b.get(field) if isinstance(b, Mapping) else None
            now = (hashes.get(group) or {}).get(k)
            if isinstance(was, str) and isinstance(now, str) and was != now:
                degraded.append((K.TEXT_CHANGED, f"{word} {_key(str(k))} changed"))
    r_before, r_after = _get(before, "fetch", "js_rendered"), _get(after, "fetch", "js_rendered")
    if isinstance(r_before, bool) and isinstance(r_after, bool) and r_before != r_after:
        degraded.append((K.RENDERING_CHANGED, "rendering changed"))
    pagers = baseline.get("paginations") or {}
    if _num(observed.get("pagers_found")) == 0 and any(
            (_num(_get(p, "last_linked_page")) or 0) >= thresholds["pager_min_pages"] for p in pagers.values()):
        degraded.append((K.PAGER_GONE, "pager gone"))

    # blocked
    blocked: List[Reason] = []
    if _get(after, "permission", "robots", "disallowed") is True and _get(before, "permission", "robots", "disallowed") is not True:  # noqa: E501
        blocked.append((K.ROBOTS, "robots.txt now disallows"))
    if _get(after, "identity", "session", "required") is True and _get(before, "identity", "session", "required") is not True:  # noqa: E501
        blocked.append((K.SIGN_IN, "sign-in now required"))
    if stale and _get(after, "network", "antibot", "detected") is True and \
            _get(before, "network", "antibot", "detected") is not True:
        blocked.append((K.BOT_PROTECTION, "bot protection appeared"))
    blocked.extend(other_page(baseline, before, after, thresholds, single) if stale else [])
    status = _get(after, "fetch", "status")
    if status in BLOCKED_STATUS:
        blocked.append((K.HTTP_STATUS, f"http {status}"))

    reasons = (blocked + stale + degraded)[:MAX_REASONS]
    word = "blocked" if blocked else "stale" if stale else "degraded" if degraded else "ok"
    return Judged(word, [text for _, text in reasons], [kind for kind, _ in reasons])


def worst(words: Iterable[str]) -> str:
    words = list(words)
    return max(words, key=ORDER.index) if words else "ok"
