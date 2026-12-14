"""What a page tells before a read — `page.hints` (`FetchHints`) and `page.scan` (`ScanFacts`) — with `Thresholds`,
`cache=`, `page.map` and no request.

    SF-01  the same page by line · Page ID · alias · map id · address gives the same map to every call
    SF-03  a page from a map file reads · revert is `RevertRefused(offline)` · rebuild is skipped `offline`
    SF-04  rebuild(browser, map=…) · the old keyword page= is a TypeError
    SF-05  Thresholds: the table's defaults · one value · out of range · not a number · a dict · the order
    SF-06  cache=: none · a folder (text · PathLike) · MemoryCache · a store of yours · anything else · cache_dir=
    SF-07  map() is one dict · spare_maps() a list · no request · copies
    FP-01  browser · FP-02 delay · FP-03 the other fields · FP-04 pages() and pager · FP-05 no request, a map file, None
    SC-01  schema is what mapinfo.info says · SC-02 columns are the keys of a records() row · SC-03 no hints, pickling
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import pickle
import tempfile
import unittest
from typing import Any, List
from unittest import mock

from fake_server import FakeServer, KEY, handle_of, no_sleep
from gathered import gathered
from olssigo import (FetchHints, MemoryCache, Page, RobotsState, ScanFacts, UnitKind, errors, settings)
from legacy import Kit as Olssigo
from olssigo.cache import DiskCache
from olssigo.mapinfo import info
from test_paging import boards_html, boards_map
from world import URL, captured, html_v1, html_v2, map_v1, map_v2

NO_MAP = "https://nowhere.example/"


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        no_sleep(self)
        self.events: List[Any] = []

    def kit(self, **kw: Any) -> Olssigo:
        kw.setdefault("cache", MemoryCache())
        kit = gathered(Olssigo(KEY, base_url=self.server.url, **kw), self.events)
        kit.maps(group="default")
        return kit

    def page_id(self, url: str) -> str:
        return self.server.pages[handle_of(url)]["page_id"]


class SF03NoFileForTheServer(Case):

    def test_SF03_revert_and_rebuild(self) -> None:
        self.server.put(URL, body=map_v1())
        page = Page.from_map(map_v1())
        with self.assertRaises(errors.RevertRefused) as caught:
            page.revert()
        self.assertEqual(caught.exception.reason, "offline")
        stale = page.read(html_v2(), url=URL)
        self.assertEqual((stale.verdict, stale.should_rebuild, stale.rebuild_skip.reason), ("stale", False, "offline"))
        done = stale.rebuild(captured(html_v2()))
        self.assertEqual((done.status, done.reason, done.charged), ("skipped", "offline", False))
        self.assertEqual(page.read(html_v1(), url=URL).verdict, "ok", "a page reads from a map file")


class SF04Rebuild(Case):

    def test_SF04_browser_and_keywords(self) -> None:
        self.server.put(URL, body=map_v1())
        self.server.rescans_on = False
        kit = self.kit()
        self.assertEqual(kit.rebuild(captured(html_v2()), map=URL).reason, "server_off")
        with self.assertRaises(TypeError):
            kit.rebuild(page=captured(html_v2()))                                   # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            kit.rebuild(captured(html_v2()), URL)                                    # type: ignore[misc]


class _Store:
    def __init__(self) -> None:
        self.data: dict = {}

    def get(self, name):
        return self.data.get(name)

    def put(self, name, value):
        self.data[name] = json.loads(json.dumps(value))

    def delete(self, name):
        self.data.pop(name, None)


class SF06Cache(Case):

    def test_SF06_what_cache_takes(self) -> None:
        self.server.put(URL, body=map_v1())
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.object(settings, "CACHE_DIR", os.path.join(home, ".olssigo")):
                default = Olssigo(KEY, base_url=self.server.url)
            self.assertEqual(default.cache.root, os.path.join(home, ".olssigo"))
            for given in (os.path.join(home, "text"), pathlib.Path(home) / "path"):
                with self.subTest(type(given).__name__):
                    kit = Olssigo(KEY, base_url=self.server.url, cache=given)
                    self.assertIsInstance(kit.cache, DiskCache)
                    self.assertEqual(kit.cache.root, os.fspath(given))
                    kit.maps(group="default")
                    self.assertTrue(os.path.isdir(os.path.join(os.fspath(given), "maps")))
        memory, mine = MemoryCache(), _Store()
        self.assertIs(Olssigo(KEY, cache=memory).cache, memory)
        kit = Olssigo(KEY, base_url=self.server.url, cache=mine)
        kit.maps(group="default")
        self.assertTrue(any(n.startswith("maps/") for n in mine.data))
        for wrong in (7, object(), ["folder"]):
            with self.subTest(wrong=wrong), self.assertRaises(TypeError):
                Olssigo(KEY, cache=wrong)
        with self.assertRaises(TypeError):
            Olssigo(KEY, cache_dir="folder")                                          # type: ignore[call-arg]


class SF07Files(Case):

    def test_SF07_one_and_the_spares(self) -> None:
        spare = self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        current = self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        self.server.clear()
        got = kit.map(URL)
        self.assertIsInstance(got, dict)
        self.assertEqual(got["meta"]["id"], current["meta"]["id"])
        self.assertEqual([f["meta"]["id"] for f in kit.spare_maps(URL)], [spare["meta"]["id"]])
        self.assertIsNone(kit.map(NO_MAP))
        self.assertEqual(kit.spare_maps(NO_MAP), [])
        got["extract"]["lists"] = []
        kit.spare_maps(URL)[0]["extract"]["lists"] = []
        self.assertEqual(kit.read(html_v1(), URL).verdict, "ok", "copies — the loaded maps did not change")
        self.assertEqual(kit.read(html_v2(), URL).map_role, "spare")
        self.assertEqual(self.server.seen(), [])


def plan_map(**change: Any):
    """The sample map with its fetch hints changed: `units` (per set access), `fetch`, `robots`, `rate`, `proxy`."""
    m = copy.deepcopy(map_v1())
    page = m["page"]
    if "units" in change:
        page["units"] = change["units"]
    page.setdefault("fetch", {}).update(change.get("fetch") or {})
    if "robots" in change:
        page.setdefault("permission", {})["robots"] = change["robots"]
    if "rate" in change:
        page.setdefault("network", {})["rate"] = change["rate"]
    if "proxy" in change:
        page.setdefault("network", {})["proxy"] = change["proxy"]
    return m


class FP01Mode(Case):

    def test_FP01_the_rule(self) -> None:
        kit = self.kit()
        for units, fetch, want in (
                ({"set_0": {"in_raw_html": True, "raw_missing_fields": []}}, {}, False),
                ({"set_0": {"in_raw_html": False, "raw_missing_fields": []}}, {}, True),
                ({"set_0": {"in_raw_html": True, "raw_missing_fields": ["text"]}}, {}, True),
                ({"set_0": {}}, {"js_rendered": True}, True),
                ({"set_0": {}}, {"js_rendered": False}, None),
                ({"set_0": {}}, {}, None),
                # MF-01 — every unit in the plain HTML and the fields not measured: no field known missing
                ({"set_0": {"in_raw_html": True}}, {"js_rendered": False}, False),
                ({"set_0": {"in_raw_html": True}}, {"js_rendered": True}, False),
                ({"set_0": {"in_raw_html": False}}, {"js_rendered": False}, True)):
            with self.subTest(units=units, fetch=fetch):
                self.assertEqual(kit.fetch_plan(plan_map(units=units, fetch=fetch)).browser, want)


class FP02Delay(Case):

    def test_FP02_the_larger_in_seconds(self) -> None:
        kit = self.kit()
        robots = {"state": "allowed", "crawl_delay": 3}
        for change, want in (({"robots": robots}, 3.0), ({"rate": {"delay_ms": 2000, "source": "user"}}, 2.0),
                             ({"robots": robots, "rate": {"delay_ms": 5000, "source": "user"}}, 5.0),
                             ({"robots": {"state": "allowed", "crawl_delay": None},
                               "rate": {"delay_ms": None, "source": "none"}}, None)):
            with self.subTest(change):
                self.assertEqual(kit.fetch_plan(plan_map(**change)).delay, want)


class FP03Fields(Case):

    def test_FP03_the_maps_values(self) -> None:
        m = plan_map(robots={"state": "disallowed"}, proxy={"required": True, "country": "KR", "source": "user"},
                     fetch={"charset": "euc-kr"})
        m["page"].setdefault("identity", {})["session"] = {"required": True}
        m["page"].setdefault("network", {})["antibot"] = {"vendors": ["cloudflare"]}
        m["page"]["checked_at"] = "2026-10-12T09:00:00.000Z"
        plan = self.kit().fetch_plan(m)
        self.assertEqual((plan.robots, plan.sign_in, plan.proxy, plan.antibot, plan.charset, plan.measured_at),
                         (RobotsState.DISALLOWED, True, {"required": True, "country": "KR"}, ("cloudflare",), "euc-kr",
                          "2026-10-12T09:00:00.000Z"))
        self.assertEqual(plan.viewport, {"width": 1440, "height": 900})
        self.assertEqual(plan.locale, ["ko-KR", "ko", "en-US"])
        self.assertEqual(plan.wait_for, plan.evidence["ready"][0]["filled_selector"])
        self.assertIsNotNone(plan.wait_for)
        self.assertNotIn("pagination", plan.evidence)
        guessed = plan_map(proxy={"required": True, "country": "KR", "source": "guess"})
        self.assertIsNone(self.kit().fetch_plan(guessed).proxy, "only a proxy you set")
        self.assertEqual(self.kit().fetch_plan(plan_map(robots={})).robots, RobotsState.UNKNOWN)


class FP05NoServer(Case):

    def test_FP05_no_request_a_file_none(self) -> None:
        self.server.put(URL, body=map_v1())
        kit = self.kit()
        self.server.clear()
        self.assertIsInstance(kit.fetch_plan(URL), FetchHints)
        self.assertIsInstance(kit.schema(URL), ScanFacts)
        self.assertIsInstance(kit.fetch_plan(map_v1()), FetchHints)
        self.assertIsInstance(kit.schema(map_v1()), ScanFacts)
        self.assertIsNone(kit.fetch_plan(NO_MAP))
        self.assertIsNone(kit.schema(NO_MAP))
        self.assertEqual(self.server.seen(), [])


class SC01Schema(unittest.TestCase):

    def test_SC01_what_info_says(self) -> None:
        from olssigo.plan import scan_of as schema_of
        from support import sample_map
        for name, raw in (("board", sample_map("board")), ("detail", sample_map("detail")), ("v2", map_v2())):
            with self.subTest(name):
                described = info(raw).to_dict()["units"]
                got = schema_of(raw)
                self.assertEqual([u.key for u in got.units], [u["key"] for u in described])
                for unit, d in zip(got.units, described, strict=True):
                    self.assertEqual(unit.kind, UnitKind(d["kind"]))
                    self.assertEqual([f["key"] for f in unit.fields], [f["key"] for f in d["fields"]])
                    self.assertEqual((unit.expected_records, unit.expected_boxes),
                                     (d.get("expected_records"), d.get("expected_boxes")))
                    self.assertEqual(unit.name, d["name"])


class SC02Columns(Case):

    def columns_match(self, the_map: Any, html: str, **kw: Any) -> None:
        self.server.put(URL, body=the_map)
        kit = self.kit(**kw)
        rows = kit.read(html, URL).rows(include_broken=True)
        self.assertTrue(rows)
        by_unit = {u.key: list(u.columns) for u in kit.schema(URL).units}
        for row in rows:
            self.assertEqual(list(row), by_unit[row["list_key"]])

    def test_SC02_a_board(self) -> None:
        self.columns_match(map_v1(), html_v1())

    def test_SC02_without_headers(self) -> None:
        self.columns_match(map_v1(), html_v1(), list_headers=False)

    def test_SC02_boxes_told_apart_by_a_header(self) -> None:
        self.columns_match(boards_map(), boards_html())

    def test_SC02_actions_are_not_columns(self) -> None:
        m = copy.deepcopy(map_v1())
        m["extract"]["lists"][0]["sets"][0]["actions"] = [{"key": "open", "selector": "span"}]
        self.columns_match(m, html_v1())

    def test_SC02_a_list_and_a_single_record(self) -> None:
        from support import sample_map
        raw = sample_map("detail")
        url = raw["page"]["url"]
        self.server.put(url, body=raw)
        kit = self.kit()
        html = ('<!doctype html><html><body><section><h2>Spec</h2><ul><li>A <span>1</span></li><li>B <span>2</span>'
                '</li></ul></section><aside class="seller"><b class="nm">Shop</b></aside></body></html>')
        rows = kit.read(html, url).rows(include_broken=True)
        self.assertEqual({r["list_key"] for r in rows}, {"job_9c21.list_0", "job_9c21.rec_0"})
        by_unit = {u.key: list(u.columns) for u in kit.schema(url).units}
        for row in rows:
            self.assertEqual(list(row), by_unit[row["list_key"]])


class SC03Shape(Case):

    def test_SC03_no_hints_and_pickling(self) -> None:
        self.server.put(URL, body=map_v1())
        kit = self.kit()
        self.assertFalse(hasattr(kit, "hints"))
        with self.assertRaises(AttributeError):
            kit.hints(URL)                                                            # type: ignore[attr-defined]
        plan, schema = kit.fetch_plan(URL), kit.schema(URL)
        for value in (plan, schema):
            with self.subTest(type(value).__name__):
                back = pickle.loads(pickle.dumps(value))
                self.assertEqual(back.to_dict(), value.to_dict())
                self.assertEqual(json.loads(json.dumps(value.to_dict())), value.to_dict())
        self.assertEqual(pickle.loads(pickle.dumps(plan)).pages(), plan.pages())


if __name__ == "__main__":
    unittest.main()
