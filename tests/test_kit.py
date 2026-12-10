"""The SDK as a kit: one or two lines inside a script the user already has — the script fetches, the SDK reads
with the map found by the address and says whether the data can be used.
"""

from __future__ import annotations

import importlib.util
import dataclasses
import json
import logging
import os
import re
import tempfile
import threading
import unittest
from typing import Any, Dict, List
from unittest import mock

import olssigo
from fake_server import DEFAULT_GROUP, FakeServer, KEY, handle_of, later, no_sleep
from support import PROJECT
from gathered import gathered
from olssigo import FetchMode, Olssigo, Thresholds, errors, settings
from world import URL, captured, html_challenge, html_error, html_v1, html_v2, map_v1, map_v2, map_v3

#: A second page of the same site — its own map.
URL2 = "https://board.example/notice"
NO_MAP = "https://elsewhere.example/news"
log = logging.getLogger("olssigo")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.sleep = no_sleep(self)
        self.events: list = []
        self.human = self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")

    def kit(self, *, loaded: bool = True, **kw: Any) -> Olssigo:
        """One Olssigo with the maps loaded (`maps()` — what a script does first); `loaded=False` leaves it empty."""
        kit = gathered(Olssigo(kw.pop("api_key", KEY), base_url=self.server.url, **kw), self.events)
        if loaded:
            kit.maps(group="default")
        return kit

    def kinds(self) -> List[str]:
        return [e.kind for e in self.events]

    def builds(self, candidate: Dict[str, Any]) -> None:
        self.server.rescan_builder = lambda body, current: candidate


def fetch_with_requests(html: str):
    """What `requests.get(url).text` gives the user's script — the SDK never fetches."""
    return lambda url: html


# ── reading ───────────────────────────────────────────────────────────────────────────────────────────────────────
class T01Read(Case):

    def test_T01_html_from_requests_reads_without_passing_a_map(self) -> None:
        get = fetch_with_requests(html_v1())
        kit = self.kit()

        html = get(URL)                                   # the user's own code
        page = kit.read(html, url=URL)                    # the SDK: one line

        self.assertTrue(page.ok)
        self.assertEqual(page.verdict, "ok")
        self.assertEqual(page.reasons, [])
        self.assertEqual(len(page.records()), 3)
        self.assertEqual(page.records()[0]["list_key"], "job_7f3a.list_0")
        self.assertEqual(page.records()[0]["text_2"], "2026.11.01")
        self.assertEqual(page.map_id, self.human["meta"]["id"])
        self.assertEqual(page.map_role, "current")
        self.assertEqual(page.url, URL)
        self.assertEqual([ln["key"] for ln in page.lists], ["job_7f3a.list_0"])
        self.assertIn("job_7f3a.list_0", page.signals)
        self.assertEqual(page.next_page, "https://board.example/list?p=2")

    def test_T01_an_address_that_lands_on_a_maps_page(self) -> None:
        """The script asked for a short address; the site sent it to the map's page — read with that page's map."""
        page = self.kit().read(html_v1(), "https://board.example/go/notice", final_url=URL)
        self.assertEqual((page.verdict, page.map_id), ("ok", self.human["meta"]["id"]))

    def test_T01_the_page_is_json(self) -> None:
        page = self.kit().read(html_v1(), URL)
        again = json.loads(page.to_json())
        self.assertEqual(again, page.to_dict())
        self.assertEqual(again["verdict"], "ok")
        self.assertIs(again["ok"], True)
        self.assertEqual(len(again["records"]), 3)


class T02NoMap(Case):

    def test_T02_an_address_without_a_map_is_a_verdict(self) -> None:
        page = self.kit().read("<html><body><p>news</p></body></html>", NO_MAP)
        self.assertEqual(page.verdict, "no_map")
        self.assertFalse(page.ok)
        self.assertEqual(page.records(), [])
        self.assertIsNone(page.map_id)
        self.assertIsNone(page.map_role)
        self.assertTrue(page.reasons)


class T03Broken(Case):

    def test_T03_a_broken_page_is_stale_without_an_exception(self) -> None:
        page = self.kit().read(html_v2(), URL)            # the site changed its layout; no spare, no newer map
        self.assertEqual(page.verdict, "stale")
        self.assertFalse(page.ok)
        self.assertTrue(page.reasons)

    def test_T03_404_is_gone(self) -> None:
        page = self.kit().read(html_error(404), URL, status=404)
        self.assertEqual(page.verdict, "gone")
        self.assertFalse(page.ok)
        self.assertIn("http 404", page.reasons)

    def test_T03_a_challenge_is_blocked(self) -> None:
        page = self.kit().read(html_challenge(), URL, status=403)
        self.assertEqual(page.verdict, "blocked")
        self.assertFalse(page.ok)

    def test_T03_429_says_when_to_come_back(self) -> None:
        page = self.kit().read(html_challenge(), URL, status=429, headers={"Retry-After": "120"})
        self.assertEqual(page.verdict, "blocked")
        self.assertEqual(page.retry_after, 120.0)

    def test_T03_a_script_page_needs_a_browser(self) -> None:
        self.server.put(URL, body=dict(map_v1(), page=dict(map_v1()["page"], units={"set_0": {"in_raw_html": False}})),
                        extracted_at="2026-11-03T00:00:00Z")
        page = self.kit().read("<!doctype html><html><body><div id=app></div><script src=/app.js></script>"
                               "</body></html>", URL)
        self.assertEqual(page.verdict, "needs_browser")
        self.assertFalse(page.ok)

    def test_T03_raise_on_gives_the_exception(self) -> None:
        with self.assertRaises(errors.MapStale) as caught:
            self.kit(raise_on=("stale",)).read(html_v2(), URL)
        self.assertEqual(caught.exception.result.verdict, "stale")
        with self.assertRaises(errors.PageGone):
            self.kit().read(html_error(404), URL, status=404, raise_on=("gone",))
        with self.assertRaises(errors.NoMap):
            self.kit(raise_on=("no_map",)).read("<html></html>", NO_MAP)
        # a word that is not asked for stays a result
        self.assertEqual(self.kit(raise_on=("gone",)).read(html_v2(), URL).verdict, "stale")

    def test_T03_raise_on_takes_only_broken_words(self) -> None:
        with self.assertRaises(ValueError):
            self.kit(raise_on=("ok",))
        with self.assertRaises(ValueError):
            self.kit().read(html_v1(), URL, raise_on=("staale",))


