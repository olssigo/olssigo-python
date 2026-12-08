"""Olssigo in a Playwright script — read the rendered page, and rebuild the map when it no longer fits.

    pip install olssigo playwright && python -m playwright install chromium
    python with_playwright.py

The addresses are your maps (`olssigo.maps()`) — a page you scan in the extension is collected from the next run.
Rebuilding needs "Allow the SDK to rebuild maps" turned on in the console's API key page (a rebuild costs what a scan
costs). Without it `rebuild` gives `skipped` (`RebuildReason.RESCANS_OFF`) and nothing else happens.
"""

from __future__ import annotations

import json
import sys

from olssigo import AutoReplace, Olssigo, RebuildStatus, Verdict

API_KEY = "olg_..."


def save(url, rows):
    for row in rows:
        sys.stdout.write(json.dumps(dict(row, url=url), ensure_ascii=False) + "\n")


def log(*what):
    sys.stderr.write(" ".join(str(w) for w in what) + "\n")


def scrape(olssigo, tab):
    """`tab` is a Playwright sync page — your browser, your waits. The addresses are your maps."""
    for m in olssigo.maps():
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
        if page.verdict == Verdict.STALE:
            rebuilt = olssigo.rebuild(tab, map=m)           # the tab is already on the page
            log(url, "rebuild", rebuilt.status, rebuilt.reason or "", rebuilt.key_changes or "")
            if rebuilt.status == RebuildStatus.REPLACED:
                page = olssigo.read(tab.content(), tab.url, map=m, rendered=True)
        if page.ok:
            save(url, page.records())
        else:
            log(url, page.verdict, page.reasons)


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright
    olssigo = Olssigo(api_key=API_KEY, auto_replace=AutoReplace.SAME_KEYS, wait=120)   # adopt when your columns stay
    with sync_playwright() as p:
        browser = p.chromium.launch()
        scrape(olssigo, browser.new_page())
        browser.close()
