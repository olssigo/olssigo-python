"""The examples and every Python block of the README run — each against the fake server, with stand-ins for what the
user's script has (`requests`, Scrapy, Playwright). No network."""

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
from olssigo import MemoryCache, Olssigo, settings
from world import URL, captured, html_v1, html_v2, map_v1, map_v2

SDK = PROJECT
EXAMPLES = os.path.join(SDK, "examples")
README = os.path.join(SDK, "README.md")
#: The key the README and the examples write — the fake server takes it.
PLACEHOLDER_KEY = "olg_..."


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
        self.meta = {"map": page_id, "page_no": page_no}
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
        self.server.add_group("grp_city", "City")             # the group the README and with_maps.py name
        self.server.move("board.example/list", "grp_city")
        self.server.rescan_builder = lambda body, current: map_v2()
        patch = mock.patch.object(settings, "API_URL", self.server.url)
        patch.start()
        self.addCleanup(patch.stop)
        no_sleep(self)
        self.saved: List[Any] = []
        self.logged: List[Any] = []
        self.tab = Tab(html_v1())
        modules = fake_modules({URL: html_v1()}, self.tab)
        patcher = mock.patch.dict(sys.modules, modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        if EXAMPLES not in sys.path:
            sys.path.insert(0, EXAMPLES)

    def example(self, name: str):
        sys.modules.pop(name, None)
        module = importlib.import_module(name)
        self.addCleanup(sys.modules.pop, name, None)
        return module

    def kit(self, **kw: Any) -> Olssigo:
        return Olssigo(PLACEHOLDER_KEY, **kw)


class Examples(WithServer):

    def test_with_requests(self) -> None:
        mod = self.example("with_requests")
        with mock.patch.object(mod, "save", lambda url, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            mod.scrape(self.kit(), [URL, "https://elsewhere.example/"])
        self.assertEqual(len(self.saved), 3)
        self.assertEqual(self.logged, [("https://elsewhere.example/", "no_map", ["no map for https://elsewhere.example/"])])

    def test_with_scrapy(self) -> None:
        mod = self.example("with_scrapy")
        spider = mod.BoardSpider()
        spider.olssigo = self.kit()
        page_id = self.server.pages[handle_of(URL)]["page_id"]
        self.assertEqual(list(spider.start_requests()), [("request", URL, {"map": page_id, "page_no": 1})],
                         "the start requests are the maps, each with its Page ID")
        self.assertTrue(self.server.seen("/v1/sdk/sync"), "the spider loads the maps as it starts")
        items = list(spider.parse(ScrapyResponse(URL, html_v1(), page_id)))
        self.assertEqual(len([i for i in items if isinstance(i, dict)]), 3)
        self.assertEqual(items[-1], ("follow", "https://board.example/list?p=2", {"map": page_id, "page_no": 2}),
                         "the next page is read with the same map")
        page_two = list(spider.parse(ScrapyResponse("https://board.example/list?p=2", html_v1(), page_id, page_no=2)))
        self.assertEqual(len([i for i in page_two if isinstance(i, dict)]), 3, "page 2 read with the page's map")
        with self.assertLogs("spider", "WARNING"):
            self.assertEqual(list(spider.parse(ScrapyResponse(URL, html_v2(), page_id))), [])

    def test_with_playwright_rebuilds_a_stale_page(self) -> None:
        mod = self.example("with_playwright")
        tab = Tab(html_v2())                                  # the site changed; the map is the old layout's
        with mock.patch.object(mod, "save", lambda url, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            mod.scrape(self.kit(auto_replace="same_keys"), tab)       # the addresses are the maps
        self.assertEqual(self.logged[0][:3], (URL, "rebuild", "replaced"))
        self.assertEqual(len(self.saved), 3, "read again with the rebuilt map")

    def test_with_maps(self) -> None:
        from olssigo import RebuildStatus
        mod = self.example("with_maps")
        self.server.put("https://board.example/notice", body=map_v1(), group="grp_city", alias="Notices")
        self.server.put("https://elsewhere.example/list", body=map_v1())              # another group — not collected
        stored: List[Any] = []
        pages = {URL: html_v1(), "https://board.example/notice": html_v2()}
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, pages[url])   # type: ignore[attr-defined]
        tabs = {}

        def tab_on(url):
            tabs[url] = Tab(html_v2())
            tabs[url].goto(url)
            return tabs[url]
        with mock.patch.object(mod, "upsert", lambda key, row: stored.append(tuple(mod.key_of(key, row)))), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            read = mod.run(self.kit(pages=mod.PAGES), rebuild_with=tab_on)
        self.assertEqual([p.verdict for p in read], ["stale", "ok"] if read[0].url != URL else ["ok", "stale"])
        self.assertEqual(len(stored), 3)
        self.assertEqual({k for k, _, _ in stored}, {self.server.pages[handle_of(URL)]["page_id"]}, "rows by Page ID")
        (rebuilt,) = [a for a in self.logged if a[1] == "rebuild"]
        self.assertEqual((rebuilt[0], rebuilt[2]), ("Notices", RebuildStatus.REPLACED),
                         "the page's PageOptions set auto_replace=ALWAYS for that page")
        self.assertEqual(list(tabs), ["https://board.example/notice"])

    def test_with_maps_adopts_what_is_ready(self) -> None:
        """Without the page's `auto_replace=ALWAYS`, a rebuilt map is `ready` — the example adopts it, so the page is
        not left stale (and rebuilt, and charged, again)."""
        from olssigo import RebuildStatus
        mod = self.example("with_maps")
        self.server.put("https://board.example/notice", body=map_v1(), group="grp_city", alias="Notices")
        pages = {URL: html_v1(), "https://board.example/notice": html_v2()}
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, pages[url])   # type: ignore[attr-defined]

        def tab_on(url):
            tab = Tab(html_v2())
            tab.goto(url)
            return tab
        with mock.patch.object(mod, "upsert", lambda key, row: None), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            mod.run(self.kit(), rebuild_with=tab_on)                  # no PageOptions: auto_replace NEVER
        (rebuilt,) = [a for a in self.logged if a[1] == "rebuild"]
        self.assertEqual(rebuilt[2], RebuildStatus.REPLACED, "ready, then adopted")
        self.assertEqual(len(self.server.adopted()), 1)

    def test_with_maps_picks_up_a_pending_rebuild_next_run(self) -> None:
        """With `wait` at 0 (the default) a rebuild the server has not finished is `pending`, and the example keeps no
        ticket: the next run's `rebuild()` picks it up and adopts it — one submit, one charge."""
        from olssigo import RebuildStatus
        mod = self.example("with_maps")
        self.server.rescan_builder = None                             # the server has not finished it
        self.server.put("https://board.example/notice", body=map_v1(), group="grp_city", alias="Notices")
        pages = {URL: html_v1(), "https://board.example/notice": html_v2()}
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, pages[url])   # type: ignore[attr-defined]

        def tab_on(url):
            tab = Tab(html_v2())
            tab.goto(url)
            return tab
        first = mod.make()
        self.assertEqual(first.wait, 0.0, "wait is 0 by default")
        with mock.patch.object(mod, "upsert", lambda key, row: None), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            mod.run(first, rebuild_with=tab_on)
        (pending,) = [a for a in self.logged if a[1] == "rebuild"]
        self.assertEqual(pending[2], RebuildStatus.PENDING)
        (rid,) = [r["id"] for r in self.server.rescans.values()]
        self.server.finish_rescan(rid, map_v2())
        self.logged.clear()
        with mock.patch.object(mod, "upsert", lambda key, row: None), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            mod.run(mod.make(), rebuild_with=tab_on)                  # the next run — a new client, the same cache
        (later,) = [a for a in self.logged if a[1] == "rebuild"]
        self.assertEqual(later[2], RebuildStatus.REPLACED, "picked up, ready, adopted")
        self.assertEqual(len(self.server.rescan_bodies), 1, "submitted once")
        self.assertEqual(len(self.server.adopted()), 1)

    def test_keep_by_condition_reads_a_marked_unit(self) -> None:
        """A unit a rebuild could not fix (`unrepaired_at`) is still chosen and read: the mark stays after its part
        comes back, so leaving it out would lose its rows for good. Here the part is back — its rows are saved."""
        from olssigo import Verdict
        mod = self.example("keep_by_condition")
        m = map_v1()
        m["extract"]["lists"][0]["sets"][0]["fields"][0]["role"] = "title"
        m["meta"]["baseline"]["units"]["set_0"]["record_count"] = 6
        m["meta"]["baseline"]["units"]["set_0"]["unrepaired_at"] = "2026-12-01T00:00:00.000Z"
        self.server.put(URL, body=m, extracted_at="2026-11-02T00:00:00Z", group="grp_city")
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, html_v1(rows=6))   # type: ignore[attr-defined]
        kit = self.kit()
        (line,) = [x for x in kit.maps(group="grp_city") if x.url == URL]
        self.assertEqual([u.list_key for u in mod.chosen(kit, line)], ["job_7f3a.list_0"], "marked, still chosen")
        saved: List[Any] = []
        with mock.patch.object(mod, "save", lambda page_id, rows: saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: None):
            self.assertEqual(mod.collect(kit, line), Verdict.OK)
        self.assertEqual(len(saved), 6, "the part is back: its rows are saved")
        self.assertIsNotNone(kit.read(html_v1(rows=6), map=line).units[0].unrepaired_at, "the mark stays")

    def test_keep_by_condition(self) -> None:
        """A list with a title and six rows at the scan is chosen, read alone and saved; a page whose only list had
        three rows is not read at all. The schema gives the same choice for the tables. A list chosen at the scan that
        holds too few rows this time keeps nothing, so the page is told to be rescanned."""
        from olssigo import Verdict
        mod = self.example("keep_by_condition")

        def titled(record_count: int) -> Dict[str, Any]:
            m = map_v1()
            m["extract"]["lists"][0]["sets"][0]["fields"][0]["role"] = "title"
            m["meta"]["baseline"]["units"]["set_0"]["record_count"] = record_count
            return m
        notice = "https://board.example/notice"
        self.server.put(URL, body=titled(6), extracted_at="2026-11-02T00:00:00Z", group="grp_city")
        self.server.put(notice, body=titled(3), alias="Notices", group="grp_city")
        pages = {URL: html_v1(rows=6), notice: html_v1()}
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, pages[url])   # type: ignore[attr-defined]
        saved: List[Any] = []
        kit = self.kit()
        with mock.patch.object(mod, "save", lambda page_id, rows: saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)), \
                mock.patch.object(kit, "read", wraps=kit.read) as read:
            verdicts = dict(zip([m.url for m in kit.maps(group="grp_city")], mod.run(kit), strict=True))
        self.assertEqual(verdicts, {URL: Verdict.OK, notice: None})
        self.assertEqual(len(saved), 6)
        self.assertEqual([a[0] for a in self.logged], ["Notices"])
        (call,) = read.call_args_list
        self.assertEqual([u.list_key for u in call.kwargs["units"]], ["job_7f3a.list_0"], "read with units=")
        page_id = self.server.pages[handle_of(URL)]["page_id"]
        self.assertEqual(mod.tables(kit), [(page_id, "job_7f3a.list_0", ["text", "text_2"])])
        pages[URL] = html_v1(rows=3)                                          # fewer rows this time
        line = next(m for m in kit.maps(group="grp_city") if m.url == URL)
        with mock.patch.object(mod, "save", lambda page_id, rows: None), \
                mock.patch.object(mod, "log", lambda *a: None):
            self.assertEqual(mod.collect(kit, line), Verdict.STALE, "chosen at the scan, too few rows this time")

    def test_keep_by_condition_and_the_place(self) -> None:
        """Where the map knows the list was narrow at the scan (a fifth of the page's width), it is not chosen — the
        page is not read; a list half the page wide or more is read and kept as before."""
        from olssigo import Verdict
        mod = self.example("keep_by_condition")

        def titled(width: int) -> Dict[str, Any]:
            m = map_v1()
            m["extract"]["lists"][0]["sets"][0]["fields"][0]["role"] = "title"
            m["meta"]["baseline"]["units"]["set_0"].update(record_count=6, place={
                "x": 0, "y": 100, "w": width, "h": 300, "page_w": 1000, "page_h": 2000})
            return m
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, html_v1(rows=6))  # type: ignore[attr-defined]
        for width, verdict, tables in ((200, None, 0), (500, Verdict.OK, 1)):
            with self.subTest(width=width):
                self.server.put(URL, body=titled(width), extracted_at=f"2026-11-0{2 + width // 500}T00:00:00Z",
                                group="grp_city")
                kit = self.kit(cache=MemoryCache())
                with mock.patch.object(mod, "save", lambda page_id, rows: None), \
                        mock.patch.object(mod, "log", lambda *a: None):
                    self.assertEqual(mod.run(kit), [verdict])
                self.assertEqual(len(mod.tables(kit)), tables)

    def test_fetch_plan(self) -> None:
        """MF-05 — HTTP or a browser by `mode`, the scan's viewport · locale · `wait_for`, each site's `delay`."""
        mod = self.example("fetch_plan")
        mod.LAST.clear()
        browser = map_v1()
        browser["page"]["units"]["set_0"]["in_raw_html"] = False
        browser["page"].setdefault("permission", {})["robots"] = {"state": "allowed", "crawl_delay": 5}
        self.server.put("https://board.example/js", body=browser, group="grp_city")
        closed = map_v1()
        closed["page"].setdefault("permission", {})["robots"] = {"state": "disallowed"}
        self.server.put("https://board.example/closed", body=closed, group="grp_city")
        kit = Olssigo(PLACEHOLDER_KEY, cache=MemoryCache())
        lines = {line.url: line for line in kit.maps(group="grp_city")}
        waits: List[float] = []
        self.assertEqual(mod.fetch(kit, lines[URL], sleep=waits.append), html_v1(), "plain HTTP when not browser")
        tab = Tab("<html>rendered</html>")
        self.assertEqual(mod.fetch(kit, lines["https://board.example/js"], tab, sleep=waits.append),
                         "<html>rendered</html>")
        plan = kit.fetch_plan(lines["https://board.example/js"])
        self.assertEqual((tab.url, tab.viewport_size, tab.waited_for), (plan.url, plan.viewport, plan.wait_for))
        self.assertEqual(tab.extra_headers, {"Accept-Language": ", ".join(plan.locale)})
        self.assertEqual(len(waits), 1, "the second request to board.example waits its delay")
        self.assertGreater(waits[0], 4)
        page = kit.read(mod.fetch(kit, lines[URL], sleep=waits.append), map=lines[URL])
        self.assertEqual(page.verdict, "ok", "read(html, map=m) — at the page's address")
        line = lines["https://board.example/closed"]
        asked: List[str] = []
        sys.modules["requests"].get = lambda url, timeout=None: asked.append(url)  # type: ignore[attr-defined]
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertIsNone(mod.fetch(kit, line, sleep=waits.append), "robots.txt disallows it: not fetched")
        self.assertEqual(asked, [])
        self.assertIn("robots.txt disallows", said.getvalue())

    def test_fetch_plan_follows_the_render_advice(self) -> None:
        """A page plain HTTP gets a block screen for: the advice is a browser, so the tab fetches it once more and the
        read with `rendered=True` is ok. A page that reads ok is fetched once."""
        mod = self.example("fetch_plan")
        mod.LAST.clear()
        sized = map_v1()
        sized["page"]["fetch"]["raw_elements"] = 2000                  # the map knows the page's size
        sized["page"].setdefault("permission", {})["robots"] = {"state": "allowed", "crawl_delay": 5}
        self.server.put("https://board.example/sized", body=sized, group="grp_city")
        kit = Olssigo(PLACEHOLDER_KEY, cache=MemoryCache())
        line = {ln.url: ln for ln in kit.maps(group="grp_city")}["https://board.example/sized"]
        screen = ('<html><body><h1>Access is temporarily limited</h1><form><input name="a"><input name="b"></form>'
                  '</body></html>')
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, screen)  # type: ignore[attr-defined]
        tab, waits = Tab(html_v1()), []
        page = mod.read_page(kit, line, tab, sleep=waits.append)
        self.assertEqual((page.verdict, tab.url), ("ok", "https://board.example/sized"), "read again from the browser")
        self.assertEqual(len(waits), 1, "the second request waits the site's delay")
        sys.modules["requests"].get = lambda url, timeout=None: Response(url, html_v1())  # type: ignore[attr-defined]
        mod.LAST.clear()
        other = Tab(html_v1())
        self.assertEqual(mod.read_page(kit, line, other, sleep=waits.append).verdict, "ok")
        self.assertEqual(other.url, "", "no advice, no browser")

    def test_with_asyncio(self) -> None:
        mod = self.example("with_asyncio")
        browser = map_v1()
        browser["page"]["units"]["set_0"]["in_raw_html"] = False
        self.server.put("https://board.example/js", body=browser, group="grp_city")
        with mock.patch.object(mod, "save", lambda m, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            pages = asyncio.run(mod.scrape(self.kit()))
        self.assertEqual(len(self.saved), 3, "the HTTP page's rows")
        self.assertEqual(sum(p is None for p in pages), 1, "the browser page is left to your browser code")
        self.assertEqual([a[1:] for a in self.logged], [("needs a browser",)])

    def test_with_asyncio_skips_what_robots_disallows(self) -> None:
        mod = self.example("with_asyncio")
        closed = map_v1()
        closed["page"].setdefault("permission", {})["robots"] = {"state": "disallowed"}
        self.server.put("https://board.example/closed", body=closed, group="grp_city")
        asked: List[str] = []
        real = sys.modules["httpx"].AsyncClient.get

        async def get(client, url, timeout=None):
            asked.append(url)
            return await real(client, url, timeout=timeout)
        with mock.patch.object(sys.modules["httpx"].AsyncClient, "get", get), \
                mock.patch.object(mod, "save", lambda m, rows: self.saved.extend(rows)), \
                mock.patch.object(mod, "log", lambda *a: self.logged.append(a)):
            asyncio.run(mod.scrape(self.kit()))
        self.assertNotIn("https://board.example/closed", asked, "not fetched")
        self.assertEqual([a[1:] for a in self.logged], [("robots.txt disallows it — skipped",)])
        self.assertEqual(len(self.saved), 3, "the other page's rows")

    def test_with_processes(self) -> None:
        mod = self.example("with_processes")
        kit = self.kit()
        kit.maps(group="grp_city")
        self.server.clear()
        done = mod.read_all(kit, {URL: html_v1(), URL + "?p=2": html_v1()}, workers=2)
        self.assertEqual([(url, verdict, len(rows)) for url, verdict, rows in done],
                         [(URL, "ok", 3), (URL + "?p=2", "ok", 3)])
        self.assertEqual(self.server.seen(""), [], "the workers asked the server nothing")

    def test_with_playwright_opens_as_the_plan_says(self) -> None:
        mod = self.example("with_playwright")
        tab = Tab(html_v1())
        tab.viewport_size = {"width": 1, "height": 1}
        with mock.patch.object(mod, "save", lambda url, rows: self.saved.extend(rows)):
            kit = self.kit()
            mod.scrape(kit, tab)
        plan = kit.fetch_plan(URL)
        self.assertEqual(tab.viewport_size, plan.viewport or {"width": 1440, "height": 900})
        self.assertEqual(getattr(tab, "waited_for", None), plan.wait_for)
        self.assertEqual(len(self.saved), 3)

    def test_events(self) -> None:
        mod = self.example("events")
        alerts: List[str] = []
        logger = logging.getLogger("olssigo")
        self.addCleanup(logger.removeHandler, mod.ALERTS)
        page_id = self.server.pages[handle_of(URL)]["page_id"]
        with mock.patch.object(mod, "send_alert", alerts.append):
            olssigo = mod.make()
            olssigo.maps(group="grp_city")
            page = olssigo.read(html_v2(), url=URL)
        self.assertEqual(page.verdict, "stale")
        self.assertTrue(any("stale" in a and page_id in a for a in alerts), "the logger's line names the page")
        self.assertEqual(mod.to_do(olssigo, page), [("#scrapers", "stale", page_id)], "routed by the page's extra")
        self.assertEqual(mod.to_do(olssigo, olssigo.read(html_v1(), url=URL)), [], "a page that fits")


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
        kit = self.kit()
        asked: List[str] = []
        pages = {URL: html_v1()}

        def get(url, timeout=None):
            asked.append(url)
            return Response(url, pages.get(url, "<html></html>"))
        sys.modules["requests"].get = get  # type: ignore[attr-defined]
        ns: Dict[str, Any] = {"olssigo": kit, "requests": sys.modules["requests"], "save": self.saved.extend}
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
        self.assertGreaterEqual(len(blocks), 6)
        logger = logging.getLogger("olssigo")
        before = list(logger.handlers)
        self.addCleanup(lambda: setattr(logger, "handlers", before))
        kept: List[Any] = []
        self.tab.goto(URL)                                  # the README's `tab` is a browser tab on the page
        response = types.SimpleNamespace(status_code=200, headers={"content-type": "text/html"}, url=URL,
                                         content=html_v1().encode("utf-8"))
        ns: Dict[str, Any] = {"url": URL, "save": self.saved.extend, "keep": kept.append, "tab": self.tab,
                              "requests": sys.modules["requests"], "response": response,
                              "MySlackHandler": logging.NullHandler}
        for i, block in enumerate(blocks):
            with self.subTest(block=i, first_line=block.splitlines()[0]), contextlib.redirect_stdout(io.StringIO()):
                exec(compile(block, f"README.md block {i}", "exec"), ns)   # noqa: S102 — our own README
        self.assertTrue(self.saved, "the first block saved the rows")
        self.assertEqual(ns["page"].verdict, "ok")
        self.assertIn(ns["result"].status, ("ready", "replaced", "rejected", "skipped", "pending"))
        self.assertTrue(all(m.group == "grp_city" for m in ns["pages"]), "maps(group=…) kept that group")

    def test_the_first_block_is_the_kit(self) -> None:
        """The first block is the user's loop over a group's `maps()`, each page read with its own map."""
        first = readme_blocks()[0]
        self.assertIn('for m in olssigo.maps(group="grp_city"):', first)
        self.assertIn("olssigo.read(html, map=m)", first)
        self.assertIn("page.records()", first)


if __name__ == "__main__":
    unittest.main()
