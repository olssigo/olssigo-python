"""Pagers and list headers, per page: `pagination=False` reads without the map's pagers, `list_headers=False` leaves the
headers out of the result; a page the script pages itself (`page_no` ≥ 2) on the map page's path is not another page.

    PG-01  pagination=False (constructor · PageOptions · read): no next_page, no pagination, `read_without`, same rows
    PG-02  a pager gone since the scan: `degraded` with it, `ok` without
    PG-03  the order (read > PageOptions > constructor, None defers) · True or False only
    PG-04  hints(url).pagination is empty for that page only
    PG-05  a spare map is read without its pager too
    PG-06  the pager-free copy is made once per map in a snapshot, again after maps() swaps it
    PG-07  list_headers=False: no header columns · `_list_key` stays · boxes[].headers {} · no name from a header
    PG-08  list_headers=False changes no verdict, event, row count or box — also when a header is the box identity
    PG-09  a page the script pages itself: no `other_page` on the map page's path from page 2 on
"""

from __future__ import annotations

import copy
import unittest
from typing import Any, List
from unittest import mock

from fake_server import FakeServer, KEY, handle_of, later, no_sleep
from gathered import gathered
from olssigo import MemoryCache, Olssigo, PageOptions, PagerKind, settings
from olssigo.engine import box_hash
from olssigo.measure import text_hash
from world import URL, html_v1, html_v2, map_v1, map_v2

URL2 = "https://board.example/notice"
HEADER_COLUMNS = ("_list_title", "_list_href", "_list_name")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        no_sleep(self)
        self.events: List[Any] = []

    def kit(self, **kw: Any) -> Olssigo:
        kit = gathered(Olssigo(KEY, base_url=self.server.url, cache=MemoryCache(), **kw), self.events)
        kit.maps(group="default")
        return kit

    def page_id(self, url: str) -> str:
        return self.server.pages[handle_of(url)]["page_id"]


class PG01NoPagination(Case):

    def test_PG01_three_ways(self) -> None:
        self.server.put(URL, body=map_v1(), alias="Notices")
        on = self.kit().read(html_v1(), URL)
        self.assertEqual(on.next_page, "https://board.example/list?p=2")
        self.assertIsNotNone(on.lists[0].pagination)
        for name, kit, kw in (("constructor", self.kit(pagination=False), {}),
                              ("PageOptions", self.kit(pages=[PageOptions("Notices", pagination=False)]), {}),
                              ("read", self.kit(), {"pagination": False})):
            with self.subTest(name):
                off = kit.read(html_v1(), URL, **kw)
                self.assertIsNone(off.next_page)
                self.assertIsNone(off.lists[0].pagination)
                self.assertIn("pagination", off.read_without)
                self.assertIn("read_without", [e.kind for e in off.events])
                self.assertEqual((off.verdict, off.records()), (on.verdict, on.records()))


class PG02PagerGone(Case):

    def test_PG02_degraded_with_it_ok_without(self) -> None:
        self.server.put(URL, body=map_v1())
        kit = self.kit()
        page = html_v1(pager=False)                       # the scan saw pages up to 3; the pager is gone now
        on = kit.read(page, URL)
        self.assertEqual(on.verdict, "degraded")
        self.assertIn("pager gone", on.reasons)
        off = kit.read(page, URL, pagination=False)
        self.assertEqual((off.verdict, off.reasons), ("ok", []))


class PG03Order(Case):

    def test_PG03_read_then_page_then_constructor(self) -> None:
        self.server.put(URL, body=map_v1(), alias="Notices")
        off_page = self.kit(pages=[PageOptions("Notices", pagination=False)])
        self.assertIsNone(off_page.read(html_v1(), URL).next_page, "PageOptions over the constructor")
        self.assertIsNotNone(off_page.read(html_v1(), URL, pagination=True).next_page, "the read over PageOptions")
        self.assertIsNone(off_page.read(html_v1(), URL, pagination=None).next_page, "None defers")
        on_page = self.kit(pagination=False, pages=[PageOptions("Notices", pagination=True)])
        self.assertIsNotNone(on_page.read(html_v1(), URL).next_page)
        self.assertIsNone(self.kit(pagination=False).read(html_v1(), URL).next_page)

    def test_PG03_true_or_false_only(self) -> None:
        for make in (lambda: Olssigo(KEY, pagination="no"), lambda: Olssigo(KEY, list_headers=1),
                     lambda: PageOptions("Notices", pagination=0), lambda: PageOptions("Notices", list_headers="x")):
            with self.assertRaises(TypeError):
                make()
        self.server.put(URL, body=map_v1())
        kit = self.kit()
        for kw in ({"pagination": 0}, {"list_headers": "off"}):
            with self.subTest(kw), self.assertRaises(TypeError):
                kit.read(html_v1(), URL, **kw)


class PG04FetchPlan(Case):

    def test_PG04_that_page_only(self) -> None:
        self.server.put(URL, body=map_v1(), alias="Notices")
        self.server.put(URL2, body=map_v1(), alias="Events")
        kit = self.kit(pages=[PageOptions("Notices", pagination=False)])
        off = kit.fetch_plan(URL)
        self.assertEqual((off.pager, off.pages()), (None, []))
        self.assertEqual(kit.schema(URL).units[0].pager, None)
        self.assertEqual(kit.fetch_plan(URL2).pager, PagerKind.NUMBERED)
        self.assertTrue(kit.fetch_plan(URL2).pages())


