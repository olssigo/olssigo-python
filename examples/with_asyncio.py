"""Olssigo in an asyncio scraper — fetch many pages at once with httpx, read each one on the event loop.

    pip install olssigo httpx
    python with_asyncio.py

`read()` asks the server nothing and does not wait on anything, so it runs on the event loop as it is. Only `maps()`
sends requests: it runs in a thread (`asyncio.to_thread`) so the loop keeps going. `fetch_plan()` gives each site's
delay and says which pages need a browser — those are left to your browser code (see `with_playwright.py`).
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import urllib.parse

import httpx

from olssigo import FetchMode, Olssigo, RobotsState

API_KEY = "olg_..."
GROUP = "grp_city"                       # a group id from the console, or "default" — maps() loads only that group
AT_ONCE = 10                             # pages fetched at the same time


def save(m, rows):
    for row in rows:
        sys.stdout.write(json.dumps(dict(row, page=m.page_id), ensure_ascii=False) + "\n")


def log(*what):
    sys.stderr.write(" ".join(str(w) for w in what) + "\n")


async def fetch_and_read(client, olssigo, m, gate, next_turn):
    """One page: wait for the site's turn, fetch, read. None for a page that needs a browser or that robots.txt
    disallows."""
    plan = olssigo.fetch_plan(m)                              # no request
    if plan.robots == RobotsState.DISALLOWED or plan.mode == FetchMode.BROWSER:   # the site asks not to · a browser's
        return None
    if plan.delay:                                            # each site's own gap between requests
        site, now = urllib.parse.urlsplit(plan.url).netloc, time.monotonic()
        turn = max(now, next_turn.get(site, now))
        next_turn[site] = turn + plan.delay
        await asyncio.sleep(turn - now)
    async with gate:
        response = await client.get(plan.url, timeout=30)
    return olssigo.read(response.content, map=m, status=response.status_code, headers=dict(response.headers),
                        final_url=str(response.url))          # no request: fine on the loop


async def scrape(olssigo, group=GROUP):
    """One round over the group's pages, all at once."""
    lines = await asyncio.to_thread(olssigo.maps, group=group)   # the only requests to Olssigo
    gate, next_turn = asyncio.Semaphore(AT_ONCE), {}
    async with httpx.AsyncClient(follow_redirects=True) as client:
        pages = await asyncio.gather(*(fetch_and_read(client, olssigo, m, gate, next_turn) for m in lines))
    for m, page in zip(lines, pages, strict=True):
        if page is None:
            disallowed = olssigo.fetch_plan(m).robots == RobotsState.DISALLOWED
            log(m.alias or m.page_id, "robots.txt disallows it — skipped" if disallowed else "needs a browser")
        else:
            save(m, page.records())                           # the units that read (ok · degraded)
            if not page.ok:
                log(m.alias or m.page_id, page.verdict, page.reasons)
    return pages


if __name__ == "__main__":
    asyncio.run(scrape(Olssigo(api_key=API_KEY)))
