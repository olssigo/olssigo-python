"""Olssigo in a Playwright script — read the drawn page, and rebuild the map when it no longer fits.

    pip install olssigo playwright && python -m playwright install chromium
    python with_playwright.py

Rebuilding is on in the rules below (`RebuildRules`), and needs "Allow the SDK to make and rebuild maps" turned on in
the console's API key page — a rebuild costs what a scan costs. Without it a rebuild is `skipped` (`server_off`).

`reading.should_rebuild` says whether a rebuild would go: a unit is broken, the page was not rebuilt within a day,
and its broken units were not tried lately. A rebuild fixes only the units that do not read; a unit it cannot fix is
not sent again for 30 days, and `reading.needs_rescan` says when it is missing. A rebuild still `pending` is taken up
by the next run.

The SDK never drives the browser: your code runs `page.capture_script()` in the tab and gives the SDK what it returned.
"""

from __future__ import annotations

import json
import sys

from olssigo import Adopt, Olssigo, RebuildRules, RebuildStatus, Rules

API_KEY = "olg_..."
GROUP = "grp_..."                        # your group ID (group menu · Copy group ID), or "default"
#: Adopt a rebuilt map when the fields that matter carry over; otherwise it comes back `rejected`.
RULES = Rules(core=("title", "date"), rebuild=RebuildRules(adopt=Adopt.IF_CORE_KEPT))


def save(page, rows):
    for row in rows:
        sys.stdout.write(json.dumps(dict(row, page=page.id), ensure_ascii=False) + "\n")


def log(*what):
    sys.stderr.write(" ".join(str(w) for w in what) + "\n")


def open_as_scanned(tab, page):
    """Open the page as it was scanned — the window and what to wait for (no request to Olssigo)."""
    hints = page.hints
    tab.set_viewport_size(hints.viewport or {"width": 1440, "height": 900})
    tab.goto(page.url)
    if hints.wait_for:
        try:
            tab.wait_for_selector(hints.wait_for, timeout=10_000)
        except Exception:                                   # not there: the page may have changed — the read says
            pass


def scrape(olssigo, tab):
    """`tab` is a Playwright sync page — your browser, your waits."""
    for page in olssigo.group(GROUP, rules=RULES):
        open_as_scanned(tab, page)
        reading = page.read(tab)                            # the drawn page
        if reading.should_rebuild:
            captured = tab.evaluate(page.capture_script())  # your browser runs the script; no request to Olssigo
            result = reading.rebuild(captured)              # an open rebuild is taken up first
            log(page.name or page.id, "rebuild", result.status, result.reason or "", result.left_out or "")
            if result.status == RebuildStatus.REJECTED:
                log(page.name or page.id, "key changes", result.key_changes)   # a person decides
            if result.reading is not None:
                reading = result.reading                    # the same screen, read with the page's map now
        save(page, reading.rows())                          # the units that read (ok · degraded)
        if not reading.usable:
            log(page.name or page.id, reading.verdict, [p.text for p in reading.problems])
        elif reading.needs_rescan:                          # a unit no rebuild could fix is missing
            log(page.name or page.id, "scan again", [p.text for p in reading.problems])


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch()
        scrape(Olssigo(api_key=API_KEY), browser.new_page())
        browser.close()