class PG05Spares(Case):

    def test_PG05_a_spare_too(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        on = kit.read(html_v2(), URL)
        self.assertEqual(on.map_role, "spare")
        self.assertIsNotNone(on.lists[0].pagination)
        off = kit.read(html_v2(), URL, pagination=False)
        self.assertEqual((off.map_role, off.lists[0].pagination, off.next_page), ("spare", None, None))
        self.assertIn("pagination", off.read_without)


class PG06OneCopy(Case):

    def test_PG06_once_per_map_and_snapshot(self) -> None:
        self.server.put(URL, body=map_v1())
        kit = self.kit(pagination=False)
        import olssigo.client
        with mock.patch("olssigo.client.without_pagination", wraps=olssigo.client.without_pagination) as made:
            for _ in range(100):
                kit.read(html_v1(), URL)
            self.assertEqual(made.call_count, 1)
            later(self, settings.SYNC_INTERVAL_SECONDS + 1)
            kit.maps(group="default")                                    # a new snapshot
            kit.read(html_v1(), URL)
            self.assertEqual(made.call_count, 2)


def boards_map():
    """Two boards in one list (`section`), told apart by their heading — the box identity — and the second turned
    off (`off_instances`)."""
    m = copy.deepcopy(map_v1())
    lst = m["extract"]["lists"][0]
    lst["instance_key"] = {"slot": 0, "attr": "text"}
    lst["sets"][0]["off_instances"] = [box_hash("Free")]
    m["meta"]["baseline"]["units"]["set_0"]["headers"]["0"]["text_hash"] = text_hash("Notice")
    return m


def boards_html(free_rows: int = 2) -> str:
    def section(title: str, rows: int, start: int) -> str:
        items = "".join(f"<li>{start + i} <span>2026.11.{i + 1:02d}</span></li>" for i in range(rows))
        return f'<section><h2>{title}<span class="blind"> board</span></h2><ul>{items}</ul></section>'
    return f"<!doctype html><html><body>{section('Notice', 3, 100)}{section('Free', free_rows, 200)}</body></html>"


class PG07Headers(Case):

    def test_PG07_out_of_the_result(self) -> None:
        self.server.put(URL, body=map_v1())
        kit = self.kit()
        on = kit.read(html_v1(), URL)
        self.assertEqual(on.lists[0].name, "Notice")
        self.assertTrue(any(k.startswith(HEADER_COLUMNS) for k in on.records()[0]))
        off = kit.read(html_v1(), URL, list_headers=False)
        for row in off.records():
            self.assertFalse([k for k in row if k.startswith(HEADER_COLUMNS)], row)
        self.assertEqual([b.headers for b in off.lists[0].boxes], [{}])
        self.assertIsNone(off.lists[0].name)
        self.assertIn("list_headers", off.read_without)

    def test_PG07_the_box_key_stays(self) -> None:
        self.server.put(URL, body=boards_map())
        rows = self.kit(list_headers=False).read(boards_html(), URL).records()
        self.assertEqual({r["_list_key"] for r in rows}, {"Notice"})
        self.assertFalse([k for r in rows for k in r if k.startswith(HEADER_COLUMNS)])


class PG08SameVerdict(Case):

    def same(self, html: str, the_map: Any) -> None:
        self.server.put(URL, body=the_map)
        kit = self.kit()
        on, off = kit.read(html, URL), kit.read(html, URL, list_headers=False)
        self.assertEqual((off.verdict, off.reasons, off.signals), (on.verdict, on.reasons, on.signals))
        kinds = lambda p: [(e.kind, e.unit) for e in p.events if e.kind != "read_without"]  # noqa: E731
        self.assertEqual(kinds(off), kinds(on))
        self.assertEqual(len(off.records(all_units=True)), len(on.records(all_units=True)))
        self.assertEqual([b.id for b in off.lists[0].boxes], [b.id for b in on.lists[0].boxes])
        strip = lambda rows: [{k: v for k, v in r.items() if not k.startswith(HEADER_COLUMNS)} for r in rows]  # noqa: E731
        self.assertEqual(off.records(), strip(on.records()))

    def test_PG08_a_board(self) -> None:
        self.same(html_v1(), map_v1())

    def test_PG08_a_changed_header_still_degrades(self) -> None:
        self.same(html_v1(header="Events"), map_v1())

    def test_PG08_headers_as_box_identity(self) -> None:
        self.same(boards_html(), boards_map())


class PG09PagedByTheScript(Case):

    def test_PG09_same_path_from_page_two(self) -> None:
        saved = "https://board.example/list?page=1"
        self.server.put(saved, body=map_v1())
        kit = self.kit()
        (line,) = kit.maps(group="default")
        kinds = lambda p: [e.kind for e in p.events]  # noqa: E731
        two = kit.read(html_v1(), "https://board.example/list?page=2", map=line, page_no=2)
        self.assertNotIn("other_page", kinds(two))
        self.assertIs(two.same_page, True)
        first = kit.read(html_v1(), "https://board.example/list?page=2", map=line)
        self.assertIn("other_page", kinds(first), "page 1 — as before")
        elsewhere = kit.read(html_v1(), "https://board.example/other?page=2", map=line, page_no=2)
        self.assertIn("other_page", kinds(elsewhere), "another path is another page")

    def test_PG09_found_by_its_address_when_alone_on_the_path(self) -> None:
        """Without `map=`, an address the script made finds the page while it is the only one on the path; with two
        pages on the path (boards told apart by a query) it may not — pass `map=`."""
        self.server.put("https://board.example/list?page=1", body=map_v1())
        kit = self.kit()
        self.assertNotEqual(kit.read(html_v1(), "https://board.example/list?page=2", page_no=2).verdict, "no_map")
        self.server.put("https://board.example/list?bbs=free&page=1", body=map_v1())
        later(self, settings.SYNC_INTERVAL_SECONDS + 1)
        kit.maps(group="default")
        self.assertEqual(kit.read(html_v1(), "https://board.example/list?page=2", page_no=2).verdict, "no_map")


if __name__ == "__main__":
    unittest.main()
