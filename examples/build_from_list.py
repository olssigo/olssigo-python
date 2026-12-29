"""First maps from a list of addresses — a file with one address a line, or a csv with a `url` column.

    pip install olssigo playwright && python -m playwright install chromium
    python build_from_list.py

Turn on "Allow the SDK to make and rebuild maps" in the console's API key page first — each map costs what a scan
costs. For a few sites the browser extension is easier: you see what a map holds as you scan.

Each address is opened and sent once. The map is made on the server, in half a minute or so, and the script does not
wait for it: run it again — by hand or on a schedule — and it says what became of the addresses it sent, and has the new
maps to read. To add a site, add a line. The browser opens only for an address that has no map and is not being made.

Everything below is decided by the values of the results — the log says the same for people.
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import csv
import time
from urllib.parse import urlsplit

from olssigo import BuildReason, BuildStatus, Olssigo, RobotsState, Rules, check_robots

API_KEY = "olg_..."
GROUP = "grp_..."                        # the group the maps go into (group menu · Copy group ID), or "default"
FILE = "urls.txt"                        # one address a line, or a .csv: its `url` column, else its first
CHECK_ROBOTS = True                      # leave out the addresses the site's robots.txt disallows
MAX_PAUSE = 60                           # a site whose robots.txt wants more seconds between two pages: one page a run
MAX_CAPTURE = 60                         # seconds the script may take on a page: a page's own script may never end
MAX_NEW = 20                             # send this many new addresses in one run at most — a wrong file costs no more
RULES = Rules(core=("title",))           # the fields your code needs

#: Reasons that hold for every address, not for one.
FOR_ALL = (BuildReason.NO_CREDITS, BuildReason.SERVER_OFF, BuildReason.BUSY, BuildReason.SERVER,
           BuildReason.SDK_TOO_OLD)


def addresses(path):
    with open(path, newline="", encoding="utf-8-sig") as handle:
        if not path.lower().endswith(".csv"):
            return [line.strip() for line in handle]
        rows = [row for row in csv.reader(handle) if row]
    names = [name.strip().lower() for name in rows[0]] if rows else []
    if "url" not in names:
        return [row[0].strip() for row in rows]
    at = names.index("url")
    return [row[at].strip() for row in rows[1:] if len(row) > at]


async def capture(script, url):
    """The page opened in a browser of its own, and what the script returned — None when it did not open, or did not
    answer in time."""
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        try:
            # bypass_csp: the script can check robots.txt and the plain HTML on sites that block scripts' requests too
            tab = await browser.new_page(viewport={"width": 1440, "height": 900}, bypass_csp=True)
            await tab.goto(url, wait_until="domcontentloaded")
            with contextlib.suppress(Exception):            # a page that never stops loading: as it is by then
                await tab.wait_for_load_state("networkidle", timeout=10_000)    # with a list fetched after it opened
            return await asyncio.wait_for(tab.evaluate(script), MAX_CAPTURE)    # evaluate() has no limit of its own
        except Exception as err:                            # no answer, no address, a download …
            print("not opened:", url, str(err).splitlines()[0] if str(err) else type(err).__name__)
            return None
        finally:
            await browser.close()


def send(pages, new):
    """Send each address of `new` to have its map made. It waits only for the pause a site asks for, and for a place in
    a full line on the server."""
    sent, opened, script = 0, {}, pages.capture_script()
    for url in new:
        if sent == MAX_NEW:
            print(f"stopped: {MAX_NEW} new addresses in one run (MAX_NEW)")
            break
        if CHECK_ROBOTS:
            check, site = check_robots(url), urlsplit(url).netloc
            if check.state == RobotsState.DISALLOWED:
                print("left out by robots.txt:", url, check.rule)
                continue
            pause = opened.get(site, 0) + (check.crawl_delay or 0) - time.time()
            if pause > MAX_PAUSE:
                print(f"left for a later run: {url} (robots.txt: {check.crawl_delay:.0f}s between two pages)")
                continue
            time.sleep(max(pause, 0))
            opened[site] = time.time()
        captured = asyncio.run(capture(script, url))
        if captured is None:
            continue
        result = pages.build(captured, url=url)             # the log has its title: a sign-in or a maintenance screen?
        if result.reason in FOR_ALL:
            print("stopped:", result.reason)
            break
        sent += result.status == BuildStatus.PENDING


def report(pages, urls):
    """What became of the addresses sent within a day — by this run, an earlier one or another machine."""
    builds = pages.build_status(urls)
    count = collections.Counter(b.status for b in builds)
    if builds:
        print("sent within a day:", " · ".join(f"{status} {n}" for status, n in count.items()),
              f"· credits {sum(b.credits or 0 for b in builds)}")
    for b in builds:                                        # nothing found: a run after a day sends it again
        if b.status in (BuildStatus.NOTHING_FOUND, BuildStatus.FAILED):
            print(f"  {b.status}:", b.url)
    pages.refresh()                                         # with the maps made by now
    for b in builds:
        for page in pages.find(b.url) if b.status == BuildStatus.CREATED else ():
            have = {f["key"] for u in page.scan.units for f in u.fields if not f["off"]}
            without = [key for key in RULES.core if key not in have]
            if without:
                print("  look at the map:", page.url, "has no", ", ".join(without))


def main():
    pages = Olssigo(api_key=API_KEY).group(GROUP, rules=RULES)
    urls = addresses(FILE)
    new = pages.missing(urls)
    if new:
        send(pages, new)
    report(pages, urls)
    # then read them as always: for page in pages: page.read(…)


if __name__ == "__main__":
    main()
