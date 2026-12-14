"""Olssigo in a Scrapy spider — Scrapy fetches (retries, proxies, concurrency, robots.txt), Olssigo reads.

    pip install olssigo scrapy
    scrapy runspider with_scrapy.py -o rows.jsonl

The start requests are your pages: the group is loaded once as the spider starts (the only requests to Olssigo);
after that a read is pure computation, so it is fine in a callback. Each request carries its page's Page ID, and the
next pages are read with the same page (`page_no`) — their addresses are not the page's own.
"""

from __future__ import annotations

from olssigo import Olssigo

try:
    import scrapy
except ImportError:  # pragma: no cover — the example is read without Scrapy too
    scrapy = None

API_KEY = "olg_..."
GROUP = "grp_..."                        # your group ID (group menu · Copy group ID), or "default"


class BoardSpider(scrapy.Spider if scrapy else object):
    name = "board"
    custom_settings = {"ROBOTSTXT_OBEY": True, "DOWNLOAD_DELAY": 2}
    olssigo = Olssigo(api_key=API_KEY)
    pages = {}

    def start_requests(self):
        for page in self.olssigo.group(GROUP):                # the addresses are your pages
            self.pages[page.id] = page
            yield scrapy.Request(page.url, self.parse, meta={"page": page.id, "page_no": 1})

    def parse(self, response):
        page, page_no = self.pages[response.meta["page"]], response.meta["page_no"]
        reading = page.read(response, url=response.url, page_no=page_no)
        yield from reading.rows()                             # the units that read (ok · degraded)
        if not reading.usable:
            self.logger.warning("%s: %s %s", response.url, reading.verdict, [p.text for p in reading.problems])
        if reading.next_page:
            yield response.follow(reading.next_page, self.parse, meta={"page": page.id, "page_no": page_no + 1})
