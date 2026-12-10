"""Keep what you need across many pages — one condition for every page, no list keys.

    pip install olssigo requests
    python keep_by_condition.py

The SDK reads what is on in each map; turning a list on or off is done in the extension. When the same rule should
hold for hundreds of pages ("lists with a title, enough rows, titles mostly filled"), write it once against the facts
the map and the read give, and let it choose per page. The numbers below are examples — set your own.

It chooses twice. Before reading, from the scan's numbers (`olssigo.schema(m)`): only those units are read
(`read(units=…)`), so a part of the page you never use cannot make it `stale`. After reading, from this read's numbers
(`page.units`): a unit chosen may hold too few rows this time. No list key is written down — a key belongs to one map,
and a rescan or a unit turned off in the extension would break a list of keys.
"""

from __future__ import annotations

import json
import sys

import requests

from olssigo import Olssigo, UnitKind, Verdict

API_KEY = "olg_..."
GROUP = "grp_city"                       # a group id from the console, or "default" — maps() loads only that group
#: The condition — examples only.
MIN_ROWS = 5                 # rows read this time
MIN_TITLE_FILL = 0.8         # share of those rows with a title
MIN_WIDTH_SHARE = 0.5        # share of the page's width at the scan (where the map knows)
SMALL_IMAGES = ("icon", "avatar")


def titles_of(fields):
    return [key for key, f in fields.items() if f["role"] == "title"]


def wide_enough(place):
    """Half the page's width or more when the page was scanned — a hint from that window, not where it is now. A map
    made before places were kept has none, and passes."""
    share = place.width_share if place else None
    return share is None or share >= MIN_WIDTH_SHARE


def wanted(unit):
    """A list with a title field, at least `MIN_ROWS` records this time, its titles filled in most of them and wide
    enough at the scan."""
    titles = titles_of(unit.fields)
    return (unit.kind == UnitKind.LIST and bool(titles) and (unit.records_now or 0) >= MIN_ROWS
            and all((unit.fields[key]["fill_now"] or 0) >= MIN_TITLE_FILL for key in titles)
            and wide_enough(unit.place))


def wanted_at_scan(unit):
    """The same condition on the scan's numbers (`olssigo.schema(m)` — a `SchemaUnit`): a list with a title field,
    enough records and wide enough when the page was scanned."""
    return (unit.kind == UnitKind.LIST and (unit.expected_records or 0) >= MIN_ROWS
            and any(f["role"] == "title" for f in unit.fields) and wide_enough(unit.place))


def chosen(olssigo, m):
    """Before reading: the units of this page's map to read — no request."""
    return [unit for unit in olssigo.schema(m).units if wanted_at_scan(unit)]


def tables(olssigo):
    """Before reading: the tables the same condition will fill, without columns that held one value everywhere or only
    small images."""
    out = []
    for m in olssigo.maps(group=GROUP):
        for unit in chosen(olssigo, m):
            columns = [f["key"] for f in unit.fields
                       if f["same_in_all"] is not True and f["image_size"] not in SMALL_IMAGES]
            out.append((m.page_id, unit.list_key, columns))
    return out


def save(page_id, rows):
    """Your storage."""
    for row in rows:
        sys.stdout.write(json.dumps({"page": page_id, "row": row}, ensure_ascii=False) + "\n")


def log(*what):
    sys.stderr.write(" ".join(str(w) for w in what) + "\n")


def collect(olssigo, m):
    """One page: read only the units chosen from the scan, keep those that meet the condition this time, and judge
    the page by those alone. None when no unit met it at the scan — nothing to read."""
    units = chosen(olssigo, m)
    if not units:
        log(m.alias or m.page_id, "no list meets the condition at the scan — nothing to read")
        return None
    html = requests.get(m.url, timeout=30).text
    page = olssigo.read(html, m.url, map=m, units=units)   # the units not chosen are not read: no stale from them
    kept = [unit for unit in page.units if wanted(unit)]   # this read's numbers — the scan's chose what to read
    verdict = page.verdict_for(kept)
    if verdict in (Verdict.OK, Verdict.DEGRADED):
        for unit in kept:
            save(page.page_id, unit.rows())
    elif verdict == Verdict.STALE:
        log(m.alias or m.page_id, "nothing kept fits — rescan it in the extension, or olssigo.rebuild(...)")
    else:
        log(m.alias or m.page_id, verdict, page.reasons)
    return verdict


def make():
    return Olssigo(api_key=API_KEY)


def run(olssigo):
    return [collect(olssigo, m) for m in olssigo.maps(group=GROUP)]


if __name__ == "__main__":
    kit = make()
    for table in tables(kit):
        log("table", *table)
    run(kit)
