"""Fetch each page as its map says (`fetch_plan()`): plain HTTP, or a browser like the scan's, with each site's delay.
Measured once in the map maker's browser — your address may still be blocked. The SDK never fetches; this is yours.
"""

from __future__ import annotations

import sys
import time
import urllib.parse

import requests

from olssigo import FetchMode, Olssigo, RobotsState

API_KEY = "olg_..."
LAST = {}                                                      # site → when it was last asked


def fetch(olssigo, m, tab=None, sleep=time.sleep):
    """The page's HTML — `m` is a line of `olssigo.maps()`, `tab` a browser tab for the pages that need one. None for a
    page robots.txt disallows."""
    plan = olssigo.fetch_plan(m)
    if plan.robots == RobotsState.DISALLOWED:                  # the site asks not to — skip it
        sys.stderr.write(f"{m.alias or m.page_id}: robots.txt disallows {plan.url} — skipped\n")
        return None
    site = urllib.parse.urlsplit(plan.url).netloc
    if plan.delay and site in LAST:
        sleep(max(0.0, plan.delay - (time.monotonic() - LAST[site])))
    LAST[site] = time.monotonic()
    if plan.mode != FetchMode.BROWSER or tab is None:
        return requests.get(plan.url, timeout=30).text
    tab.set_viewport_size(plan.viewport or {"width": 1440, "height": 900})
    if plan.locale:
        tab.set_extra_http_headers({"Accept-Language": ", ".join(plan.locale)})
    tab.goto(plan.url)
    if plan.wait_for:
        try:
            tab.wait_for_selector(plan.wait_for, timeout=10_000)
        except Exception:                                      # not there: the page may have changed — read() says
            pass
    return tab.content()


if __name__ == "__main__":
    olssigo = Olssigo(api_key=API_KEY)
    for m in olssigo.maps():
        html = fetch(olssigo, m)
        if html is not None:
            print(m.alias or m.page_id, olssigo.read(html, map=m).verdict)