class T04Threads(Case):

    def test_T04_scrapy_callbacks_share_one_olssigo(self) -> None:
        self.server.put(URL2, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        got: list = []
        errors_seen: list = []

        def parse(url: str) -> None:                      # a Scrapy callback — many at once
            try:
                page = kit.read(html_v1(), url)
                got.append((url, page.verdict, len(page.records()), page.map_id))
            except Exception as err:  # noqa: BLE001 — collected and asserted below
                errors_seen.append(err)
        threads = [threading.Thread(target=parse, args=(URL if i % 2 else URL2,)) for i in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors_seen, [])
        self.assertEqual(len(got), 16)
        self.assertEqual({v for _, v, _, _ in got}, {"ok"})
        self.assertEqual({n for _, _, n, _ in got}, {3})
        self.assertEqual(len({m for u, _, _, m in got if u == URL}), 1)
        self.assertNotEqual({m for u, _, _, m in got if u == URL}, {m for u, _, _, m in got if u == URL2})
        lists = [r for r in self.server.seen() if r.path == "/v1/sdk/sync"]
        self.assertEqual(len(lists), 1, "the map list is read once")
        self.assertEqual(len(self.server.batched), 2, "each map file once — in one batch")
        self.assertEqual(len(self.server.batches()), 1)


class T05Quiet(unittest.TestCase):

    def test_T05_making_one_uses_no_network_and_no_folder(self) -> None:
        server = FakeServer().start()
        self.addCleanup(server.stop)
        here = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            os.chdir(folder)
            try:
                Olssigo(KEY, base_url=server.url)
                self.assertEqual(os.listdir(folder), [])
            finally:
                os.chdir(here)
        self.assertEqual(server.seen(""), [])

    def test_T05_the_default_cache_is_the_settings_folder(self) -> None:
        kit = Olssigo(KEY)
        self.assertIsInstance(kit.cache, olssigo.DiskCache)
        self.assertEqual(kit.cache.root, os.path.abspath(os.path.expanduser(settings.CACHE_DIR)))


class T06Key(Case):

    def test_T06_no_key_fails_at_once(self) -> None:
        with self.assertRaises(TypeError):
            Olssigo()                                     # noqa — the key is required
        for empty in (None, ""):
            with self.assertRaises(ValueError):
                Olssigo(empty)

    def test_T06_a_wrong_key_fails_on_the_first_call(self) -> None:
        """`maps()` is the first call that asks the server; a read before it asks nothing."""
        kit = self.kit(api_key="olg_wrong", loaded=False)
        self.assertEqual(self.server.seen(""), [])
        self.assertEqual(kit.read(html_v1(), URL).verdict, "no_map")
        self.assertEqual(self.server.seen(""), [])
        with self.assertRaises(errors.KeyRejected):
            kit.maps(group="default")


class T07NoEnvironment(unittest.TestCase):

    def test_T07_the_environment_is_not_read(self) -> None:
        with mock.patch.dict(os.environ, {"OLSSIGO_API_KEY": KEY, "OLSSIGO_API_URL": "http://127.0.0.1:9"}):
            with self.assertRaises(TypeError):
                Olssigo()                                 # noqa
            self.assertEqual(Olssigo(KEY).base_url, settings.API_URL)
        self.assertFalse(hasattr(settings, "API_KEY_ENV"))
        self.assertFalse(hasattr(settings, "API_URL_ENV"))


# ── defaults and per-call overrides ───────────────────────────────────────────────────────────────────────────────
class T08PerPage(Case):

    def test_T08_one_page_replaces_the_next_call_is_the_default_again(self) -> None:
        self.server.put(URL2, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        self.builds(map_v2())
        kit = self.kit(auto_replace=False)
        first = kit.rebuild(captured(html_v2(), url=URL), auto_replace=True)
        self.assertEqual(first.status, "replaced")
        second = kit.rebuild(captured(html_v2(), url=URL2))
        self.assertEqual(second.status, "ready", "the default again")
        self.assertEqual(len(self.server.adopted()), 1)


class T09Defaults(Case):

    def test_T09_none_or_nothing_means_the_constructors_value(self) -> None:
        mine: list = []
        kit = gathered(Olssigo(KEY, base_url=self.server.url, raise_on=("stale",), spares=False,
                               thresholds=Thresholds(record_ratio_low=0.9)), mine)
        self.server.put(URL, body=map_v2(), extracted_at="2026-10-01T00:00:00Z")     # an older spare that fits v2
        kit.maps(group="default")
        # thresholds — 2 of 3 rows is below 0.9
        self.assertEqual(kit.read(html_v1(rows=2), URL).verdict, "degraded")
        self.assertEqual(kit.read(html_v1(rows=2), URL, thresholds=None).verdict, "degraded")
        self.assertEqual(kit.read(html_v1(rows=2), URL, thresholds=Thresholds(record_ratio_low=0.5)).verdict, "ok")
        self.assertEqual(kit.read(html_v1(rows=2), URL).verdict, "degraded", "the override was for one call")
        # the events of the reads
        self.assertIn("degraded", [e.kind for e in mine])
        # raise_on and spares — stale raises, no spare is tried
        with self.assertRaises(errors.MapStale):
            kit.read(html_v2(), URL, raise_on=None, spares=None)
        self.assertNotIn("spare_used", [e.kind for e in mine])
        # an override for one call
        page = kit._kit.read(html_v2(), URL, raise_on=(), spares=True)
        self.assertEqual(page.verdict, "ok")
        self.assertEqual(page.map_role, "spare")
        self.assertIn("spare_used", [e.kind for e in page.events], "a read's events are its own")
        self.assertNotIn("spare_used", [e.kind for e in mine])


class T10NoSpares(Case):

    def test_T10_spares_false_does_not_download_spares(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-10-01T00:00:00Z")
        kit = self.kit()
        kit.read(html_v1(), URL)                          # the current map is cached
        fetched = len(self.server.bodies_fetched())
        page = kit.read(html_v2(), URL, spares=False)
        self.assertEqual(page.verdict, "stale")
        self.assertEqual(len(self.server.bodies_fetched()), fetched)
        self.assertNotIn("spare_used", self.kinds())
        self.assertEqual(kit.read(html_v2(), URL).map_role, "spare")


class T11GivenMap(Case):

    def test_T11_a_map_id(self) -> None:
        other = self.server.put(URL2, body=map_v2(), extracted_at="2026-11-02T00:00:00Z")
        page = self.kit().read(html_v1(), URL, map=self.human["meta"]["id"])
        self.assertEqual(page.map_id, self.human["meta"]["id"])
        page = self.kit().read(html_v2(), URL2, map=other["meta"]["id"])
        self.assertEqual((page.verdict, page.map_id), ("ok", other["meta"]["id"]))

    def test_T11_a_map_file_needs_no_server(self) -> None:
        the_file = map_v1()
        self.server.clear()
        page = self.kit(api_key="olg_wrong", loaded=False).read(html_v1(), URL, map=the_file)
        self.assertEqual(page.verdict, "ok")
        self.assertEqual(page.map_id, the_file["meta"]["id"])
        self.assertEqual(self.server.seen(""), [])

    def test_T11_an_unknown_map_id_is_no_map(self) -> None:
        page = self.kit().read(html_v1(), URL, map="no-such-map")
        self.assertEqual(page.verdict, "no_map")


# ── rebuilding ────────────────────────────────────────────────────────────────────────────────────────────────────
class FakePlaywrightPage:
    """A Playwright sync `Page` as far as `rebuild` uses it."""

    def __init__(self, capture: Dict[str, Any], viewport: Dict[str, int]) -> None:
        self.url = capture["url"]
        self.viewport_size = dict(viewport)
        self._capture = capture
        self.scripts: list = []

    def set_viewport_size(self, size: Dict[str, int]) -> None:
        self.viewport_size = dict(size)

    def evaluate(self, script: str) -> Dict[str, Any]:
        self.scripts.append(script)
        return dict(self._capture, viewport=dict(self.viewport_size))


class FakeSeleniumDriver:
    """A Selenium `WebDriver` as far as `rebuild` uses it."""

    def __init__(self, capture: Dict[str, Any]) -> None:
        self.current_url = capture["url"]
        self._capture = capture
        self.scripts: list = []

    def execute_script(self, script: str) -> Dict[str, Any]:
        self.scripts.append(script)
        return dict(self._capture)


class T12Rebuild(Case):

    def test_T12_one_call_with_a_playwright_page(self) -> None:
        self.builds(map_v2())
        browser_page = FakePlaywrightPage(captured(html_v2()), {"width": 390, "height": 844})
        kit = self.kit()
        result = kit.rebuild(browser_page)
        self.assertEqual(result.status, "ready")
        self.assertIsNone(result.reason)
        self.assertEqual(browser_page.viewport_size, {"width": 1440, "height": 900}, "the map's viewport")
        (script,) = browser_page.scripts
        self.assertIn("__OLSSIGO_MAX_NODES__", script)
        self.assertEqual(result.key_changes["lists"]["kept"], ["job_7f3a.list_0"])
        self.assertIsNotNone(result.map_id)
        self.assertEqual(json.loads(json.dumps(result.ticket))["map_id"], self.human["meta"]["id"])
        self.assertEqual(json.loads(json.dumps(result.to_dict()))["status"], "ready")
        self.assertEqual(self.server.adopted(), [])
        done = kit.adopt(result)
        self.assertEqual(done.status, "replaced")
        self.assertEqual(done.map_id, result.map_id)
        self.assertEqual(kit.read(html_v2(), URL).map_id, result.map_id, "the page reads with the new map")

    def test_T12_auto_replace_true_replaces(self) -> None:
        self.builds(map_v2())
        result = self.kit(auto_replace=True).rebuild(FakePlaywrightPage(captured(html_v2()), {"width": 1440,
                                                                                             "height": 900}))
        self.assertEqual(result.status, "replaced")
        self.assertIn("map_replaced", self.kinds())

    def test_T12_a_refusal_is_a_result(self) -> None:
        self.server.rescans_on = False
        result = self.kit().rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", "rescans_off"))
        result = self.kit().rebuild(captured(html_v2(), url=NO_MAP))
        self.assertEqual((result.status, result.reason), ("skipped", "no_map"))

    def test_T12_a_candidate_that_does_not_read_is_rejected(self) -> None:
        self.builds(map_v1())
        result = self.kit(auto_replace=True).rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("rejected", "check"))

    def test_T12_an_async_page_is_pointed_at_capture_script(self) -> None:
        class AsyncPage:
            url = URL

            async def evaluate(self, script):
                return {}
        with self.assertRaises(TypeError) as caught:
            self.kit().rebuild(AsyncPage())
        self.assertIn("capture_script", str(caught.exception))


class T13ThreeWays(Case):

    def outcome(self, how: str) -> Dict[str, Any]:
        self.builds(map_v2())
        kit = self.kit()
        if how == "selenium":
            driver = FakeSeleniumDriver(captured(html_v2()))
            result = kit.rebuild(driver)
            (script,) = driver.scripts
            self.assertTrue(script.startswith("return "))
        elif how == "dict":
            result = kit.rebuild(captured(html_v2()))
        else:
            script = kit.capture_script(URL)
            self.assertIn("__OLSSIGO_MAX_NODES__", script)
            the_capture = captured(html_v2())             # the user ran `script` in their own browser
            result = kit.rebuild(the_capture)
        return {"status": result.status, "reason": result.reason, "key_changes": result.key_changes}

    def test_T13_selenium_a_capture_and_capture_script_agree(self) -> None:
        got = []
        for how in ("selenium", "dict", "script"):
            self.server.stop()
            self.server = FakeServer().start()
            self.addCleanup(self.server.stop)
            self.human = self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
            got.append(self.outcome(how))
        self.assertEqual(got[0]["status"], "ready")
        self.assertEqual(got[0], got[1])
        self.assertEqual(got[1], got[2])

    def test_T13_capture_script_without_a_map_is_none(self) -> None:
        self.assertIsNone(self.kit().capture_script(NO_MAP))


class T14Later(Case):

    def test_T14_pending_then_a_new_olssigo_asks(self) -> None:
        result = self.kit(wait=0).rebuild(captured(html_v2()))
        self.assertEqual(result.status, "pending")
        saved = json.dumps(result.ticket)
        self.server.finish_rescan(result.ticket["id"], map_v2())

        later = gathered(Olssigo(KEY, base_url=self.server.url, auto_replace=True), self.events)
        unchecked = later.rebuild_result(json.loads(saved))
        self.assertEqual(unchecked.status, "ready", "no captured page here — not checked, never adopted by itself")
        self.assertEqual(self.server.adopted(), [])
        checked = later.rebuild_result(json.loads(saved), captured=captured(html_v2()))
        self.assertEqual(checked.status, "replaced")

    def test_T14_waiting_in_rebuild(self) -> None:
        calls = {"n": 0}

        def later(seconds):
            calls["n"] += 1
            if calls["n"] == 2:
                (rid,) = list(self.server.rescans)
                self.server.finish_rescan(rid, map_v2())
        self.sleep.side_effect = later
        result = self.kit(wait=60).rebuild(captured(html_v2()))
        self.assertEqual(result.status, "ready")


class T15FetchPlan(Case):

    def test_T15_by_address(self) -> None:
        kit = self.kit()
        plan = kit.fetch_plan(URL)
        self.assertEqual(plan.url, URL)
        self.assertIn(plan.mode, tuple(FetchMode))
        self.assertEqual([u.list_key for u in kit.schema(URL).units], ["job_7f3a.list_0"])
        self.assertEqual(plan.viewport, {"width": 1440, "height": 900})
        self.assertEqual(json.loads(json.dumps(plan.to_dict()))["url"], URL)

    def test_T15_no_map_no_plan(self) -> None:
        self.assertIsNone(self.kit().fetch_plan(NO_MAP))
        self.assertIsNone(self.kit().schema(NO_MAP))


class T16Names(unittest.TestCase):

    def test_T16_the_public_names(self) -> None:
        self.assertLessEqual({"Olssigo", "errors", "Event", "MemoryCache", "DiskCache"}, set(olssigo.__all__))
        for gone in ("Client", "read", "hints", "info", "pages", "rescan_spec", "Ticket"):
            self.assertFalse(hasattr(olssigo, gone), gone)

    def test_T16_no_command(self) -> None:
        self.assertIsNone(importlib.util.find_spec("olssigo.cli"))
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "pyproject.toml"), encoding="utf-8") as handle:
            self.assertNotIn("[project.scripts]", handle.read())


