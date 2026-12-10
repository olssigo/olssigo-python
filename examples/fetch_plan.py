"""Fetch each page as its map says (`fetch_plan()`): plain HTTP, or a browser like the scan's, with each site's delay.
Measured once in the map maker's browser — your address may still be blocked, so after reading, follow the first
advice when it is to fetch with a browser. The SDK never fetches; this is yours.
"""

from __future__ import annotations

import sys
import time
import urllib.parse

import requests

from olssigo import AdviceKind, FetchMode, Olssigo, RobotsState

API_KEY = "olg_..."
GROUP = "grp_city"                       # a group id from the console, or "default" — maps() loads only that group
LAST = {}                                                      # site → when it was last asked


def fetch(olssigo, m, tab=None, sleep=time.sleep, browser=None):
    """The page's HTML — `m` is a line of `olssigo.maps()`, `tab` a browser tab for the pages that need one, `browser`
    True to use the tab whatever the map says. None for a page robots.txt disallows."""
    plan = olssigo.fetch_plan(m)
    if plan.robots == RobotsState.DISALLOWED:                  # the site asks not to — skip it
        sys.stderr.write(f"{m.alias or m.page_id}: robots.txt disallows {plan.url} — skipped\n")
        return None
    site = urllib.parse.urlsplit(plan.url).netloc
    if plan.delay and site in LAST:
        sleep(max(0.0, plan.delay - (time.monotonic() - LAST[site])))
    LAST[site] = time.monotonic()
    if not uses_browser(plan, tab, browser):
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


def uses_browser(plan, tab, browser=None):
    if tab is None:
        return False
    return plan.mode == FetchMode.BROWSER if browser is None else browser


def read_page(olssigo, m, tab=None, sleep=time.sleep):
    """Fetch and read one page. When plain HTML did not do and the first advice is a browser, fetch once more with
    the tab (the site's delay still applies) and read that. None for a page robots.txt disallows."""
    html = fetch(olssigo, m, tab, sleep=sleep)
    if html is None:
        return None
    rendered = uses_browser(olssigo.fetch_plan(m), tab)
    page = olssigo.read(html, map=m, rendered=rendered)
    first = page.advice[0] if page.advice else None
    if first is not None and first.kind == AdviceKind.RENDER and tab is not None and not rendered:
        html = fetch(olssigo, m, tab, sleep=sleep, browser=True)
        page = olssigo.read(html, map=m, rendered=True)
    return page


if __name__ == "__main__":
    olssigo = Olssigo(api_key=API_KEY)
    for m in olssigo.maps(group=GROUP):
        page = read_page(olssigo, m)
        if page is not None:
            print(m.alias or m.page_id, page.verdict, *(a.text for a in page.advice[:1]))
