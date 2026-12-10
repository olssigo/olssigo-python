"""Another screen instead of the page (a block, check, sign-in or maintenance screen sent with 200) is `blocked`, not
`stale` — the page read is far smaller than the map's page (①), or, with no size on the map, a rendered page has fewer
elements than the records the list had at scan time (②). Only for units that already have a stale reason. The HTML
here is made up: one line of text, two inputs and a large `<style>`, the shape of such screens.
"""

from __future__ import annotations

import copy
import unittest
from typing import Any, Dict
from unittest import mock

from fake_server import KEY, FakeServer, no_sleep
from gathered import gathered
from olssigo import Olssigo, Verdict, errors
from olssigo.engine import load
from olssigo.reader import _evidence, read
from test_read import URL, board_map

ROWS = 40


def big_page(rows: int = ROWS, record_tag: str = "li", links: int = 600) -> str:
    """A list page of real size: the list (`section` › `li`) and a large menu outside it."""
    items = "".join(f"<{record_tag}>{100 + i} <span>2026.11.{i % 28 + 1:02d}</span></{record_tag}>"
                    for i in range(rows))
    menu = "".join(f'<li><a href="/c/{i}"><span>Section {i}</span></a></li>' for i in range(links))
    return (f'<!doctype html><html><head><title>Board</title></head><body><header><nav><ul>{menu}</ul></nav></header>'
            f'<main><section><h2>Notice<span class="blind"> board</span></h2><ul>{items}</ul>'
            f'<div class="pager"><strong>1</strong><a href="?p=2">2</a><a href="?p=3">3</a></div></section></main>'
            f'<footer><p>Footer</p></footer></body></html>')


def limit_screen() -> str:
    """A screen saying access is limited for now: one sentence, a form with two inputs, a large stylesheet."""
    style = "".join(f".c{i}{{margin:{i}px;padding:{i}px;color:#{i:06x}}}" for i in range(2000))
    return (f'<!doctype html><html><head><title>Notice</title><style>{style}</style></head><body><div class="wrap">'
            f'<h1>Access is temporarily limited</h1><p>Please try again later.</p>'
            f'<form><input name="a"><input name="b"><button>Continue</button></form>'
            f'<p><a href="/">Home</a> · <a href="/help">Help</a></p></div></body></html>')


def spa_shell() -> str:
    return ('<!doctype html><html><head><script src="/static/app.js"></script></head>'
            '<body><div id="app"></div><script>boot()</script></body></html>')


def elements(html: str, rendered: bool = False) -> int:
    """The page size the verdict sees (`after.fetch.elements`)."""
    page = load(html, URL)
    return _evidence(html, page.doc, None, {}, 200, rendered)[2]["fetch"]["elements"]


def sized_map(raw: Any = None, rendered: Any = None, *, spa: bool = False, records: int = ROWS) -> Dict[str, Any]:
    m = board_map()
    m["meta"]["baseline"]["units"]["set_0"]["record_count"] = records
    fetch = m["page"]["fetch"]
    if raw is not None:
        fetch["raw_elements"] = raw
    if rendered is not None:
        fetch["rendered_elements"] = rendered
    if spa:                                            # the list is drawn by a script: not in the raw HTML
        fetch["js_rendered"] = True
        m["page"]["units"]["set_0"].update(js_rendered=True, in_raw_html=False)
    return m


class Sizes(unittest.TestCase):

    def test_the_fixtures(self) -> None:
        self.assertGreater(elements(big_page()), 1500)
        self.assertLess(elements(limit_screen()), 20, "a 2000-rule stylesheet is one element")
        self.assertLess(elements(spa_shell()), 10)

    def test_the_count_is_body_and_below(self) -> None:
        self.assertEqual(elements("<html><head><meta><title>t</title></head><body><p><b>x</b></p></body></html>"), 3)

    def test_rendered_rides_along_and_status_is_optional(self) -> None:
        page = load(spa_shell(), URL)
        self.assertEqual(_evidence(spa_shell(), page.doc, None, {}, None, True)[2]["fetch"],
                         {"rendered": True, "elements": elements(spa_shell())})
        self.assertEqual(_evidence(spa_shell(), page.doc, None, {}, 200)[2]["fetch"]["rendered"], False)


