"""The examples and every Python block of the README, docs/ and the skill run — each against the fake server, with
stand-ins for what the user's script has (`requests`, Scrapy, Playwright, httpx). No network."""

from __future__ import annotations

import asyncio
import concurrent.futures.process  # noqa: F401 — with_processes.py's pool; loaded before patch.dict(sys.modules) drops it
import contextlib
import importlib
import inspect
import io
import json
import logging
import os
import re
import sys
import tempfile
import textwrap
import types
import unittest
from typing import Any, Dict, List
from unittest import mock

from fake_server import FakeServer, handle_of, no_sleep
from support import PROJECT
from olssigo import (BuildReason, BuildStatus, MemoryCache, Olssigo, RebuildRules, RobotsCheck, RobotsState, Rules,
                     Verdict, settings)
from world import URL, captured, html_v1, html_v2, map_v1, map_v2

SDK = PROJECT
EXAMPLES = os.path.join(SDK, "examples")
README = os.path.join(SDK, "README.md")
#: The key the README and the examples write — the fake server takes it.
PLACEHOLDER_KEY = "olg_..."
NOTICE = "https://board.example/notice"
SIGN_IN = '<html><body><h1>Sign in</h1><form><input name="id"><input name="password"></form></body></html>'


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

    def wait_for_load_state(self, state: str, **kw: Any) -> None:
        self.waited_for = state

    def evaluate(self, script: str) -> Any:
        shot = captured(self.capture_html, url=self.url)
        if '"robots_chars"' in script:                       # `pages.capture_script()`: what the page is like, too
            shot.update(charset="UTF-8", settled=True, truncated=False, node_count=len(shot["nodes"]), grown=[], page={
                "checked_at": "2026-12-28T00:00:00.000Z", "title": "Sign in", "robots": {"status": 404, "text": ""},
                "meta_robots": None, "scripts": [], "cookies": [], "raw": None})
            return json.dumps(shot)
        return shot

    def close(self) -> None:
        pass


class Session:
    """A `requests.Session` with a cookie jar: the site gives its list only to one with cookies."""

    def __init__(self, pages: Dict[str, str]) -> None:
        self.pages, self.cookies = pages, {}   # type: ignore[var-annotated]

    def get(self, url: str, timeout=None) -> Response:
        return Response(url, self.pages.get(url, "<html></html>") if self.cookies else SIGN_IN)


