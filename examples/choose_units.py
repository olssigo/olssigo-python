"""One rule for every page — choose the units to read from what the scan saw, no unit keys in your code.

    pip install olssigo requests
    python choose_units.py

When the same rule should hold for hundreds of pages ("lists with a title, enough rows, wide on the page"), write it
once against the facts each map gives (`page.scan`) and let it choose per page. Only those units are read
(`read(units=…)`), so a part of the page you never use cannot make it `stale`. No unit key is written down — a key
belongs to one map, and a rescan or a unit turned off in the extension would break a list of keys. The numbers below
are examples — set your own.
"""

from __future__ import annotations

import json
import sys

import requests

from olssigo import FieldRules, Olssigo, Rules, SmallImages, UnitKind

API_KEY = "olg_..."
GROUP = "grp_..."                        # your group ID (group menu · Copy group ID), or "default"
#: Small images and values the same in every record stay out of the rows — for every page, whatever its map says.
RULES = Rules(fields=FieldRules(small_images=SmallImages.AVATARS, constant_fields=True))
#: The rule — examples only.
MIN_ROWS = 5                 # records at the scan
MIN_WIDTH_SHARE = 0.5        # share of the page's width at the scan (where the map knows)


def wanted(unit):
    """A list with a title field, enough records and wide enough when the page was scanned (a `ScanUnit`). A map
    made before places were kept has none, and passes."""
    share = unit.place.width_share if unit.place else None
    return (unit.kind == UnitKind.LIST and (unit.expected_records or 0) >= MIN_ROWS
            and any(f["role"] == "title" and not f["off"] for f in unit.fields)
            and (share is None or share >= MIN_WIDTH_SHARE))


def chosen(page):
    """The units of this page to read — no request."""
    return [unit for unit in page.scan.units if wanted(unit)]


def tables(pages):
    """Before reading: the tables the rule will fill — (Page ID, unit key, columns), the fields that are on."""
    return [(page.id, unit.key, [f["key"] for f in unit.fields if not f["off"]])
            for page in pages for unit in chosen(page)]


def save(page, rows):
    """Your storage."""
    for row in rows:
        sys.stdout.write(json.dumps({"page": page.id, "row": row}, ensure_ascii=False) + "\n")


def log(*what):
    sys.stderr.write(" ".join(str(w) for w in what) + "\n")


def collect(page):
    """One page: read only the units chosen. None when no unit meets the rule — nothing is fetched."""
    units = chosen(page)
    if not units:
        log(page.name or page.id, "no list meets the rule — nothing to read")
        return None
    reading = page.read(requests.get(page.url, timeout=30), units=units)
    save(page, reading.rows())                               # the chosen units that read (ok · degraded)
    if not reading.usable:
        log(page.name or page.id, reading.verdict, [p.text for p in reading.problems])
    return reading.verdict


def load(olssigo):
    return olssigo.group(GROUP, rules=RULES)


def run(pages):
    return [collect(page) for page in pages]


if __name__ == "__main__":
    pages = load(Olssigo(api_key=API_KEY))
    for table in tables(pages):
        log("table", *table)
    run(pages)