class CountedLikeTheBrowser(unittest.TestCase):
    """The SDK parses as a browser with scripting on: `<noscript>` content is text, `<template>` content is not in the
    document. A browser tab counts the same (the map's `rendered_elements`); the map's `raw_elements` is counted by
    the extension's DOMParser (scripting off), which also counts the elements inside `<noscript>`.

    Measured 2026-12-09 (counts only, the pages are not kept): the plain HTML of 79 benchmark
    pages in 17 languages — 48 the same, the rest at most 4.7% fewer with the SDK (never more), and the whole gap is
    `<noscript>` content (the same parser with scripting off equals DOMParser on all 79). Three saved rendered pages
    and three saved screens (a news home 3,375 · a captcha 86 · an access-limit screen 13): the same both ways. Against
    a 0.05 threshold a 4.7% undercount does not matter (a shrink to 5% is 20 times, not 1.05)."""

    PAGE = ('<!doctype html><html><head><style>p{color:red}</style></head><body><div><p>a</p></div>'
            '<noscript><img src="x.png"><div><a href="/">b</a></div></noscript>'
            '<template><span>t</span></template><svg><g><rect></rect></g></svg></body></html>')

    def test_noscript_content_is_text_template_content_is_out(self) -> None:
        # Chromium: DOMParser 11 (body div p noscript img div a template svg g rect) · a live tab 8 (no img div a)
        self.assertEqual(elements(self.PAGE), 8, "as a live tab counts it")
        self.assertEqual(11 - elements(self.PAGE), 3, "DOMParser also counts the three elements inside <noscript>")


class PlainRead(unittest.TestCase):
    """A map with sizes read with plain HTML: compared with the raw size."""

    def setUp(self) -> None:
        self.size = elements(big_page())
        self.map = sized_map(raw=self.size, rendered=self.size)

    def test_a_limit_screen_is_blocked(self) -> None:
        res = read(limit_screen(), self.map, URL, check=False)
        self.assertEqual(res.page.verdict, "blocked")
        self.assertEqual(res.lists[0].reasons[0], f"page elements {self.size} -> {elements(limit_screen())}")
        self.assertIn("no records matched", res.lists[0].reasons, "the stale reasons ride along")
        self.assertFalse(res.page.needs_browser)

    def test_the_real_page_is_ok(self) -> None:
        res = read(big_page(), self.map, URL, check=False)
        self.assertEqual(res.page.verdict, "ok", res.lists[0].reasons)

    def test_the_real_page_with_a_broken_unit_is_stale(self) -> None:
        """The page is the page (full size) — only the records' markup changed: a rescan, not a block."""
        res = read(big_page(record_tag="p"), self.map, URL, check=False)
        self.assertEqual(res.page.verdict, "stale")
        self.assertFalse(any(r.startswith("page elements") for r in res.lists[0].reasons))


class SpaMap(unittest.TestCase):
    """A map of a script-drawn list: a small raw shell, a large rendered page."""

    def setUp(self) -> None:
        self.shell, self.size = elements(spa_shell()), elements(big_page(), rendered=True)
        self.map = sized_map(raw=self.shell, rendered=self.size, spa=True)

    def test_the_plain_shell_needs_a_browser(self) -> None:
        res = read(spa_shell(), self.map, URL, check=False)
        self.assertEqual(res.page.verdict, "stale", "compared with the raw shell, it did not shrink")
        self.assertTrue(res.page.needs_browser, "the reader's stale becomes needs_browser on the Page")
        self.assertFalse(any(r.startswith("page elements") for r in res.lists[0].reasons))

    def test_the_rendered_page_is_ok(self) -> None:
        res = read(big_page(), self.map, URL, rendered=True, check=False)
        self.assertEqual(res.page.verdict, "ok", res.lists[0].reasons)

    def test_a_rendered_limit_screen_is_blocked(self) -> None:
        res = read(limit_screen(), self.map, URL, rendered=True, check=False)
        self.assertEqual(res.page.verdict, "blocked")
        self.assertEqual(res.lists[0].reasons[0], f"page elements {self.size} -> {elements(limit_screen())}")

    def test_a_plain_limit_screen_is_not_blocked(self) -> None:
        """Without `rendered=True` the raw shell is the measure — a block screen of a script-drawn page is missed
        (no false `blocked`)."""
        res = read(limit_screen(), self.map, URL, check=False)
        self.assertEqual(res.page.verdict, "stale")


