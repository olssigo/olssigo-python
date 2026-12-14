"""Olssigo in a script that fetches with `requests` — the lines marked `# olssigo` are all it adds.

    pip install olssigo requests
    python with_requests.py

Your script keeps fetching, scheduling and storing. The pages are the ones you scanned into a group: a page you scan
into it is collected from the next run without a change here. Loading asks the server what changed at most every few
minutes; reading never asks it.
"""

from __future__ import annotations

import json
import sys
import time

import requests

from olssigo import Olssigo, Rules                            # olssigo

API_KEY = "olg_..."                                           # olssigo — web console → API key
GROUP = "grp_..."                        # your group ID (group menu · Copy group ID), or "default"
RULES = Rules(core=("title", "date"))    # the fields that matter — as your maps name them
DELAY_SECONDS = 2.0


def save(page, rows):
    for row in rows:
        sys.stdout.write(json.dumps(dict(row, page=page.id), ensure_ascii=False) + "\n")


def log(page, verdict, problems):
    sys.stderr.write(f"{page.name or page.id}: {verdict} {problems}\n")


def scrape(olssigo, *, sleep=None):
    """One round over the group's pages — your loop, your storage."""
    for page in olssigo.group(GROUP, rules=RULES):            # olssigo — the pages and their maps
        response = requests.get(page.url, timeout=30)
        reading = page.read(response)                         # olssigo — body, status, headers, final address
        save(page, reading.rows())                            # the units that read (ok · degraded)
        if not reading.usable:
            log(page, reading.verdict, [p.text for p in reading.problems])
        if sleep:
            sleep(page.hints.delay or DELAY_SECONDS)


if __name__ == "__main__":
    scrape(Olssigo(api_key=API_KEY), sleep=time.sleep)        # olssigo
