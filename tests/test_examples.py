"""The examples and every Python block of the README run — each against the fake server, with stand-ins for what the
user's script has (`requests`, Scrapy, Playwright, httpx). No network."""

from __future__ import annotations

import asyncio
import concurrent.futures.process  # noqa: F401 — with_processes.py's pool; loaded before patch.dict(sys.modules) drops it
import contextlib
import importlib
import io
import logging
import os
import re
import sys
import types
import unittest
from typing import Any, Dict, List
from unittest import mock

from fake_server import FakeServer, handle_of, no_sleep
from support import PROJECT
from olssigo import MemoryCache, Olssigo, Verdict, settings
from world import URL, captured, html_v1, html_v2, map_v1, map_v2

SDK = PROJECT
EXAMPLES = os.path.join(SDK, "examples")
README = os.path.join(SDK, "README.md")
#: The key the README and the examples write — the fake server takes it.
PLACEHOLDER_KEY = "olg_..."
NOTICE = "https://board.example/notice"


class Response:
    """What `requests.get` gives."""

    def __init__(self, url: str, html: str, status: int = 200) -> None:
        self.url, self.text, self.content, self.status_code = url, html, html.encode("utf-8"), status
        self.headers = {"Content-Type": "text/html; charset=utf-8"}


class Tab:
    """A Playwright sync page, as far as the examples use it."""

    def __init__(self, html: str, capture_html: str = "") -> None:
        self.html, self.capture_html = html, capture_html or html
        self.url = ""
        self.viewport_size = {"width": 1440, "height": 900}

    def goto(self, url: str, **kw: Any):
        self.url = url
        return types.SimpleNamespace(status=200)

    def content(self) -> str:
        return self.html

    def set_viewport_size(self, size: Dict[str, int]) -> None:
        self.viewport_size = dict(size)

    def set_extra_http_headers(self, headers: Dict[str, str]) -> None:
        self.extra_headers = dict(headers)

    def wait_for_selector(self, selector: str, **kw: Any) -> None:
        self.waited_for = selector

    def evaluate(self, script: str) -> Dict[str, Any]:
        return captured(self.capture_html, url=self.url)


def fake_modules(pages: Dict[str, str], tab: Tab) -> Dict[str, Any]:
    requests = types.ModuleType("requests")
    requests.get = lambda url, timeout=None: Response(url, pages.get(url, "<html></html>"))  # type: ignore[attr-defined]
    scrapy = types.ModuleType("scrapy")

    class Spider:
        logger = logging.getLogger("spider")
    scrapy.Spider = Spider  # type: ignore[attr-defined]
    scrapy.Request = lambda url, callback, meta=None: ("request", url, meta)  # type: ignore[attr-defined]
    sync_api = types.ModuleType("playwright.sync_api")

    class Browser:
        def new_page(self, **kw: Any) -> Tab:
            return tab

        def close(self) -> None:
            pass

    class Playwright:
        chromium = types.SimpleNamespace(launch=lambda **kw: Browser())

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False
    sync_api.sync_playwright = Playwright  # type: ignore[attr-defined]
    httpx = types.ModuleType("httpx")

    class AsyncClient:
        def __init__(self, **kw: Any) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url: str, timeout=None) -> "Response":
            return Response(url, pages.get(url, "<html></html>"))
    httpx.AsyncClient = AsyncClient  # type: ignore[attr-defined]
    return {"requests": requests, "scrapy": scrapy, "playwright": types.ModuleType("playwright"),
            "playwright.sync_api": sync_api, "httpx": httpx}


class ScrapyResponse:
    def __init__(self, url: str, html: str, page_id: str, status: int = 200, page_no: int = 1) -> None:
        self.url, self.body, self.status = url, html.encode("utf-8"), status
        self.headers = {b"Content-Type": [b"text/html; charset=utf-8"]}
        self.meta = {"page": page_id, "page_no": page_no}
        self.followed: List[Any] = []

    def follow(self, url: str, callback: Any, meta: Any = None):
        self.followed.append((url, meta))
        return ("follow", url, meta)