def fake_modules(pages: Dict[str, str], tab: Tab) -> Dict[str, Any]:
    requests = types.ModuleType("requests")
    requests.Session = lambda: Session(pages)  # type: ignore[attr-defined]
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
    async_api = types.ModuleType("playwright.async_api")

    class Awaited:
        """The same page, browser or launcher, its calls awaited."""

        def __init__(self, of: Any) -> None:
            self._of = of

        def __getattr__(self, name: str) -> Any:
            async def call(*args: Any, **kw: Any) -> Any:
                given = getattr(self._of, name)(*args, **kw)
                if inspect.isawaitable(given):
                    return await given
                return Awaited(given) if isinstance(given, (Browser, Tab)) else given
            return call

    class AsyncPlaywright:
        chromium = Awaited(Playwright.chromium)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False
    async_api.async_playwright = AsyncPlaywright  # type: ignore[attr-defined]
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
            "playwright.sync_api": sync_api, "playwright.async_api": async_api, "httpx": httpx}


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
        self.assertEqual(mod.fetch(pages[URL], sleep=waits.append).text, html_v1(), "plain HTTP without a browser")
        tab = Tab("<html>rendered</html>")
        js = pages["https://board.example/js"]
        self.assertIs(mod.fetch(js, tab, sleep=waits.append), tab)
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

    def build_from(self, name: str, text: str, **constants: Any) -> List[str]:
        """Run the example on a file of this text; the lines it printed."""
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, name)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(text)
            mod = self.example("build_from_list")
            out = io.StringIO()
            constants.setdefault("check_robots", lambda url: RobotsCheck(RobotsState.ALLOWED))
            self.slept = mock.MagicMock()
            with mock.patch.multiple(mod, FILE=path, **constants), contextlib.redirect_stdout(out), \
                    mock.patch.object(mod.time, "sleep", self.slept):
                mod.main()
        return out.getvalue().splitlines()

    def test_build_from_list_run_again(self) -> None:
        self.server.build_maker = lambda body: map_v1()
        text = f"{URL}\n\nhttps://a.example/1\nhttps://a.example/2?b=1\nhttps://a.example/1\n"
        reads = Rules(core=("text",))                                      # a field the sample map has
        self.assertEqual(self.build_from("urls.txt", text, RULES=reads), ["sent within a day: pending 2 · credits 0"])
        self.assertEqual([b["url"] for b in self.server.build_bodies], ["https://a.example/1", "https://a.example/2?b=1"])
        self.assertEqual(self.tab.waited_for, "networkidle", "a list the page fetches later is there too")
        with mock.patch.object(sys.modules["playwright.async_api"], "async_playwright", None):   # no browser either
            self.assertEqual(self.build_from("urls.txt", text), ["sent within a day: pending 2 · credits 0"])
            self.server.make_builds()
            self.assertEqual(self.build_from("urls.txt", text, RULES=reads),
                             ["sent within a day: created 2 · credits 20"])
            self.assertEqual(self.build_from("urls.txt", text, RULES=Rules(core=("text", "price_9")))[1:],
                             ["  look at the map: https://a.example/1 has no price_9",
                              "  look at the map: https://a.example/2?b=1 has no price_9"])
        self.assertEqual(len(self.server.build_bodies), 2, "sent once")

    def test_build_from_list_csv(self) -> None:
        self.server.build_maker = lambda body: None
        text = "\ufeffname,URL\nA,https://a.example/1\nB\nC, https://c.example/x \n"
        self.build_from("sites.CSV", text)
        self.assertEqual([b["url"] for b in self.server.build_bodies], ["https://a.example/1", "https://c.example/x"])
        self.server.make_builds()
        self.assertEqual(self.build_from("sites.CSV", text), [
            "sent within a day: nothing_found 2 · credits 4", "  nothing_found: https://a.example/1",
            "  nothing_found: https://c.example/x"])
        self.build_from("plain.csv", "https://d.example/1,D\nhttps://d.example/2,E\n")
        self.assertEqual([b["url"] for b in self.server.build_bodies[2:]], ["https://d.example/1", "https://d.example/2"])

    def test_build_from_list_stops_and_goes_on(self) -> None:
        self.server.build_maker = lambda body: map_v1()
        text = "".join(f"https://a.example/{n}\n" for n in range(6))
        lines = self.build_from("urls.txt", text, MAX_NEW=2)
        self.assertEqual(lines, ["stopped: 2 new addresses in one run (MAX_NEW)",
                                 "sent within a day: pending 2 · credits 0"])
        self.assertEqual(len(self.server.build_bodies), 2)
        for status, code, said in ((402, "insufficient_credits", "no_credits"), (503, "queue_full", "busy")):
            self.server.fail(status, path="/v1/sdk/builds", code=code, method="POST")
            lines = self.build_from("urls.txt", text)
            self.assertEqual((len(self.server.build_bodies), lines[0]), (2, f"stopped: {said}"))
        for delay, waits, left in ((None, [0, 0, 0], []), (10.0, [0, 10, 0], []),
                                   (3600.0, [0, 0], ["left for a later run: https://a3600.example/2 "
                                                     "(robots.txt: 3600s between two pages)"])):
            with self.subTest("the pause a site asks for between two of its pages", delay=delay):
                site, asks = f"https://a{delay or 0:.0f}.example", RobotsCheck(RobotsState.ALLOWED, None, delay)
                lines = self.build_from("urls.txt", f"{site}/1\n{site}/2\n{site.replace('//a', '//b')}/1\n",
                                        check_robots=lambda url, asks=asks: asks)
                self.assertEqual([round(call.args[0]) for call in self.slept.call_args_list], waits)
                self.assertEqual(lines[:-1], left)
        del self.server.build_bodies[2:]
        closed = RobotsCheck(RobotsState.DISALLOWED, "Disallow: /")
        lines = self.build_from("urls.txt", text, check_robots=lambda url: closed)
        self.assertEqual((len(self.server.build_bodies), len(lines)), (2, 5))
        self.assertEqual(lines[0], "left out by robots.txt: https://a.example/2 Disallow: /")

        def goto(url: str, **kw: Any) -> None:
            self.tab.url = url
            if url.endswith("/2"):
                raise RuntimeError("net::ERR_NAME_NOT_RESOLVED\nmore")
        with mock.patch.object(self.tab, "goto", goto):
            lines = self.build_from("urls.txt", text)
        self.assertEqual(lines, ["not opened: https://a.example/2 net::ERR_NAME_NOT_RESOLVED",
                                 "sent within a day: pending 5 · credits 0"])

    def test_build_from_list_leaves_a_page_that_never_answers(self) -> None:
        """A page whose own script never ends: the browser's `evaluate` has no time limit, and the list would stop at
        that address on every run."""
        self.server.build_maker = lambda body: map_v1()
        real = self.tab.evaluate
        with mock.patch.object(self.tab, "evaluate", lambda script: (
                asyncio.sleep(3600) if self.tab.url.endswith("/2") else real(script))):
            lines = self.build_from("urls.txt", "".join(f"https://a.example/{n}\n" for n in (1, 2, 3)),
                                    MAX_CAPTURE=0.05)
        self.assertEqual(lines, ["not opened: https://a.example/2 TimeoutError",
                                 "sent within a day: pending 2 · credits 0"])
        self.assertEqual([b["url"] for b in self.server.build_bodies], ["https://a.example/1", "https://a.example/3"])
        with mock.patch.dict(sys.modules, {"playwright.async_api": None}), self.assertRaises(ImportError):
            self.build_from("urls.txt", "https://a.example/4\n")          # no Playwright: said once, not of each page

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