# ── the rest of the surface ───────────────────────────────────────────────────────────────────────────────────────
class MapsAndGroups(Case):

    def test_my_maps(self) -> None:
        self.server.put(URL2, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", alias="Notices")
        lines = self.kit().maps(group="default")
        self.assertEqual({ln.url for ln in lines}, {URL, URL2})
        notice = next(ln for ln in lines if ln.url == URL2)
        self.assertEqual(notice.alias, "Notices")
        self.assertTrue(notice.map_id)
        json.dumps([ln.to_dict() for ln in lines])

    def test_a_group_limits_the_maps(self) -> None:
        self.server.add_group("g_news", "News")
        self.server.put(URL2, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", group="g_news")
        kit = self.kit()
        self.assertEqual([ln.url for ln in kit.maps(group="g_news")], [URL2])
        self.assertEqual([ln.group for ln in kit.maps(group="g_news")], ["g_news"])
        self.assertEqual(kit.read(html_v1(), URL).verdict, "ok", "the whole drawer was loaded — a group filters maps()")
        self.assertEqual(kit.read(html_v1(), URL2).verdict, "ok")
        self.assertEqual([ln.group for ln in self.kit().maps(group="default")], [DEFAULT_GROUP])


class Revert(Case):

    def test_revert_by_address(self) -> None:
        self.builds(map_v2())
        kit = self.kit(auto_replace=True)
        self.assertEqual(kit.rebuild(captured(html_v2())).status, "replaced")
        back = kit.revert(URL)
        self.assertEqual(back.map_id, self.human["meta"]["id"])
        self.assertEqual(kit.read(html_v1(), URL).map_id, self.human["meta"]["id"])

    def test_a_human_map_is_refused(self) -> None:
        with self.assertRaises(errors.RevertRefused) as caught:
            self.kit().revert(URL)
        self.assertEqual(caught.exception.reason, "not_sdk_map")

    def test_new_keys_show_in_the_result(self) -> None:
        self.builds(map_v3())
        result = self.kit().rebuild(captured(html_v2()))
        self.assertEqual(result.key_changes["lists"]["removed"], ["job_7f3a.list_0"])



# ── constants · addresses from the maps · map files · row identity · page key ─────────────────────────────────────
PACKAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "olssigo")
PROJECT = PROJECT


def source(name: str) -> str:
    with open(os.path.join(PACKAGE, name), encoding="utf-8") as handle:
        return handle.read()


class T17ConstantsAreText(unittest.TestCase):

    def test_T17_a_constant_is_its_text(self) -> None:
        from olssigo import EventKind, Verdict
        self.assertEqual(Verdict.STALE, "stale")
        self.assertEqual("stale", Verdict.STALE)
        self.assertEqual(json.dumps({"v": Verdict.STALE}), '{"v": "stale"}')
        self.assertEqual(f"{Verdict.STALE}", "stale")
        self.assertEqual(str(EventKind.MAP_REPLACED), "map_replaced")
        self.assertEqual({Verdict.STALE: 1}["stale"], 1, "the same hash as the text")
        self.assertIs(Verdict("stale"), Verdict.STALE)

    def test_T17_a_page_compares_with_the_constant(self) -> None:
        server = FakeServer().start()
        self.addCleanup(server.stop)
        server.put(URL, body=map_v1())
        from olssigo import MapRole, Verdict
        kit = Olssigo(KEY, base_url=server.url)
        kit.maps(group="default")
        page = kit.read(html_v2(), url=URL)
        self.assertEqual(page.verdict, Verdict.STALE)
        self.assertEqual(page.map_role, MapRole.CURRENT)


class T18ConstantsMatchTheSdk(unittest.TestCase):
    """Every word the SDK gives has its constant — a new word without a constant fails here."""

    def literals(self, pattern: str, *files: str) -> set:
        found = set()
        for name in files:
            found |= set(re.findall(pattern, source(name)))
        return found

    def test_T18_verdicts(self) -> None:
        from olssigo import Verdict
        from olssigo.response import ORDER as RESPONSE
        from olssigo.verdict import ORDER as TABLE
        self.assertEqual({v.value for v in Verdict}, set(TABLE) | set(RESPONSE) | {"needs_browser", "no_map"})

    def test_T18_events(self) -> None:
        from olssigo import EventKind
        from olssigo.events import KINDS
        self.assertEqual({k.value for k in EventKind}, set(KINDS))
        emitted = self.literals(r'(?:_event|Event)\(\s*"([a-z_]+)"', "client.py", "maps.py", "rebuilding.py", "wire.py",
                                "reader.py", "events.py")
        self.assertTrue(emitted)
        self.assertLessEqual(emitted, {k.value for k in EventKind}, emitted - set(KINDS))

    def test_T18_rebuild_statuses(self) -> None:
        from olssigo import RebuildStatus
        given = self.literals(r'(?:Outcome|Rebuild)\(\s*"([a-z_]+)"', "client.py", "maps.py", "rebuilding.py",
                              "wire.py", "results.py")
        self.assertEqual(given, {s.value for s in RebuildStatus})

    def test_T18_rebuild_reasons(self) -> None:
        from olssigo import RebuildReason
        given = self.literals(r'(?:refuse\(|reason=|"reason": |Refused\([^)\n]*?,\s*)"([a-z_]+)"', "client.py",
                              "maps.py", "rebuilding.py", "wire.py", "results.py")
        given |= {"failed"}                                    # `reason=status` — a failed rebuild
        self.assertEqual(given, {r.value for r in RebuildReason}, given ^ {r.value for r in RebuildReason})



class T19BothForms(Case):

    def test_T19_raise_on_takes_constants_and_text(self) -> None:
        from olssigo import Verdict
        with self.assertRaises(errors.MapStale):
            self.kit(raise_on=(Verdict.STALE,)).read(html_v2(), URL)
        with self.assertRaises(errors.MapStale):
            self.kit(raise_on=("stale",)).read(html_v2(), URL)
        with self.assertRaises(ValueError):
            self.kit(raise_on=(Verdict.OK,))

    def test_T19_auto_replace_takes_constants_and_text(self) -> None:
        from olssigo import AutoReplace, RebuildStatus
        self.builds(map_v2())
        for value in (AutoReplace.ALWAYS, True, "always"):
            with self.subTest(value=value):
                server = FakeServer().start()
                self.addCleanup(server.stop)
                server.put(URL, body=map_v1())
                server.rescan_builder = lambda body, current: map_v2()
                kit = Olssigo(KEY, base_url=server.url, auto_replace=value)
                kit.maps(group="default")
                self.assertEqual(kit.rebuild(captured(html_v2())).status, RebuildStatus.REPLACED)
        for value in (AutoReplace.NEVER, False, "never"):
            self.assertEqual(self.kit(auto_replace=value).auto_replace, AutoReplace.NEVER)
        self.assertEqual(self.kit(auto_replace="same_keys").auto_replace, AutoReplace.SAME_KEYS)
        with self.assertRaises(ValueError):
            self.kit(auto_replace="sometimes")

    def test_T19_the_json_did_not_change(self) -> None:
        """The page's JSON is plain text and numbers — the same bytes whether the words are constants or not."""
        from olssigo import Verdict
        page = self.kit().read(html_v2(), URL)
        text = page.to_json()
        self.assertIn('"verdict": "stale"', text)
        self.assertEqual(type(json.loads(text)["verdict"]), str)
        self.assertEqual(json.dumps(page.to_dict()), json.dumps(json.loads(text), ensure_ascii=True))
        self.assertEqual(page.verdict, Verdict.STALE)


class T20AddressesFromTheMaps(Case):

    def test_T20_one_round_over_maps(self) -> None:
        from olssigo import AutoReplace, RebuildStatus
        self.server.add_group("grp_city", "City")
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", group="grp_city")
        self.server.put(URL2, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", group="grp_city")
        self.server.put("https://other.example/list", body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        self.builds(map_v2())
        pages = {URL: html_v2(), URL2: html_v2()}                         # both changed their layout
        overrides = {handle_of(URL2): {"auto_replace": AutoReplace.ALWAYS}}
        kit = self.kit()
        got = {}
        for m in kit.maps(group="grp_city"):                               # the user's loop — addresses from the maps
            page = kit.read(pages[m.url], url=m.url)
            result = kit.rebuild(captured(pages[m.url], url=m.url), **overrides.get(m.page_key, {}))
            got[m.page_key] = (page.verdict, result.status)
        self.assertEqual(got, {handle_of(URL): ("stale", RebuildStatus.READY),
                               handle_of(URL2): ("stale", RebuildStatus.REPLACED)})
        self.server.put("https://board.example/events", body=map_v1(), group="grp_city")   # scanned in the extension
        later(self, settings.SYNC_INTERVAL_SECONDS + 1)                            # the next round, minutes later
        self.assertIn("https://board.example/events", [m.url for m in kit.maps(group="grp_city")],
                      "the next round has the new page")


class T21MapFile(Case):

    def test_T21_the_current_map_file(self) -> None:
        kit = self.kit()
        got = kit.map(URL)
        self.assertEqual(got, self.human)
        self.assertIsNone(kit.map(NO_MAP))

    def test_T21_a_copy(self) -> None:
        kit = self.kit()
        got = kit.map(URL)
        got["extract"]["lists"][0]["sets"][0]["record_selector"] = "nothing.here"
        self.assertEqual(kit.read(html_v1(), URL).verdict, "ok", "the SDK's cache did not change")
        self.assertEqual(kit.map(URL), self.human)

    def test_T21_with_the_spares(self) -> None:
        current = self.server.put(URL, body=map_v2(), extracted_at="2026-11-05T00:00:00Z")
        kit = self.kit()
        self.assertEqual(kit.map(URL)["meta"]["id"], current["meta"]["id"])
        self.assertEqual([f["meta"]["id"] for f in kit.spare_maps(URL)], [self.human["meta"]["id"]])
        self.assertEqual(kit.spare_maps(NO_MAP), [])


class R01NoRowIdentity(Case):
    """The SDK gives no row identity: what makes two rows the same is the store's to decide."""

    def test_R01_records_and_lists_carry_no_identity(self) -> None:
        page = self.kit().read(html_v1(), URL)
        rows = page.records()
        self.assertEqual(len(rows), 3)
        self.assertNotIn("row_key", json.dumps(page.to_dict()))
        self.assertEqual(list(rows[0])[0], "list_key")
        self.assertNotIn("row_key", rows[0])
        for unit in page.lists:
            self.assertNotIn("shared_links", unit)
            for box in unit["boxes"]:
                for row in box["rows"]:
                    self.assertNotIn("identity", row)

    def test_R01_shared_links_is_not_an_argument(self) -> None:
        with self.assertRaises(TypeError):
            self.kit().read(html_v1(), URL, shared_links={})              # type: ignore[call-arg]

    def test_R01_page_no_still_works(self) -> None:
        page = self.kit().read(html_v1(rows=1), URL, page_no=2)          # page 2: fewer rows than the scan is fine
        self.assertEqual(page.page_no, 2)
        self.assertTrue(page.ok)

    def test_R01_a_single_record_has_no_identity(self) -> None:
        page = self.kit().read(RECORD_HTML, URL, map=record_map())
        (row,) = [r for r in page.records() if r["list_key"] == "job_7f3a.rec_0"]
        self.assertEqual(set(row), {"list_key", "title", "link"})


class R02RecordsOfReadUnits(Case):
    """`records()` gives the rows of the units that read right (`ok` · `degraded`) by default."""

    def test_R02_an_ok_page_gives_every_row(self) -> None:
        page = self.kit().read(html_v1(), URL)
        self.assertEqual(page.records(), page.records(all_units=True))
        self.assertEqual(len(page.records()), 3)

    def test_R02_a_stale_list_next_to_an_ok_one(self) -> None:
        page = self.kit().read(two_lists_html(), URL, map=two_lists_map())
        self.assertEqual(page.verdict, "stale")
        verdicts = {u["key"]: u["verdict"] for u in page.lists}
        self.assertEqual(verdicts, {"job_7f3a.list_0": "ok", "job_7f3a.list_1": "stale"})
        self.assertEqual({r["list_key"] for r in page.records()}, {"job_7f3a.list_0"}, "only the list that read right")
        self.assertEqual(len(page.records()), 3)
        self.assertEqual(len(page.records(all_units=True)), 6)
        self.assertEqual(page.records(list_key="job_7f3a.list_1"), [])
        self.assertEqual(len(page.records(list_key="job_7f3a.list_1", all_units=True)), 3)
        self.assertEqual(page.to_dict()["records"], page.records(), "the JSON holds the same rows")
        self.assertEqual(json.loads(page.to_json())["records"], page.records())
        with self.assertRaises(TypeError):
            page.records("job_7f3a.list_0", True)                          # type: ignore[misc]


class R03NoIdentityModule(unittest.TestCase):

    def test_R03_link_not_address_still_comes(self) -> None:
        html = ('<!doctype html><html><body><section><h2>Notice</h2><ul>' +
                "".join(f'<li><a href="javascript:go({i})">{100 + i}</a> <span>2026.11.0{i + 1}</span></li>'
                        for i in range(3)) + "</ul></section></body></html>")
        m = map_v1()
        m["extract"]["lists"][0]["sets"][0]["fields"].append(
            {"key": "link", "selector": "a", "type": "URL", "attr": "href", "is_hidden": False})
        events: list = []
        self.kit_events(html, m, events)
        self.assertIn("link_not_address", [e.kind for e in events])

    def kit_events(self, html, the_map, events) -> None:
        events.extend(Olssigo(KEY, base_url="http://127.0.0.1:9").read(html, URL, map=the_map).events)


class R04DocsHaveNoRowIdentity(unittest.TestCase):

    def test_R04_readme_examples_docs(self) -> None:
        paths = sorted(os.path.join(PROJECT, n) for n in os.listdir(PROJECT) if n.endswith(".md"))   # README and docs
        folder = os.path.join(PROJECT, "examples")
        paths += [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if n.endswith(".py")]
        for path in paths:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            for word in ("row_key", "shared_links"):
                with self.subTest(path=os.path.basename(path), word=word):
                    self.assertNotIn(word, text)


def two_lists_html() -> str:
    """The board twice — `section.a` and `section.b`."""
    html = html_v1()
    section = re.search(r"<section>.*?</section>", html, re.S).group(0)
    return html.replace(section, section.replace("<section>", '<section class="a">') +
                        section.replace("<section>", '<section class="b">'))


def two_lists_map():
    """Two lists over `two_lists_html()` — the second one's date field points at nothing (stale)."""
    import copy
    m = map_v1()
    first = m["extract"]["lists"][0]
    first["list_selector"] = "section.a"
    second = copy.deepcopy(first)
    second.update(list_id="list_1", key="job_7f3a.list_1", list_selector="section.b")
    second["sets"][0].update(set_id="set_1", key="job_7f3a.set_1")
    second["sets"][0]["fields"][1]["selector"] = "b.gone"
    m["extract"]["lists"].append(second)
    m["meta"]["baseline"]["units"]["set_1"] = copy.deepcopy(m["meta"]["baseline"]["units"]["set_0"])
    m["page"]["units"]["set_1"] = copy.deepcopy(m["page"]["units"].get("set_0"))
    return m


#: A page with one single record (an intro box) — the board sample plus a record unit.
RECORD_HTML = ('<!doctype html><html><body><div class="intro"><h3>About</h3><a href="/about">more</a></div>'
               '<section><h2>Notice</h2><ul><li>100 <span>2026.11.01</span></li></ul></section></body></html>')


def record_map():
    m = map_v1()
    m["extract"]["records"] = [{"key": "job_7f3a.rec_0", "record_id": "rec_0", "selector": "div.intro",
                                "fields": [{"key": "title", "selector": "h3", "attr": "text", "type": "TEXT"},
                                           {"key": "link", "selector": "a", "attr": "href", "type": "URL"}]}]
    return m


class T23PageKey(Case):

    def test_T23_the_page_key(self) -> None:
        kit = self.kit()
        (line,) = kit.maps(group="default")
        self.assertEqual(kit.read(html_v1(), URL + "?p=2").page_key, line.page_key)
        self.assertEqual(line.page_key, handle_of(URL))
        self.assertIsNone(kit.read("<html></html>", NO_MAP).page_key)


class T24PublicNames(unittest.TestCase):
    CONSTANTS = ["Verdict", "EventKind", "RebuildStatus", "RebuildReason", "RebuildUnit", "LeftOutReason",
                 "AutoReplace", "MapRole", "RobotsState", "PagerKind", "LogLevel", "FetchMode", "UnitKind",
                 "AdviceKind", "ReasonKind"]

    def test_T24_the_public_names(self) -> None:
        self.assertEqual(sorted(olssigo.__all__),
                         sorted(["Olssigo", "PageOptions", "Thresholds", "FetchPlan", "Schema", "Page", "MapLine",
                                 "MapList", "Rebuild", "errors", "Event", "Advice", "MemoryCache", "DiskCache",
                                 "UnitPlace"]
                                + self.CONSTANTS))
        for name in self.CONSTANTS:
            self.assertTrue(getattr(olssigo, name))

    def test_T24_readme_and_examples_compare_with_constants(self) -> None:
        import ast
        words = set()
        for name in self.CONSTANTS:
            words |= {m.value for m in getattr(olssigo, name)}
        with open(os.path.join(PROJECT, "README.md"), encoding="utf-8") as handle:
            codes = [("README.md", c) for c in re.findall(r"```python\n(.*?)```", handle.read(), re.S)]
        folder = os.path.join(PROJECT, "examples")
        for name in sorted(os.listdir(folder)):
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    codes.append((name, handle.read()))
        self.assertGreater(len(codes), 8)
        for where, code in codes:
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in words:
                    self.fail(f"{where}: the text {node.value!r} — compare with the constant")


# ── page options · reading with a line · page.records() ───────────────────────────────────────────────────────────
class PagesCase(Case):
    """Two pages — URL (alias "Notices") · URL2 (alias "Events")."""

    def setUp(self) -> None:
        super().setUp()
        self.server.pages[handle_of(URL)]["alias"] = "Notices"
        self.other = self.server.put(URL2, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", alias="Events")

    def page_id(self, url: str) -> str:
        return self.server.pages[handle_of(url)]["page_id"]


class T25PageOptions(unittest.TestCase):

    def test_T25_unknown_names_and_positions_are_type_errors(self) -> None:
        from olssigo import PageOptions
        with self.assertRaises(TypeError):
            PageOptions("Notices", auto_rebuild=True)                    # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            PageOptions("Notices", "https://board.example/list")         # type: ignore[misc]
        with self.assertRaises(TypeError):
            PageOptions()                                                 # type: ignore[call-arg]

    def test_T25_extra_comes_back_as_given(self) -> None:
        from olssigo import PageOptions
        mine = {"pages": 3, "min_fill": {"date": 0.9}}
        options = PageOptions("pg_" + "0" * 32, spares=False, wait=60, extra=mine)
        self.assertIs(options.extra, mine)
        self.assertEqual(PageOptions("Notices").extra, {})
        self.assertEqual((options.spares, options.wait, options.url, options.raise_on), (False, 60.0, None, None))

    def test_T25_frozen(self) -> None:
        from olssigo import PageOptions
        options = PageOptions("Notices", spares=False)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            options.spares = True                                         # type: ignore[misc]

    def test_T25_values_are_checked_when_made(self) -> None:
        from olssigo import PageOptions
        for bad in (dict(auto_replace="sometimes"), dict(wait=-1), dict(raise_on=("broken",)), dict(extra=[1])):
            with self.subTest(bad), self.assertRaises((ValueError, TypeError)):
                PageOptions("Notices", **bad)
        for not_a_page in ("", "https://board.example/list", None):
            with self.subTest(not_a_page), self.assertRaises((ValueError, TypeError)):
                PageOptions(not_a_page)                                    # type: ignore[arg-type]

    def test_T25_two_for_one_page_is_an_error(self) -> None:
        from olssigo import PageOptions
        with self.assertRaises(ValueError):
            Olssigo(KEY, pages=[PageOptions("Notices"), PageOptions("Notices", spares=False)])
        with self.assertRaises(TypeError):
            Olssigo(KEY, pages=[{"page": "Notices"}])


class T26Precedence(PagesCase):

    def test_T26_auto_replace_per_page(self) -> None:
        from olssigo import AutoReplace, PageOptions, RebuildStatus
        self.builds(map_v2())
        kit = self.kit(auto_replace=AutoReplace.NEVER, pages=[PageOptions("Events", auto_replace=AutoReplace.ALWAYS)])
        self.assertEqual(kit.rebuild(captured(html_v2(), url=URL2)).status, RebuildStatus.REPLACED, "the page's own")
        self.assertEqual(kit.rebuild(captured(html_v2(), url=URL)).status, RebuildStatus.READY,
                         "no PageOptions — Olssigo's")

    def test_T26_the_call_wins(self) -> None:
        from olssigo import AutoReplace, PageOptions, RebuildStatus
        self.builds(map_v2())
        kit = self.kit(pages=[PageOptions("Events", auto_replace=AutoReplace.ALWAYS)])
        result = kit.rebuild(captured(html_v2(), url=URL2), auto_replace=AutoReplace.NEVER)
        self.assertEqual(result.status, RebuildStatus.READY)


class T27TheMapsPage(PagesCase):

    def test_T27_read_uses_the_pages_options(self) -> None:
        from olssigo import PageOptions, Verdict, errors
        self.server.put(URL, body=map_v2(), extracted_at="2026-10-01T00:00:00Z")           # a spare that fits v2
        kit = self.kit(pages=[PageOptions(self.page_id(URL), spares=False, raise_on=(Verdict.STALE,),
                                          thresholds=Thresholds(record_ratio_low=0.5))])
        with self.assertRaises(errors.MapStale) as caught:
            kit.read(html_v2(), URL)
        self.assertIn("stale", [e.kind for e in caught.exception.result.events], "the page's events ride on it")
        page = kit.read(html_v2(), URL, raise_on=(), spares=True)                           # the call wins
        self.assertEqual(page.map_role, "spare")
        self.assertEqual(kit.read(html_v1(), URL2).verdict, Verdict.OK, "another page — Olssigo's")

    def test_T27_another_address_read_with_map_is_still_that_page(self) -> None:
        from olssigo import PageOptions, errors
        kit = self.kit(pages=[PageOptions("Notices", raise_on=("stale",))])
        with self.assertRaises(errors.MapStale):
            kit.read(html_v2(), "https://elsewhere.example/copy", map="Notices")

    def test_T27_rebuild_waits_as_the_page_says(self) -> None:
        from olssigo import PageOptions, RebuildStatus
        kit = self.kit(wait=30, pages=[PageOptions("Notices", wait=0)])            # the server has not built it yet
        kit.maps(group="default")                                                          # loading paces its downloads
        self.sleep.reset_mock()
        self.assertEqual(kit.rebuild(captured(html_v2(), url=URL)).status, RebuildStatus.PENDING,
                         "wait=0 — submit only")
        self.sleep.assert_not_called()

    def test_T27_a_map_file_has_no_page(self) -> None:
        from olssigo import PageOptions
        kit = self.kit(pages=[PageOptions("Notices", raise_on=("stale",))])
        self.assertEqual(kit.read(html_v2(), URL, map=map_v1()).verdict, "stale", "no page — no PageOptions")

    def test_T27_options_for_a_page_not_scanned_yet(self) -> None:
        from olssigo import PageOptions
        kit = self.kit(pages=[PageOptions("Not scanned yet", spares=False)])
        self.assertEqual(kit.read(html_v1(), URL).verdict, "ok")


class T28ByIdOrAlias(PagesCase):

    def test_T28_by_page_id_and_by_alias(self) -> None:
        from olssigo import PageOptions
        by_id, by_alias = PageOptions(self.page_id(URL), spares=False), PageOptions("Events", extra={"n": 2})
        kit = self.kit(pages=[by_id, by_alias])
        self.assertIs(kit.options(URL), by_id)
        self.assertIs(kit.options("Events"), by_alias)

    def test_T28_an_alias_on_two_pages(self) -> None:
        from olssigo import PageOptions
        self.server.pages[handle_of(URL2)]["alias"] = "Notices"
        kit = self.kit(pages=[PageOptions("Notices", spares=False)], loaded=False)
        with self.assertRaises(ValueError) as caught:
            kit.maps(group="default")
        for url in (URL, URL2):
            self.assertIn(self.page_id(url), str(caught.exception))
        with self.assertRaises(ValueError):
            kit.read(html_v1(), URL)

    def test_T28_by_id_and_by_alias_for_one_page(self) -> None:
        from olssigo import PageOptions
        kit = self.kit(pages=[PageOptions(self.page_id(URL)), PageOptions("Notices")], loaded=False)
        with self.assertRaises(ValueError):
            kit.maps(group="default")
        with self.assertRaises(ValueError):
            kit.read(html_v1(), URL)


class T29TheLines(PagesCase):

    def test_T29_page_id_options_url(self) -> None:
        from olssigo import PageOptions
        secret = URL2 + "?token=abc"
        mine = PageOptions("Events", url=secret, extra={"pages": 3})
        kit = self.kit(pages=[mine])
        lines = {m.page_id: m for m in kit.maps(group="default")}
        self.assertEqual(set(lines), {self.page_id(URL), self.page_id(URL2)})
        events, notices = lines[self.page_id(URL2)], lines[self.page_id(URL)]
        self.assertEqual((events.url, events.options.extra["pages"]), (secret, 3), "PageOptions.url is the address")
        self.assertIs(events.options, mine)
        self.assertEqual(notices.url, URL, "no PageOptions — the server's address")
        self.assertEqual((notices.options.page, notices.options.spares, notices.options.extra),
                         (self.page_id(URL), None, {}), "a default PageOptions")
        self.assertNotIn("options", notices.to_dict(), "the JSON of a line is the server's")
        for given in (events, self.page_id(URL2), "Events", URL2):
            with self.subTest(given):
                self.assertIs(kit.options(given), mine)

    def test_T29_options_by_an_address_with_several_maps(self) -> None:
        self.server.put(URL2, page_key="board.example/notice#bbbbbbbbbbbb", body=map_v1())   # same address
        kit = self.kit()
        with self.assertRaises(ValueError) as caught:
            kit.options("https://board.example/notice?code=c")
        self.assertIn(self.page_id(URL2), str(caught.exception))
        with self.assertRaises(ValueError):
            kit.map("https://board.example/notice?code=c")


class T30MapByPage(PagesCase):

    def test_T30_page_id_and_alias(self) -> None:
        kit = self.kit()
        for given in (self.page_id(URL2), "Events"):
            with self.subTest(given):
                page = kit.read(html_v1(), "https://elsewhere.example/x", map=given)
                self.assertEqual((page.map_id, page.page_id), (self.other["meta"]["id"], self.page_id(URL2)))
                self.assertEqual(kit.map(given)["meta"]["id"], self.other["meta"]["id"])
                self.assertEqual(kit.fetch_plan(given).url, URL2)
        self.assertEqual(kit.read(html_v1(), URL, map="No such alias").verdict, "no_map")
        (line,) = [m for m in kit.maps(group="default") if m.alias == "Notices"]
        self.assertEqual(kit.map(line)["meta"]["id"], self.human["meta"]["id"])


class T31Records(Case):

    def test_T31_records_is_a_method(self) -> None:
        page = self.kit().read(html_v1(), URL)
        rows = page.records()
        self.assertEqual(rows, page.to_dict()["records"], "the JSON keeps its records")
        self.assertEqual(len(rows), 3)
        self.assertEqual(page.records(list_key="job_7f3a.list_0"), rows)
        self.assertEqual(page.records(list_key="nothing"), [])
        with self.assertRaises(TypeError):
            page.records("job_7f3a.list_0")                               # type: ignore[misc]
        self.assertEqual(page.page_id, self.server.pages[handle_of(URL)]["page_id"])
        self.assertIsNone(self.kit().read(html_v1(), URL, map=map_v1()).page_id, "a map file — no page")
        self.assertIsNone(self.kit().read(html_v1(), "https://elsewhere.example/").page_id)


class T33DocsUseTheShape(unittest.TestCase):

    def codes(self):
        with open(os.path.join(PROJECT, "README.md"), encoding="utf-8") as handle:
            out = [("README.md", c) for c in re.findall(r"```python\n(.*?)```", handle.read(), re.S)]
        folder = os.path.join(PROJECT, "examples")
        for name in sorted(os.listdir(folder)):
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    out.append((name, handle.read()))
        return out

    def test_T33_no_records_attribute_no_spread_settings_no_address_pages(self) -> None:
        import ast
        for where, code in self.codes():
            tree = ast.parse(code)
            calls = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == "records" and id(node) not in calls:
                    self.fail(f"{where}: page.records as an attribute — it is page.records()")
                if isinstance(node, ast.keyword) and node.arg is None:
                    self.fail(f"{where}: settings passed with ** — use PageOptions")
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "PageOptions" and node.args:
                    first = node.args[0]
                    if isinstance(first, ast.Constant) and str(first.value).startswith(("http://", "https://")):
                        self.fail(f"{where}: PageOptions points to an address — give a Page ID or an alias")


# ── page options that match no page ───────────────────────────────────────────────────────────────────────────────
class T34UnmatchedPageOptions(PagesCase):

    def warnings(self, run):
        with self.assertLogs("olssigo", "WARNING") as logs:
            run()
            log.warning("end")                                            # assertLogs needs at least one line
        return [r.getMessage() for r in logs.records if r.getMessage() != "end"]

    def test_T34_one_line_for_each_that_matches_no_page(self) -> None:
        from olssigo import PageOptions
        """Only a Page ID loaded with `maps(page_ids=...)` can be known to match no page — an alias may sit in a group
        not loaded."""
        absent = "pg_" + "0" * 32
        kit = self.kit(pages=[PageOptions("Notcies", spares=False), PageOptions(absent, wait=0),
                              PageOptions(self.page_id(URL), spares=False)], loaded=False)
        ids = [self.page_id(URL), self.page_id(URL2), absent]
        lines = self.warnings(lambda: (kit.maps(page_ids=ids), kit.read(html_v1(), URL), kit.maps(page_ids=ids),
                                       kit.read(html_v1(), URL2)))
        self.assertEqual(lines, [f"olssigo: PageOptions('{absent}') matches no page — check the alias or Page ID"],
                         "one line, once — none for the one that matches, none for an alias")
        self.assertEqual(kit.read(html_v1(), URL).verdict, "ok", "reading goes on")
        self.assertNotIn("page_options", " ".join(self.kinds()), "no event")
        self.assertEqual({e.kind for e in self.events} - {k.value for k in __import__("olssigo").EventKind}, set())

    def test_T34_not_after_a_group(self) -> None:
        from olssigo import PageOptions
        self.server.add_group("grp_city", "City")
        self.server.move(handle_of(URL), "grp_city")
        kit = self.kit(pages=[PageOptions("Events", spares=False)])
        self.assertEqual(self.warnings(lambda: kit.maps(group="grp_city")), [], "a group may not hold every page")
        self.assertEqual(self.warnings(lambda: kit.maps(group="default")), [], "every page — Events is one")

    def test_T34_no_line_when_all_match(self) -> None:
        from olssigo import PageOptions
        kit = self.kit(pages=[PageOptions("Notices"), PageOptions(self.page_id(URL2))])
        self.assertEqual(self.warnings(lambda: kit.maps(group="default")), [])


class T35PageIdShape(PagesCase):

    def test_T35_an_alias_that_starts_with_pg(self) -> None:
        from olssigo import PageOptions
        self.server.pages[handle_of(URL2)]["alias"] = "pg_notes"
        mine = PageOptions("pg_notes", spares=False)
        kit = self.kit(pages=[mine])
        page = kit.read(html_v1(), "https://elsewhere.example/x", map="pg_notes")
        self.assertEqual(page.page_id, self.page_id(URL2))
        self.assertIs(kit.options("pg_notes"), mine)
        self.assertEqual(kit.map("pg_notes")["meta"]["id"], self.other["meta"]["id"])
        self.assertIs(kit.options(URL2), mine, "the PageOptions found the page by its alias")

    def test_T35_a_page_id_still_works(self) -> None:
        kit = self.kit()
        self.assertEqual(kit.read(html_v1(), URL, map=self.page_id(URL2)).page_id, self.page_id(URL2))
        self.assertEqual(kit.map(self.page_id(URL))["meta"]["id"], self.human["meta"]["id"])

    def test_T35_the_shape_is_one_constant(self) -> None:
        from olssigo import settings
        self.assertTrue(settings.PAGE_ID.fullmatch(self.page_id(URL)))
        for not_one in ("pg_notes", "pg_" + "0" * 31, "pg_" + "A" * 32, "page_" + "0" * 32):
            self.assertIsNone(settings.PAGE_ID.fullmatch(not_one), not_one)


if __name__ == "__main__":
    unittest.main()
