"""Olssigo in a script that fetches with `requests` — the lines marked `# olssigo` are all it adds.

    pip install olssigo requests
    python with_requests.py

Your script keeps fetching, scheduling and storing — from its own address list. `maps(group=…)` loads the maps of the
group your pages are in at the start of a round (the server is asked what changed at most every few minutes); Olssigo
then reads what you fetched without the server and says whether the data can be used. Without `map=` the map is found
by the address among the maps loaded: a convenience for when there is one map on that path (`with_maps.py` takes the
addresses from your maps and reads each with its own).
"""

from __future__ import annotations

import json
import sys

import requests

from olssigo import Olssigo                                   # olssigo

API_KEY = "olg_..."                                           # olssigo — web console → API key
GROUP = "grp_city"                       # a group id from the console, or "default" — maps() loads only that group
URLS = ["https://board.example/list"]
DELAY_SECONDS = 2.0


def save(url, rows):
    for row in rows:
        sys.stdout.write(json.dumps(dict(row, url=url), ensure_ascii=False) + "\n")


def log(url, verdict, reasons):
    sys.stderr.write(f"{url}: {verdict} {reasons}\n")


def scrape(olssigo, urls, *, sleep=None):
    """One round over your pages — your loop, your storage."""
    olssigo.maps(group=GROUP)                                 # olssigo — load the maps of your pages' group
    for url in urls:
        response = requests.get(url, timeout=30)
        page = olssigo.read(response.content, url=url, status=response.status_code,       # olssigo
                            headers=dict(response.headers), final_url=response.url)
        save(url, page.records())                             # the units that read (ok · degraded)
        if not page.ok:
            log(url, page.verdict, page.reasons)
        if sleep:
            sleep(DELAY_SECONDS)


if __name__ == "__main__":
    import time
    scrape(Olssigo(api_key=API_KEY), URLS, sleep=time.sleep)   # olssigo