class WithServer(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.server.key = PLACEHOLDER_KEY
        self.human = self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        self.server.add_group("grp_...", "City")             # the group the README and the examples name
        self.server.move("board.example/list", "grp_...")
        self.server.rescan_builder = lambda body, current: map_v2()
        patch = mock.patch.object(settings, "API_URL", self.server.url)
        patch.start()
        self.addCleanup(patch.stop)
        no_sleep(self)
        self.saved: List[Any] = []
        self.logged: List[Any] = []
        self.tab = Tab(html_v1())
        self.pages = {URL: html_v1()}
        patcher = mock.patch.dict(sys.modules, fake_modules(self.pages, self.tab))
        patcher.start()
        self.addCleanup(patcher.stop)
        if EXAMPLES not in sys.path:
            sys.path.insert(0, EXAMPLES)

    def example(self, name: str):
        sys.modules.pop(name, None)
        module = importlib.import_module(name)
        self.addCleanup(sys.modules.pop, name, None)
        return module

    def olssigo(self, **kw: Any) -> Olssigo:
        return Olssigo(PLACEHOLDER_KEY, **kw)

    def page_id(self, url: str) -> str:
        return self.server.pages[handle_of(url)]["page_id"]


class Examples(WithServer):

    def test_with_requests(self) -> None:
        mod = self.example("with_requests")
        self.server.put(NOTICE, body=map_v1(), group="grp_...", alias="Notices")
        self.pages[NOTICE] = html_v2()                                   # the site changed its layout
        waits: List[float] = []
        with mock.patch.object(mod, "save", lambda page, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            mod.scrape(self.olssigo(), sleep=waits.append)
        self.assertEqual(len(self.saved), 3)
        (logged,) = self.logged
        self.assertEqual((logged[0].name, logged[1]), ("Notices", Verdict.STALE))
        self.assertEqual(len(waits), 2, "one wait after each page")

    def test_with_scrapy(self) -> None:
        mod = self.example("with_scrapy")
        spider = mod.BoardSpider()
        spider.olssigo = self.olssigo()
        page_id = self.page_id(URL)
        self.assertEqual(list(spider.start_requests()), [("request", URL, {"page": page_id, "page_no": 1})],
                         "the start requests are the pages, each with its Page ID")
        self.assertTrue(self.server.seen("/v1/sdk/sync"), "the spider loads the group as it starts")
        items = list(spider.parse(ScrapyResponse(URL, html_v1(), page_id)))
        self.assertEqual(len([i for i in items if isinstance(i, dict)]), 3)
        self.assertEqual(items[-1], ("follow", "https://board.example/list?p=2", {"page": page_id, "page_no": 2}),
                         "the next page is read with the same page")
        page_two = list(spider.parse(ScrapyResponse("https://board.example/list?p=2", html_v1(), page_id, page_no=2)))
        self.assertEqual(len([i for i in page_two if isinstance(i, dict)]), 3, "page 2 read with the page's map")
        with self.assertLogs("spider", "WARNING"):
            self.assertEqual(list(spider.parse(ScrapyResponse(URL, html_v2(), page_id))), [])

    def test_with_playwright_rebuilds_a_stale_page(self) -> None:
        mod = self.example("with_playwright")
        tab = Tab(html_v2())                                  # the site changed; the map is the old layout's
        with mock.patch.object(mod, "save", lambda page, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            mod.scrape(self.olssigo(), tab)
        self.assertEqual(self.logged[0][1:3], ("rebuild", "adopted"))
        self.assertEqual(len(self.saved), 3, "the captured screen read with the rebuilt map")
        self.assertEqual(len(self.server.rescan_bodies), 1)
        self.saved.clear()
        with mock.patch.object(mod, "save", lambda page, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            mod.scrape(self.olssigo(), tab)                   # the next run reads with the adopted map
        self.assertEqual((len(self.saved), len(self.server.rescan_bodies)), (3, 1), "no second rebuild")

    def test_with_playwright_opens_as_the_hints_say(self) -> None:
        mod = self.example("with_playwright")
        tab = Tab(html_v1())
        tab.viewport_size = {"width": 1, "height": 1}
        with mock.patch.object(mod, "save", lambda page, rows: self.saved.extend(rows)):
            olssigo = self.olssigo()
            mod.scrape(olssigo, tab)
        (page,) = olssigo.group("grp_...")
        self.assertEqual(tab.viewport_size, page.hints.viewport or {"width": 1440, "height": 900})
        self.assertEqual(getattr(tab, "waited_for", None), page.hints.wait_for)
        self.assertEqual(len(self.saved), 3)
        self.assertEqual(self.server.rescan_bodies, [], "the page reads: nothing rebuilt")

    def test_choose_units(self) -> None:
        """A list with a title and six records at the scan is chosen, read alone and saved; a page whose only list had
        three records is not fetched at all. The tables come from the same rule."""
        mod = self.example("choose_units")

        def titled(record_count: int) -> Dict[str, Any]:
            m = map_v1()
            m["extract"]["lists"][0]["sets"][0]["fields"][0]["role"] = "title"
            m["meta"]["baseline"]["units"]["set_0"]["record_count"] = record_count
            return m
        self.server.put(URL, body=titled(6), extracted_at="2026-11-02T00:00:00Z", group="grp_...")
        self.server.put(NOTICE, body=titled(3), alias="Notices", group="grp_...")
        self.pages.update({URL: html_v1(rows=6), NOTICE: html_v1()})
        asked: List[str] = []
        get = sys.modules["requests"].get

        def counting(url, timeout=None):
            asked.append(url)
            return get(url, timeout=timeout)
        sys.modules["requests"].get = counting  # type: ignore[attr-defined]
        pages = mod.load(self.olssigo())
        with mock.patch.object(mod, "save", lambda page, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            verdicts = dict(zip([p.url for p in pages], mod.run(pages), strict=True))
        self.assertEqual(verdicts, {URL: Verdict.OK, NOTICE: None})
        self.assertEqual((len(self.saved), asked), (6, [URL]), "the page with no list chosen is not fetched")
        self.assertEqual([a[0] for a in self.logged], ["Notices"])
        self.assertEqual(mod.tables(pages), [(self.page_id(URL), "job_7f3a.list_0", ["text", "text_2"])])

    def test_choose_units_and_the_place(self) -> None:
        """Where the map knows the list was narrow at the scan, it is not chosen; half the page wide or more, it is."""
        mod = self.example("choose_units")

        def titled(width: int) -> Dict[str, Any]:
            m = map_v1()
            m["extract"]["lists"][0]["sets"][0]["fields"][0]["role"] = "title"
            m["meta"]["baseline"]["units"]["set_0"].update(record_count=6, place={
                "x": 0, "y": 100, "w": width, "h": 300, "page_w": 1000, "page_h": 2000})
            return m
        self.pages[URL] = html_v1(rows=6)
        for width, verdict, tables in ((200, None, 0), (500, Verdict.OK, 1)):
            with self.subTest(width=width):
                self.server.put(URL, body=titled(width), extracted_at=f"2026-11-0{2 + width // 500}T00:00:00Z",
                                group="grp_...")
                pages = mod.load(self.olssigo(cache=MemoryCache()))
                with mock.patch.object(mod, "save", lambda page, rows: None), \
                        mock.patch.object(mod, "log", lambda *a: None):
                    self.assertEqual(mod.run(pages), [verdict])
                self.assertEqual(len(mod.tables(pages)), tables)

    def test_fetch_hints(self) -> None:
        """HTTP or a browser by `hints.browser`, the scan's viewport · locale · `wait_for`, each site's `delay`."""
        mod = self.example("fetch_hints")
        mod.LAST.clear()
        browser = map_v1()
        browser["page"]["units"]["set_0"]["in_raw_html"] = False
        browser["page"].setdefault("permission", {})["robots"] = {"state": "allowed", "crawl_delay": 5}
        self.server.put("https://board.example/js", body=browser, group="grp_...")
        closed = map_v1()
        closed["page"].setdefault("permission", {})["robots"] = {"state": "disallowed"}
        self.server.put("https://board.example/closed", body=closed, group="grp_...")
        pages = {page.url: page for page in self.olssigo(cache=MemoryCache()).group("grp_...")}
        waits: List[float] = []
        self.assertEqual(mod.fetch(pages[URL], sleep=waits.append), html_v1(), "plain HTTP without a browser")
        tab = Tab("<html>rendered</html>")
        js = pages["https://board.example/js"]
        self.assertEqual(mod.fetch(js, tab, sleep=waits.append), "<html>rendered</html>")
        self.assertEqual((tab.url, tab.viewport_size, tab.waited_for), (js.url, js.hints.viewport, js.hints.wait_for))
        self.assertEqual(tab.extra_headers, {"Accept-Language": ", ".join(js.hints.locale)})
        self.assertEqual(len(waits), 1, "the second request to board.example waits its delay")
        self.assertGreater(waits[0], 4)
        asked: List[str] = []
        sys.modules["requests"].get = lambda url, timeout=None: asked.append(url)  # type: ignore[attr-defined]
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertIsNone(mod.fetch(pages["https://board.example/closed"], sleep=waits.append),
                              "robots.txt disallows it: not fetched")
        self.assertEqual(asked, [])
        self.assertIn("robots.txt disallows", said.getvalue())

    def test_fetch_hints_tries_a_browser_when_the_read_says_so(self) -> None:
        """A page plain HTTP gets a block screen for: the read says a browser may do, so the tab fetches it once more
        and the read with `rendered=True` is ok. A page that reads ok is fetched once."""
        mod = self.example("fetch_hints")
        mod.LAST.clear()
        sized = map_v1()
        sized["page"]["fetch"]["raw_elements"] = 2000                  # the map knows the page's size
        sized["page"].setdefault("permission", {})["robots"] = {"state": "allowed", "crawl_delay": 5}
        self.server.put("https://board.example/sized", body=sized, group="grp_...")
        page = {p.url: p for p in self.olssigo(cache=MemoryCache()).group("grp_...")}["https://board.example/sized"]
        screen = ('<html><body><h1>Access is temporarily limited</h1><form><input name="a"><input name="b"></form>'
                  '</body></html>')
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, screen)  # type: ignore[attr-defined]
        tab, waits = Tab(html_v1()), []
        reading = mod.read_page(page, tab, sleep=waits.append)
        self.assertEqual((reading.verdict, tab.url), ("ok", "https://board.example/sized"), "read again from the tab")
        self.assertEqual(len(waits), 1, "the second request waits the site's delay")
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, html_v1())  # type: ignore[attr-defined]
        mod.LAST.clear()
        other = Tab(html_v1())
        self.assertEqual(mod.read_page(page, other, sleep=waits.append).verdict, "ok")
        self.assertEqual(other.url, "", "it reads: no browser")

    def test_with_asyncio(self) -> None:
        mod = self.example("with_asyncio")
        browser = map_v1()
        browser["page"]["units"]["set_0"]["in_raw_html"] = False
        self.server.put("https://board.example/js", body=browser, group="grp_...")
        with mock.patch.object(mod, "save", lambda page, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            readings = asyncio.run(mod.scrape(self.olssigo()))
        self.assertEqual(len(self.saved), 3, "the HTTP page's rows")
        self.assertEqual(sum(r is None for r in readings), 1, "the browser page is left to your browser code")
        self.assertEqual([a[1:] for a in self.logged], [("needs a browser",)])

    def test_with_asyncio_skips_what_robots_disallows(self) -> None:
        mod = self.example("with_asyncio")
        closed = map_v1()
        closed["page"].setdefault("permission", {})["robots"] = {"state": "disallowed"}
        self.server.put("https://board.example/closed", body=closed, group="grp_...")
        asked: List[str] = []
        real = sys.modules["httpx"].AsyncClient.get

        async def get(client, url, timeout=None):
            asked.append(url)
            return await real(client, url, timeout=timeout)
        with mock.patch.object(sys.modules["httpx"].AsyncClient, "get", get), \
                mock.patch.object(mod, "save", lambda page, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            asyncio.run(mod.scrape(self.olssigo()))
        self.assertNotIn("https://board.example/closed", asked, "not fetched")
        self.assertEqual([a[1:] for a in self.logged], [("robots.txt disallows it — skipped",)])
        self.assertEqual(len(self.saved), 3, "the other page's rows")

    def test_with_processes(self) -> None:
        mod = self.example("with_processes")
        pages = self.olssigo().group("grp_...")
        self.server.clear()
        page_id = self.page_id(URL)
        done = mod.read_all(pages, [(page_id, URL, html_v1()), (page_id, URL + "?p=2", html_v1())], workers=2)
        self.assertEqual([(url, verdict, len(rows)) for url, verdict, rows in done],
                         [(URL, "ok", 3), (URL + "?p=2", "ok", 3)])
        self.assertEqual(self.server.seen(""), [], "the workers asked the server nothing")

    def test_events(self) -> None:
        mod = self.example("events")
        alerts: List[str] = []
        logger = logging.getLogger("olssigo")
        self.addCleanup(logger.removeHandler, mod.ALERTS)
        self.server.put(URL, body=map_v2(), extracted_at="2026-10-01T00:00:00Z", group="grp_...")   # a spare
        with mock.patch.object(mod, "send_alert", alerts.append):
            (page,) = mod.make().group("grp_...", rules=None)
            reading = page.read(html_v2())
            stale = page.read(html_v2().replace("row", "gone"))
        self.assertEqual((reading.verdict, reading.map_role), ("ok", "spare"))
        self.assertEqual(mod.to_do(page, reading), [("#scrapers", "spare_used", page.id)])
        self.assertEqual(mod.to_do(page, stale), [("#scrapers", "stale", page.id)])
        self.assertEqual(mod.to_do(page, page.read(html_v1())), [], "a page that fits")
        self.assertEqual(alerts, [], "no warning-level event")


GUIDE = os.path.join(SDK, "docs", "guide.md")


def guide_blocks(section: str) -> List[str]:
    """The ```python blocks of one `## section` of the guide."""
    with open(GUIDE, encoding="utf-8") as handle:
        text = handle.read()
    part = text.split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
    return re.findall(r"```python\n(.*?)```", part, re.S)


class GuidePaging(WithServer):
    """PG-10 — the guide's Paging blocks, in order, in one namespace."""

    def test_the_paging_blocks_run(self) -> None:
        blocks = guide_blocks("Paging")
        self.assertEqual(len(blocks), 3)
        (page,) = self.olssigo().group("grp_...")
        asked: List[str] = []

        def get(url, timeout=None):
            asked.append(url)
            return Response(url, self.pages.get(url, "<html></html>"))
        sys.modules["requests"].get = get  # type: ignore[attr-defined]
        ns: Dict[str, Any] = {"page": page, "requests": sys.modules["requests"], "save": self.saved.extend}
        for i, block in enumerate(blocks):
            with self.subTest(block=i):
                exec(compile(block, f"guide.md Paging block {i}", "exec"), ns)   # noqa: S102 — our own guide
        self.assertEqual(len(self.saved), 3, "page 1's rows")
        self.assertEqual(asked[:2], [URL, "https://board.example/list?p=2"], "next_page followed")
        self.assertEqual(ns["addresses"], [f"https://board.example/list?p={n}" for n in (1, 2, 3)])
        self.assertEqual(asked[-2:], [URL + "?page=2", URL + "?page=3"])


def readme_blocks() -> List[str]:
    with open(README, encoding="utf-8") as handle:
        return re.findall(r"```python\n(.*?)```", handle.read(), re.S)


class Readme(WithServer):
    """Every ```python block of the README, in order, in one namespace with the names a script around them has."""

    def test_every_block_runs(self) -> None:
        blocks = readme_blocks()
        self.assertGreaterEqual(len(blocks), 8)
        logger = logging.getLogger("olssigo")
        before = list(logger.handlers)
        self.addCleanup(lambda: setattr(logger, "handlers", before))
        response = Response(URL, html_v1())
        ns: Dict[str, Any] = {"url": URL, "html": html_v1(), "save": self.saved.extend, "tab": self.tab,
                              "requests": sys.modules["requests"], "response": response,
                              "MySlackHandler": logging.NullHandler}
        for i, block in enumerate(blocks):
            if "should_rebuild" in block:
                self.tab.html = self.tab.capture_html = html_v2()         # the site changed its layout
            with self.subTest(block=i, first_line=block.splitlines()[0]), contextlib.redirect_stdout(io.StringIO()):
                exec(compile(block, f"README.md block {i}", "exec"), ns)   # noqa: S102 — our own README
        self.assertTrue(self.saved, "the first block saved the rows")
        self.assertIn(ns["reading"].verdict, ("ok", "stale"))
        self.assertIn(ns["result"].status, ("ready", "adopted", "rejected"), "the rebuild block rebuilt")
        self.assertEqual(len(self.server.rescan_bodies), 1, "one rebuild")
        self.assertEqual(len(ns["readings"]), 1, "the asyncio block read the group")

    def test_the_first_block_is_the_loop(self) -> None:
        """The first block is the user's loop over a group's pages, each read with its own map."""
        first = readme_blocks()[0]
        self.assertIn('olssigo.group("grp_..."', first)
        self.assertIn("for page in pages:", first)
        self.assertIn("page.read(", first)
        self.assertIn("reading.rows()", first)
        self.assertLessEqual(len(first.splitlines()), 20)


if __name__ == "__main__":
    unittest.main()