DOCS = os.path.join(SDK, "docs")
DOCS_PAGES = [os.path.join(DOCS, name) for name in sorted(os.listdir(DOCS)) if name.endswith(".md")]
#: What a coding agent reads about the SDK.
SKILL = os.path.join(SDK, "skills", "olssigo", "SKILL.md")


def blocks_of(path: str, section: str = "") -> List[str]:
    """The ```python blocks of a page of the docs, or of one `## section` of it."""
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    if section:
        text = text.split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
    return [textwrap.dedent(block) for block in re.findall(r"^ *```python\n(.*?)^ *```", text, re.M | re.S)]


def headings(path: str) -> List[str]:
    """The anchors GitHub gives the headings of a page."""
    with open(path, encoding="utf-8") as handle:
        text = re.sub(r"```.*?```", "", handle.read(), flags=re.S)
    return [re.sub(r"[^\w\- ]", "", line).strip().lower().replace(" ", "-")
            for line in re.findall(r"^#+ (.+)$", text, re.M)]


class DocsPaging(WithServer):
    """PG-10 — the Paging blocks of docs/fetching.md, in order, in one namespace."""

    def test_the_paging_blocks_run(self) -> None:
        blocks = blocks_of(os.path.join(DOCS, "fetching.md"), "Paging")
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
                exec(compile(block, f"fetching.md Paging block {i}", "exec"), ns)   # noqa: S102 — our own docs
        self.assertEqual(len(self.saved), 3, "page 1's rows")
        self.assertEqual(asked[:2], [URL, "https://board.example/list?p=2"], "next_page followed")
        self.assertEqual(ns["addresses"], [f"https://board.example/list?p={n}" for n in (1, 2, 3)])
        self.assertEqual(asked[-2:], [URL + "?page=2", URL + "?page=3"])


