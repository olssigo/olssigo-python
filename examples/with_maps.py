"""Olssigo where the addresses come from your maps — the pages you scanned in the extension are the page list.

    pip install olssigo requests
    python with_maps.py

Scan a new page in the extension into the group, and this script collects it from its next run without a change.
The loop, the fetching and the storing stay yours. `PAGES` holds the few pages that need another setting — by the
page's alias (or its Page ID), never by an address; the SDK applies them by itself to that page's reads and
rebuilds. Every other page takes the defaults given to `Olssigo(...)`.

It stores the rows of the units that read, also on a page that is stale because of one broken unit. A rebuild fixes
only the units that do not read. One still `pending` needs nothing: the next run's `rebuild()` picks it up (for three
days — a script run less often gives `wait`). A rebuilt map that is not adopted comes back the same way, then the page
is rebuilt, and charged, again: this script adopts what is `ready`.
"""

from __future__ import annotations

import hashlib
import json
import sys

import requests

from olssigo import AdviceKind, AutoReplace, Olssigo, PageOptions, RebuildStatus

API_KEY = "olg_..."
GROUP = "grp_city"                       # a group id from the console, or "default"
#: The pages with their own settings. `extra` is yours — this script reads `pages` from it.
PAGES = [
    PageOptions("Notices", spares=False, auto_replace=AutoReplace.ALWAYS, extra={"pages": 1}),
]


#: The columns that never change, per list — your choice of what makes two rows the same (lists not named here use
#: their link when it is a real address, else every column). Leave out columns that change by themselves (views).
STABLE_COLUMNS = {}


def key_of(page_id, row):
    """Yours to choose — the SDK gives no row identity."""
    columns = STABLE_COLUMNS.get(row["list_key"])
    link = row.get("link")
    if columns:
        stable = json.dumps([row.get(c) for c in columns], ensure_ascii=False)
    elif isinstance(link, str) and link.startswith(("http://", "https://")):
        stable = link
    else:
        stable = json.dumps({k: v for k, v in row.items() if k != "list_key"}, sort_keys=True, ensure_ascii=False)
    return [page_id, row["list_key"], hashlib.sha256(stable.encode("utf-8")).hexdigest()[:16]]


def upsert(page_id, row):
    """Your storage — one row per key: reading again updates, a new post adds."""
    sys.stdout.write(json.dumps({"key": key_of(page_id, row), "row": row}, ensure_ascii=False) + "\n")


def log(*what):
    sys.stderr.write(" ".join(str(w) for w in what) + "\n")


def collect(olssigo, m, rebuild_with=None):
    """One page of the list — `m` is a line of `olssigo.maps()`."""
    name = m.alias or m.page_id
    html = requests.get(m.url, timeout=30).text
    page = olssigo.read(html, m.url, map=m)                       # this page's map, this page's PageOptions
    for row in page.records():                                    # the units that read (ok · degraded)
        upsert(page.page_id, row)
    if page.advice and page.advice[0].kind == AdviceKind.RESCAN and rebuild_with is not None:   # stale
        result = olssigo.rebuild(rebuild_with(m.url), map=m)      # a browser tab on the page
        if result.status == RebuildStatus.READY:                  # not adopted, it comes back, then is rebuilt again
            result = olssigo.adopt(result)
        # `pending`: nothing to keep — the next run's rebuild() picks it up.
        log(name, "rebuild", result.status, result.reason or "", result.key_changes or "", result.left_out or "")
    elif not page.ok:
        log(name, page.verdict, page.reasons)
    return page


def make():
    return Olssigo(api_key=API_KEY, pages=PAGES)    # wait 0: a rebuild comes back `pending`, the next run picks it up


def run(olssigo, rebuild_with=None):
    """One round — the addresses are the maps of the group. `maps()` loads them: the first round downloads the map
    files, the next asks only for what changed."""
    return [collect(olssigo, m, rebuild_with) for m in olssigo.maps(group=GROUP)]


if __name__ == "__main__":
    run(make())
