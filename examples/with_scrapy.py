"""Olssigo in a Scrapy spider — Scrapy fetches (retries, proxies, concurrency, robots.txt), Olssigo reads.

    pip install olssigo scrapy
    scrapy runspider with_scrapy.py -o rows.jsonl

One `Olssigo` for the spider: every callback shares it. The start requests are your maps: `maps(group=…)` runs once as
the spider starts (the only requests to Olssigo); after that a read is pure computation, so it is fine in a callback.
Each request carries its page's Page ID, and the next pages are read with that map (`map=`, `page_no`) — their
addresses may not find the map by themselves.
"""

from __future__ import annotations

from olssigo import Olssigo

try:
    import scrapy
except ImportError:  # pragma: no cover — the example is read without Scrapy too
    scrapy = None

API_KEY = "olg_..."
GROUP = "grp_city"                       # a group id from the console, or "default" — maps() loads only that group


class BoardSpider(scrapy.Spider if scrapy else object):
    name = "board"
    custom_settings = {"ROBOTSTXT_OBEY": True, "DOWNLOAD_DELAY": 2}
    olssigo = Olssigo(api_key=API_KEY)

    def start_requests(self):
        for m in self.olssigo.maps(group=GROUP):              # the addresses are your maps
            yield scrapy.Request(m.url, self.parse, meta={"map": m.page_id, "page_no": 1})

    def parse(self, response):
        headers = {k.decode(): v[0].decode() for k, v in response.headers.items() if v}
        page_no = response.meta["page_no"]
        page = self.olssigo.read(response.body, response.url, map=response.meta["map"], page_no=page_no,
                                 status=response.status, headers=headers)
        yield from page.records()                             # the units that read (ok · degraded)
        if not page.ok:
            self.logger.warning("%s: %s %s", response.url, page.verdict, page.reasons)
        if page.next_page:
            yield response.follow(page.next_page, self.parse,
                                  meta={"map": response.meta["map"], "page_no": page_no + 1})