class MapWithoutSizes(unittest.TestCase):
    """A map from before the page sizes: only ② — a rendered page smaller than the scan's record count."""

    def setUp(self) -> None:
        self.map = sized_map(spa=True)

    def test_a_rendered_limit_screen_is_blocked(self) -> None:
        res = read(limit_screen(), self.map, URL, rendered=True, check=False)
        self.assertEqual(res.page.verdict, "blocked")
        self.assertEqual(res.lists[0].reasons[0], f"page elements {elements(limit_screen())} < records {ROWS}")

    def test_a_plain_spa_shell_needs_a_browser(self) -> None:
        """The scan counted the records on a rendered page; the plain shell is smaller and still the page."""
        res = read(spa_shell(), self.map, URL, check=False)
        self.assertEqual(res.page.verdict, "stale", "② rests on a plain read")
        self.assertTrue(res.page.needs_browser)

    def test_a_plain_limit_screen_is_stale(self) -> None:
        res = read(limit_screen(), sized_map(), URL, check=False)
        self.assertEqual(res.page.verdict, "stale", "② does not run on a plain read")


class ThroughTheKit(unittest.TestCase):
    """`Olssigo.read`: the verdict, the exception, the events, no spare tried."""

    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        no_sleep(self)
        self.events: list = []
        size = elements(big_page())
        current = sized_map(raw=size, rendered=size)
        spare = copy.deepcopy(current)
        spare["extract"]["lists"][0]["sets"][0]["record_selector"] = "p"
        self.server.put(URL, body=spare, extracted_at="2026-11-01T00:00:00Z")
        self.server.put(URL, body=current, extracted_at="2026-11-02T00:00:00Z")
        self.kit = gathered(Olssigo(KEY, base_url=self.server.url, cache=__import__("olssigo").MemoryCache()),
                            self.events)
        self.kit.maps(group="default")
        self.server.clear()

    def kinds(self) -> list:
        return [e.kind for e in self.events]

    def test_a_limit_screen_raises_page_blocked(self) -> None:
        with mock.patch.object(self.kit._maps, "spare_map", wraps=self.kit._maps.spare_map) as spares:
            with self.assertRaises(errors.PageBlocked) as caught:
                self.kit.read(limit_screen(), URL, raise_on=(Verdict.BLOCKED,))
        page = caught.exception.result
        self.assertEqual(page.verdict, "blocked")
        self.assertTrue(any(r.startswith("page elements") for r in page.lists[0].reasons))
        self.assertIn("blocked", self.kinds())
        self.assertNotIn("needs_browser", self.kinds(), "no needs_browser event when blocked")
        self.assertNotIn("stale", self.kinds())
        spares.assert_not_called()
        self.assertEqual(self.server.seen(), [])

    def test_a_plain_spa_shell_is_needs_browser_on_the_page(self) -> None:
        shell = sized_map(spa=True)
        page = self.kit.read(spa_shell(), URL, map=shell)
        self.assertEqual(page.verdict, "needs_browser")
        self.assertIn("needs_browser", self.kinds())

    def test_the_real_page_reads_ok(self) -> None:
        res = self.kit.read(big_page(), URL)
        self.assertEqual(res.verdict, "ok")
        self.assertEqual(res.map_role, "current")


if __name__ == "__main__":
    unittest.main()
