"""Olssigo in an asyncio scraper — fetch many pages at once with httpx, read each one on the event loop.

    pip install olssigo httpx
    python with_asyncio.py

`page.read()` asks the server nothing and waits on nothing, so it runs on the event loop as it is. Only loading sends
requests: it runs in a thread (`asyncio.to_thread`) so the loop keeps going. `page.hints` gives each site's delay and
says which pages need a browser — those are left to your browser code (see `with_playwright.py`).
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import urllib.parse

import httpx

from olssigo import Olssigo, RobotsState

API_KEY = "olg_..."
GROUP = "grp_..."                        # your group ID (group menu · Copy group ID), or "default"
AT_ONCE = 10                             # pages fetched at the same time


def save(page, rows):
    for row in rows:
        sys.stdout.write(json.dumps(dict(row, page=page.id), ensure_ascii=False) + "\n")


def log(*what):
    sys.stderr.write(" ".join(str(w) for w in what) + "\n")


async def fetch_and_read(client, page, gate, next_turn):
    """One page: wait for the site's turn, fetch, read. None for a page that needs a browser or that robots.txt
    disallows."""
    hints = page.hints                                        # no request
    if hints.robots == RobotsState.DISALLOWED or hints.browser:   # the site asks not to · a browser's job
        return None
    if hints.delay:                                           # each site's own gap between requests
        site, now = urllib.parse.urlsplit(page.url).netloc, time.monotonic()
        turn = max(now, next_turn.get(site, now))
        next_turn[site] = turn + hints.delay
        await asyncio.sleep(turn - now)
    async with gate:
        response = await client.get(page.url, timeout=30)
    return page.read(response)                                # no request: fine on the loop


async def scrape(olssigo, group=GROUP):
    """One round over the group's pages, all at once."""
    pages = await asyncio.to_thread(olssigo.group, group)     # the only requests to Olssigo
    gate, next_turn = asyncio.Semaphore(AT_ONCE), {}
    async with httpx.AsyncClient(follow_redirects=True) as client:
        readings = await asyncio.gather(*(fetch_and_read(client, page, gate, next_turn) for page in pages))
    for page, reading in zip(pages, readings, strict=True):
        if reading is None:
            disallowed = page.hints.robots == RobotsState.DISALLOWED
            log(page.name or page.id, "robots.txt disallows it — skipped" if disallowed else "needs a browser")
        else:
            save(page, reading.rows())                        # the units that read (ok · degraded)
            if not reading.usable:
                log(page.name or page.id, reading.verdict, [p.text for p in reading.problems])
    return readings


if __name__ == "__main__":
    asyncio.run(scrape(Olssigo(api_key=API_KEY)))