class DocsCookies(WithServer):
    """docs/fetching.md, "Pages that need your cookies": a page whose list the scan did not find in the plain HTML."""

    def setUp(self) -> None:
        super().setUp()
        signed_in = map_v1()
        signed_in["page"]["units"]["set_0"]["in_raw_html"] = False
        self.server.put(URL, body=signed_in, extracted_at="2026-11-02T00:00:00Z", group="grp_...")
        (self.page,) = self.olssigo().group("grp_...", rules=Rules(rebuild=RebuildRules()))

    def test_the_cookies_block_runs(self) -> None:
        (block,) = blocks_of(os.path.join(DOCS, "fetching.md"), "Pages that need your cookies")
        ns: Dict[str, Any] = {"page": self.page, "requests": sys.modules["requests"], "cookies": {"session": "1"}}
        exec(compile(block, "fetching.md cookies block", "exec"), ns)   # noqa: S102 — our own docs
        self.assertEqual((ns["reading"].verdict, len(ns["reading"].rows())), (Verdict.OK, 3))

    def test_a_sign_in_form_at_the_same_address(self) -> None:
        reading = self.page.read(Response(URL, SIGN_IN))
        self.assertEqual((reading.verdict, reading.should_rebuild), (Verdict.NEEDS_BROWSER, False))
        self.assertIn("cookies", reading.problems[0].text)
        self.tab.html, self.tab.url = SIGN_IN, URL
        drawn = self.page.read(self.tab)
        self.assertEqual((drawn.verdict, drawn.should_rebuild), (Verdict.STALE, True))

    def test_sent_to_the_sign_in_page(self) -> None:
        self.assertEqual(self.page.read(Response("https://board.example/login", SIGN_IN)).verdict, Verdict.MOVED)


class DocsLinks(unittest.TestCase):
    """Every link of the README, docs/ and the skill to a page of ours reaches it, and its heading."""

    def test_links(self) -> None:
        ours = re.compile(r"https://(github|raw\.githubusercontent)\.com/olssigo/olssigo-python/((blob|tree)/)?main/")
        for path in [README, SKILL, *DOCS_PAGES]:
            with open(path, encoding="utf-8") as handle:
                text = re.sub(r"```.*?```|`[^`\n]*`", "code", handle.read(), flags=re.S)
            links = re.findall(r"\]\(([^)\s]+)\)|^\[[^\]]+\]: (\S+)$", text, re.M)
            names = set(re.findall(r"^\[([^\]]+)\]: \S+$", text, re.M))
            used = set(re.findall(r"\[([a-z]+)\](?![:(\[])", text))                  # [text][name] and [name]
            self.assertEqual(used, names, os.path.basename(path))
            for link in ("".join(found) for found in links):
                here = os.path.dirname(path)
                if ours.match(link):
                    link, here = ours.sub("", link), SDK
                elif "://" in link:
                    continue
                name, _, heading = link.partition("#")
                target = os.path.normpath(os.path.join(here, name)) if name else path
                with self.subTest(os.path.basename(path), link=link):
                    self.assertTrue(os.path.exists(target))
                    if heading:
                        self.assertIn(heading, headings(target))


class Skill(unittest.TestCase):
    """The skill has the head that tools reading skills look for (agentskills.io)."""

    def test_the_head(self) -> None:
        with open(SKILL, encoding="utf-8") as handle:
            head = handle.read().split("---\n")[1]
        fields = dict(line.split(": ", 1) for line in head.splitlines())
        self.assertEqual(fields["name"], os.path.basename(os.path.dirname(SKILL)))
        self.assertLessEqual(len(fields["description"]), 1024)
        self.assertNotIn(": ", fields["description"], "one YAML line without quotes")


