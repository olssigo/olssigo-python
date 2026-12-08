"""Keep what you need across many pages — one condition for every page, no list keys.

    pip install olssigo requests
    python keep_by_condition.py

The SDK reads what is on in each map; turning a list on or off is done in the extension. When the same rule should
hold for hundreds of pages ("lists with a title, enough rows, titles mostly filled"), write it once against the facts
the map and the read give, and let it choose per page. The numbers below are examples — set your own.
"""

from __future__ import annotations

import json
import sys

import requests

from olssigo import Olssigo, UnitKind, Verdict

API_KEY = "olg_..."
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


def tables(olssigo):
    """Before reading: the tables the same condition will fill — a list with a title field, enough records and wide
    enough at scan time, without columns that held one value everywhere or only small images."""
    out = []
    for m in olssigo.maps():
        for unit in olssigo.schema(m).units:
            if unit.kind != UnitKind.LIST or (unit.expected_records or 0) < MIN_ROWS:
                continue
            if not any(f["role"] == "title" for f in unit.fields) or not wide_enough(unit.place):
                continue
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
    """One page: keep the lists that meet the condition, and judge the page by those alone — a side list you do not
    keep may break without making the page `stale`."""
    html = requests.get(m.url, timeout=30).text
    page = olssigo.read(html, m.url, map=m)
    kept = [unit for unit in page.units if wanted(unit)]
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
    return [collect(olssigo, m) for m in olssigo.maps()]


if __name__ == "__main__":
    kit = make()
    for table in tables(kit):
        log("table", *table)
    run(kit)
