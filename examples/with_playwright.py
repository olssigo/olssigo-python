"""Olssigo in a Playwright script — read the rendered page, and rebuild the map when it no longer fits.

    pip install olssigo playwright && python -m playwright install chromium
    python with_playwright.py

The addresses are your maps (`olssigo.maps(group=…)`) — a page you scan into the group is collected from the next run.
Rebuilding needs "Allow the SDK to rebuild maps" turned on in the console's API key page (a rebuild costs what a scan
costs). Without it `rebuild` gives `skipped` (`RebuildReason.RESCANS_OFF`) and nothing else happens.

A rebuild fixes only the units that do not read the page; the rest stay as they are. A page is rebuilt at most once
per `rebuild_every` (one day by default), and a unit a rebuild could not fix is not sent again for 30 days. A rebuild
still `pending` is picked up by the next run's `rebuild()` (for three days), so this script keeps no tickets. It saves
the rows of the units that read, adopts what is `ready`, and logs what is `rejected` or left out.
"""

from __future__ import annotations

import json
import sys

from olssigo import AdviceKind, AutoReplace, Olssigo, RebuildStatus

API_KEY = "olg_..."
GROUP = "grp_city"                       # a group id from the console, or "default" — maps() loads only that group


def save(url, rows):
    for row in rows:
        sys.stdout.write(json.dumps(dict(row, url=url), ensure_ascii=False) + "\n")


def log(*what):
    sys.stderr.write(" ".join(str(w) for w in what) + "\n")


def scrape(olssigo, tab):
    """`tab` is a Playwright sync page — your browser, your waits. The addresses are your maps."""
    for m in olssigo.maps(group=GROUP):
        plan = olssigo.fetch_plan(m)                        # open the page as it was scanned (no request)
        url = plan.url
        tab.set_viewport_size(plan.viewport or {"width": 1440, "height": 900})
        response = tab.goto(url)
        if plan.wait_for:
            try:
                tab.wait_for_selector(plan.wait_for, timeout=10_000)
            except Exception:                               # not there: the page may have changed — read() says
                pass
        page = olssigo.read(tab.content(), tab.url, map=m, status=response.status if response else None, rendered=True)
        if page.advice and page.advice[0].kind == AdviceKind.RESCAN:   # stale — not blocked, gone or script-drawn
            rebuilt = olssigo.rebuild(tab, map=m)           # the tab is on the page; an open rebuild is picked up
            log(url, "rebuild", rebuilt.status, rebuilt.reason or "", rebuilt.key_changes or "")
            if rebuilt.status == RebuildStatus.READY:       # not adopted, it comes back for three days, then is rebuilt
                rebuilt = olssigo.adopt(rebuilt)
            if rebuilt.left_out:
                # Fixes the check did not use, key -> why. With SAME_KEYS a fix that drops a field key of your table is
                # not used (`keys_lost`); `not_read`: the fix still does not read the page. Those units stay stale and
                # are marked — not sent again for 30 days. To use such a fix, rebuild with another auto_replace and
                # force=True.
                log(url, "left out", rebuilt.left_out)
            if rebuilt.status == RebuildStatus.REPLACED:
                page = olssigo.read(tab.content(), tab.url, map=m, rendered=True)
        save(url, page.records())                           # the units that read (ok · degraded), even on a stale page
        if not page.ok:
            log(url, page.verdict, page.reasons)


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright
    olssigo = Olssigo(api_key=API_KEY, auto_replace=AutoReplace.SAME_KEYS)   # adopt fixes that keep your columns
    with sync_playwright() as p:
        browser = p.chromium.launch()
        scrape(olssigo, browser.new_page())
        browser.close()