class DocsNames(unittest.TestCase):
    """The table of names in docs/reference.md has every status and reason a build can give."""

    def test_build_status_and_reason(self) -> None:
        with open(os.path.join(DOCS, "reference.md"), encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        for names in (BuildStatus, BuildReason):
            with self.subTest(names.__name__):
                (line,) = [row for row in lines if row.startswith(f"| `{names.__name__}` | ")]
                self.assertEqual(set(re.findall(r"`([A-Z_]+)`", line)), {name.name for name in names})


class DocsRun(WithServer):
    """Every ```python block of the README and of each page of docs/, in order, in one namespace per page with the names
    a script around them has."""

    def run_page(self, path: str, robots: RobotsState = RobotsState.DISALLOWED) -> Dict[str, Any]:
        logger = logging.getLogger("olssigo")
        before = list(logger.handlers)
        self.addCleanup(lambda: setattr(logger, "handlers", before))
        self.server.add_group("grp_aaa...", "News")
        self.server.add_group("grp_bbb...", "Notices")
        self.server.build_maker = lambda body: map_v1()
        olssigo = self.olssigo()
        rules = Rules(core=("text",))
        pages = olssigo.group("grp_...", rules=rules)
        page = next(p for p in pages if p.url == URL)
        ns: Dict[str, Any] = {
            "url": URL, "html": html_v1(), "response": Response(URL, html_v1()), "tab": self.tab, "rules": rules,
            "requests": sys.modules["requests"], "save": self.saved.extend, "cookies": {"session": "1"},
            "olssigo": olssigo, "pages": pages, "page": page, "reading": page.read(html_v1()),
            "urls": ["https://a.example/1"], "news_urls": ["https://a.example/2"], "notice_urls": [URL]}
        for i, block in enumerate(blocks_of(path)):
            if "should_rebuild" in block:
                self.tab.html = self.tab.capture_html = html_v2()         # the site changed its layout
            with self.subTest(os.path.basename(path), block=i, first_line=block.splitlines()[0]), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch("time.sleep", lambda seconds: self.server.make_builds()), \
                    mock.patch("olssigo.check_robots", lambda url: RobotsCheck(robots, "Disallow: /")):
                exec(compile(block, f"{os.path.basename(path)} block {i}", "exec"), ns)   # noqa: S102 — our own docs
        return ns

    def test_the_readme(self) -> None:
        ns = self.run_page(README)
        self.assertTrue(self.saved, "the first block saved the rows")
        self.assertEqual([b["url"] for b in self.server.build_bodies], ["https://example.com/news",
                                                                        "https://example.com/board?code=notice"])
        self.assertIn(ns["result"].status, ("ready", "adopted", "rejected", "pending"), "the rebuild block rebuilt")
        self.assertEqual(len(self.server.rescan_bodies), 1, "one rebuild")

    def test_every_page_of_the_docs(self) -> None:
        for path in DOCS_PAGES:
            ns, name = self.run_page(path), os.path.basename(path)
            if name == "loading.md":
                self.assertEqual(len(ns["readings"]), 1, "the asyncio block read the group")
            if name == "first-maps.md":
                self.assertEqual([b["url"] for b in self.server.build_bodies], ["https://a.example/1"])

    def test_the_skill(self) -> None:
        with mock.patch.dict(os.environ, {"OLSSIGO_API_KEY": PLACEHOLDER_KEY}):
            self.run_page(SKILL, RobotsState.ALLOWED)
        self.assertEqual([b["url"] for b in self.server.build_bodies], ["https://a.example/1"])
        self.assertEqual(len(self.server.rescan_bodies), 1, "one rebuild")

    def test_the_first_block_is_the_loop(self) -> None:
        """The first block is the user's loop over a group's pages, each read with its own map."""
        first = blocks_of(README)[0]
        self.assertIn('olssigo.group("grp_..."', first)
        self.assertIn("for page in pages:", first)
        self.assertIn("page.read(", first)
        self.assertIn("reading.rows()", first)
        self.assertLessEqual(len(first.splitlines()), 20)


if __name__ == "__main__":
    unittest.main()
