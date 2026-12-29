"""Fetch each page as its hints say (`page.hints`): plain HTTP, or a browser like the scan's, with each site's delay.
The hints were measured once in the map maker's browser — your address may still be blocked, so when a read says a
browser may do (`reading.try_browser`), fetch once more with one. The SDK never fetches your pages; this is yours.

    pip install olssigo requests
    python fetch_hints.py
"""

from __future__ import annotations

import sys
import time
import urllib.parse

import requests

from olssigo import Olssigo, RobotsState

API_KEY = "olg_..."
GROUP = "grp_..."                        # your group ID (group menu · Copy group ID), or "default"
LAST = {}                                                      # site → when it was last asked


def fetch(page, tab=None, sleep=time.sleep, browser=None):
    """What the fetch gave: a response, or the tab. `tab` is a browser tab for the pages that need one, `browser` True
    to use it whatever the hints say. None for a page robots.txt disallows."""
    hints = page.hints
    if hints.robots == RobotsState.DISALLOWED:                 # the site asks not to — skip it
        sys.stderr.write(f"{page.name or page.id}: robots.txt disallows {page.url} — skipped\n")
        return None
    site = urllib.parse.urlsplit(page.url).netloc
    if hints.delay and site in LAST:
        sleep(max(0.0, hints.delay - (time.monotonic() - LAST[site])))
    LAST[site] = time.monotonic()
    if not uses_browser(page, tab, browser):
        return requests.get(page.url, timeout=30)
    tab.set_viewport_size(hints.viewport or {"width": 1440, "height": 900})
    if hints.locale:
        tab.set_extra_http_headers({"Accept-Language": ", ".join(hints.locale)})
    tab.goto(page.url)
    if hints.wait_for:
        try:
            tab.wait_for_selector(hints.wait_for, timeout=10_000)
        except Exception:                                      # not there: the page may have changed — the read says
            pass
    return tab


def uses_browser(page, tab, browser=None):
    if tab is None:
        return False
    return bool(page.hints.browser) if browser is None else browser


def read_page(page, tab=None, sleep=time.sleep):
    """Fetch and read one page. When the plain HTML did not do and a browser may, fetch once more with the tab (the
    site's delay still applies) and read that. None for a page robots.txt disallows."""
    got = fetch(page, tab, sleep=sleep)
    if got is None:
        return None
    reading = page.read(got)                                   # the response or the tab: its status and address too
    if reading.try_browser and tab is not None and got is not tab:
        reading = page.read(fetch(page, tab, sleep=sleep, browser=True))
    return reading


if __name__ == "__main__":
    for page in Olssigo(api_key=API_KEY).group(GROUP):
        reading = read_page(page)
        if reading is not None:
            print(page.name or page.id, reading.verdict, reading.try_browser)
