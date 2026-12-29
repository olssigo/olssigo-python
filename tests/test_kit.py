"""The SDK as a kit: one or two lines inside a script the user already has — the script fetches, the SDK reads
with the map found by the address and says whether the data can be used.
"""

from __future__ import annotations

import importlib.util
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
from fake_server import DEFAULT_GROUP, FakeServer, KEY, handle_of, later, past, no_sleep
from support import PROJECT
from gathered import gathered
from olssigo import errors, settings
from legacy import Kit as Olssigo
from world import URL, captured, html_challenge, html_error, html_v1, html_v2, map_v1, map_v2, map_v3
from support import texts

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

        self.assertTrue(page.usable)
        self.assertEqual(page.verdict, "ok")
        self.assertEqual(page.problems, [])
        self.assertEqual(len(page.rows()), 3)
        self.assertEqual(page.rows()[0]["list_key"], "job_7f3a.list_0")
        self.assertEqual(page.rows()[0]["text_2"], "2026.11.01")
        self.assertEqual(page.map_id, self.human["meta"]["id"])
        self.assertEqual(page.map_role, "current")
        self.assertEqual(page.url, URL)
        self.assertEqual([ln["key"] for ln in page.lists], ["job_7f3a.list_0"])
        self.assertEqual([u.key for u in page.units], ["job_7f3a.list_0"])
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
        self.assertIs(again["usable"], True)
        self.assertEqual(len(again["rows"]), 3)


class T02NoMap(Case):

    def test_T02_an_address_without_a_map_is_a_verdict(self) -> None:
        page = self.kit().read("<html><body><p>news</p></body></html>", NO_MAP)
        self.assertEqual(page.verdict, "no_map")
        self.assertFalse(page.usable)
        self.assertEqual(page.rows(), [])
        self.assertIsNone(page.map_id)
        self.assertIsNone(page.map_role)
        self.assertTrue(page.problems)


class T03Broken(Case):

    def test_T03_a_broken_page_is_stale_without_an_exception(self) -> None:
        page = self.kit().read(html_v2(), URL)            # the site changed its layout; no spare, no newer map
        self.assertEqual(page.verdict, "stale")
        self.assertFalse(page.usable)
        self.assertTrue(page.problems)

    def test_T03_404_is_gone(self) -> None:
        page = self.kit().read(html_error(404), URL, status=404)
        self.assertEqual(page.verdict, "gone")
        self.assertFalse(page.usable)
        self.assertIn("http 404", texts(page.problems))

    def test_T03_a_challenge_is_blocked(self) -> None:
        page = self.kit().read(html_challenge(), URL, status=403)
        self.assertEqual(page.verdict, "blocked")
        self.assertFalse(page.usable)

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
        self.assertFalse(page.usable)


class T04Threads(Case):

    def test_T04_scrapy_callbacks_share_one_olssigo(self) -> None:
        self.server.put(URL2, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        got: list = []
        errors_seen: list = []

        def parse(url: str) -> None:                      # a Scrapy callback — many at once
            try:
                page = kit.read(html_v1(), url)
                got.append((url, page.verdict, len(page.rows()), page.map_id))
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
        self.assertEqual(first.status, "adopted")
        second = kit.rebuild(captured(html_v2(), url=URL2))
        self.assertEqual(second.status, "ready", "the default again")
        self.assertEqual(len(self.server.adopted()), 1)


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
class T12Rebuild(Case):

    def test_T12_auto_replace_true_replaces(self) -> None:
        self.builds(map_v2())
        result = self.kit(auto_replace=True).rebuild(captured(html_v2()))
        self.assertEqual(result.status, "adopted")
        self.assertIn("map_adopted", self.kinds())

    def test_T12_a_refusal_is_a_result(self) -> None:
        self.server.rescans_on = False
        result = self.kit().rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", "server_off"))

    def test_T12_a_candidate_that_does_not_read_is_rejected(self) -> None:
        self.builds(map_v1())
        result = self.kit(auto_replace=True).rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("rejected", "check"))

    def test_T12_a_browser_is_not_taken_only_what_the_script_returned(self) -> None:
        class Tab:
            url = URL

            def evaluate(self, script):
                raise AssertionError("the SDK ran something in the browser")
        kit = self.kit()
        reading = kit.page(URL, kit.rules).read(html_v2(), url=URL, rendered=True)
        for given in (Tab(), "<html></html>"):
            with self.subTest(type(given).__name__), self.assertRaises(TypeError) as caught:
                reading.rebuild(given)
            self.assertIn("tab.evaluate(page.capture_script())", str(caught.exception))
        with self.assertRaises(ValueError):
            reading.rebuild(None)                         # the script gave back nothing


class T13TwoWays(Case):

    def outcome(self, how: str) -> Dict[str, Any]:
        self.builds(map_v2())
        kit = self.kit()
        if how == "dict":
            result = kit.rebuild(captured(html_v2()))
        else:
            script = kit.capture_script(URL)
            self.assertIn('"max_nodes": ', script)
            the_capture = captured(html_v2())             # the user ran `script` in their own browser
            result = kit.rebuild(the_capture)
        return {"status": result.status, "reason": result.reason, "key_changes": result.key_changes}

    def test_T13_a_capture_and_capture_script_agree(self) -> None:
        got = []
        for how in ("dict", "script"):
            self.server.stop()
            self.server = FakeServer().start()
            self.addCleanup(self.server.stop)
            self.human = self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
            got.append(self.outcome(how))
        self.assertEqual(got[0]["status"], "ready")
        self.assertEqual(got[0], got[1])

    def test_T13_capture_script_without_a_map_is_none(self) -> None:
        self.assertIsNone(self.kit().capture_script(NO_MAP))


class T14Later(Case):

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
        page = self.kit().page(URL)
        self.assertEqual(page.url, URL)
        self.assertIn(page.hints.browser, (True, False, None))
        self.assertEqual([u.key for u in page.scan.units], ["job_7f3a.list_0"])
        self.assertEqual(page.hints.viewport, {"width": 1440, "height": 900})
        self.assertNotIn("url", page.hints.to_dict(), "the address is the page's")

    def test_T15_no_map_no_plan(self) -> None:
        self.assertIsNone(self.kit().fetch_plan(NO_MAP))
        self.assertIsNone(self.kit().schema(NO_MAP))


class T16Names(unittest.TestCase):

    def test_T16_the_public_names(self) -> None:
        self.assertLessEqual({"Olssigo", "errors", "Event", "MemoryCache", "DiskCache"}, set(olssigo.__all__))
        for gone in ("Client", "read", "hints", "info", "rescan_spec", "Ticket"):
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
        self.assertEqual(kit.rebuild(captured(html_v2())).status, "adopted")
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
        self.assertEqual(str(EventKind.MAP_ADOPTED), "map_adopted")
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
        """Every word the rebuild machinery says becomes one of the constants, and every constant is said."""
        from olssigo import RebuildStatus
        from olssigo.results import status_of
        given = self.literals(r'(?:Outcome|Rebuild)\(\s*"([a-z_]+)"', "client.py", "maps.py", "rebuilding.py",
                              "wire.py", "results.py")
        named = self.literals(r"RebuildStatus\.([A-Z_]+)", "client.py", "results.py", "pages.py")
        self.assertEqual({status_of(w) for w in given} | {RebuildStatus[n] for n in named}, set(RebuildStatus))

    def test_T18_rebuild_reasons(self) -> None:
        from olssigo import RebuildReason
        from olssigo.results import reason_of
        given = self.literals(r'(?:refuse\(|reason=|"reason": |Refused\([^)\n]*?,\s*)"([a-z_]+)"', "client.py",
                              "maps.py", "rebuilding.py", "wire.py", "results.py", "pages.py")
        named = self.literals(r"RebuildReason\.([A-Z_]+)", "client.py", "results.py", "pages.py", "rebuilding.py")
        given |= {"failed"}                                    # `reason=status` — a failed rebuild
        said = {reason_of(w) for w in given} | {RebuildReason[n] for n in named}
        self.assertEqual(said, set(RebuildReason), set(RebuildReason) ^ said)


class T19BothForms(Case):

    def test_T19_adopt_takes_constants_and_text(self) -> None:
        from olssigo import Adopt, Olssigo as Connection, RebuildRules, RebuildStatus, Rules
        for value in (Adopt.ALWAYS, "always"):
            with self.subTest(value=value):
                server = FakeServer().start()
                self.addCleanup(server.stop)
                server.put(URL, body=map_v1())
                server.rescan_builder = lambda body, current: map_v2()
                rules = Rules(rebuild=RebuildRules(adopt=value))
                (page,) = Connection(KEY, base_url=server.url).group("default", rules=rules)
                reading = page.read(html_v2(), url=URL)
                self.assertEqual(reading.rebuild(captured(html_v2())).status, RebuildStatus.ADOPTED)
        self.assertIs(RebuildRules(adopt="never").adopt, Adopt.NEVER)
        self.assertIs(RebuildRules(adopt="if_core_kept").adopt, Adopt.IF_CORE_KEPT)
        for wrong in ("sometimes", True, False):
            with self.subTest(wrong=wrong), self.assertRaises((ValueError, TypeError)):
                RebuildRules(adopt=wrong)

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

    def test_T20_one_round_over_a_group(self) -> None:
        """The user's loop: the addresses come from the pages, each page reads and, when it says so, rebuilds —
        one page with its own rules."""
        from olssigo import Adopt, Olssigo as Connection, RebuildRules, RebuildStatus, Rules
        self.server.add_group("grp_city", "City")
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", group="grp_city")
        self.server.put(URL2, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", group="grp_city")
        self.server.put("https://other.example/list", body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        self.builds(map_v2())
        html = {URL: html_v2(), URL2: html_v2()}                          # both changed their layout
        olssigo_ = Connection(KEY, base_url=self.server.url, cache=olssigo.MemoryCache())
        pages = olssigo_.group("grp_city", rules=Rules(rebuild=RebuildRules()))
        (second,) = olssigo_.pages([p.id for p in pages if p.url == URL2],
                                   rules=Rules(rebuild=RebuildRules(adopt=Adopt.ALWAYS)))
        got = {}
        for page in pages:
            page = second if page.id == second.id else page
            reading = page.read(html[page.url])
            result = reading.rebuild(captured(html[page.url], url=page.url)) if reading.should_rebuild else None
            got[page.page_key] = (reading.verdict, result and result.status)
        self.assertEqual(got, {handle_of(URL): ("stale", RebuildStatus.READY),
                               handle_of(URL2): ("stale", RebuildStatus.ADOPTED)})
        self.server.put("https://board.example/events", body=map_v1(), group="grp_city")   # scanned in the extension
        later(self, past())                            # the next round, minutes later
        self.assertIn("https://board.example/events", [p.url for p in pages.refresh()],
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
        rows = page.rows()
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
        self.assertTrue(page.usable)

    def test_R01_a_single_record_has_no_identity(self) -> None:
        page = self.kit().read(RECORD_HTML, URL, map=record_map())
        (row,) = [r for r in page.rows() if r["list_key"] == "job_7f3a.rec_0"]
        self.assertEqual(set(row), {"list_key", "title", "link"})


class R02RecordsOfReadUnits(Case):
    """`records()` gives the rows of the units that read right (`ok` · `degraded`) by default."""

    def test_R02_an_ok_page_gives_every_row(self) -> None:
        page = self.kit().read(html_v1(), URL)
        self.assertEqual(page.rows(), page.rows(include_broken=True))
        self.assertEqual(len(page.rows()), 3)

    def test_R02_a_stale_list_next_to_an_ok_one(self) -> None:
        page = self.kit().read(two_lists_html(), URL, map=two_lists_map())
        self.assertEqual(page.verdict, "stale")
        verdicts = {u["key"]: u["verdict"] for u in page.lists}
        self.assertEqual(verdicts, {"job_7f3a.list_0": "ok", "job_7f3a.list_1": "stale"})
        self.assertEqual({r["list_key"] for r in page.rows()}, {"job_7f3a.list_0"}, "only the list that read right")
        self.assertEqual(len(page.rows()), 3)
        self.assertEqual(len(page.rows(include_broken=True)), 6)
        self.assertEqual(page.rows(unit="job_7f3a.list_1"), [])
        self.assertEqual(len(page.rows(unit="job_7f3a.list_1", include_broken=True)), 3)
        self.assertEqual(page.to_dict()["rows"], page.rows(), "the JSON holds the same rows")
        self.assertEqual(json.loads(page.to_json())["rows"], page.rows())
        with self.assertRaises(TypeError):
            page.rows("job_7f3a.list_0", True)                          # type: ignore[misc]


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


def pages_of_the_docs() -> List[str]:
    """The README and the other pages beside it, and docs/."""
    return sorted(os.path.join(at, n) for at in (PROJECT, os.path.join(PROJECT, "docs")) for n in os.listdir(at)
                  if n.endswith(".md"))


class R04DocsHaveNoRowIdentity(unittest.TestCase):

    def test_R04_readme_examples_docs(self) -> None:
        paths = pages_of_the_docs()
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
                 "MapRole", "RobotsState", "PagerKind", "UnitKind", "ProblemKind", "Area", "SmallImages",
                 "Adopt", "BuildStatus", "BuildReason"]

    def test_T24_readme_and_examples_compare_with_constants(self) -> None:
        import ast
        words = set()
        for name in self.CONSTANTS:
            words |= {m.value for m in getattr(olssigo, name)}
        codes = []
        docs = os.path.join(PROJECT, "docs")
        for path in [os.path.join(PROJECT, "README.md"), *(p for p in pages_of_the_docs() if p.startswith(docs))]:
            with open(path, encoding="utf-8") as handle:
                codes += [(os.path.basename(path), c) for c in re.findall(r"```python\n(.*?)```", handle.read(), re.S)]
        folder = os.path.join(PROJECT, "examples")
        for name in sorted(os.listdir(folder)):
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    codes.append((name, handle.read()))
        self.assertGreater(len(codes), 8)
        for where, code in codes:
            tree = ast.parse(code)
            keys = {id(n.slice) for n in ast.walk(tree) if isinstance(n, ast.Subscript)}     # f["off"] is a key
            for node in ast.walk(tree):
                if id(node) in keys:
                    continue
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in words:
                    self.fail(f"{where}: the text {node.value!r} — compare with the constant")


# ── page options · reading with a line · page.rows() ───────────────────────────────────────────────────────────
class PagesCase(Case):
    """Two pages — URL (alias "Notices") · URL2 (alias "Events")."""

    def setUp(self) -> None:
        super().setUp()
        self.server.pages[handle_of(URL)]["alias"] = "Notices"
        self.other = self.server.put(URL2, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", alias="Events")

    def page_id(self, url: str) -> str:
        return self.server.pages[handle_of(url)]["page_id"]


class T30MapByPage(PagesCase):

    def test_T30_page_id_and_alias(self) -> None:
        kit = self.kit()
        for given in (self.page_id(URL2), "Events"):
            with self.subTest(given):
                page = kit.read(html_v1(), "https://elsewhere.example/x", map=given)
                self.assertEqual((page.map_id, page.page_id), (self.other["meta"]["id"], self.page_id(URL2)))
                self.assertEqual(kit.map(given)["meta"]["id"], self.other["meta"]["id"])
                self.assertEqual(kit.page(given).url, URL2)
        self.assertEqual(kit.read(html_v1(), URL, map="No such alias").verdict, "no_map")
        (line,) = [m for m in kit.maps(group="default") if m.alias == "Notices"]
        self.assertEqual(kit.map(line)["meta"]["id"], self.human["meta"]["id"])


class T31Records(Case):

    def test_T31_records_is_a_method(self) -> None:
        page = self.kit().read(html_v1(), URL)
        rows = page.rows()
        self.assertEqual(rows, page.to_dict()["rows"], "the JSON keeps its rows")
        self.assertEqual(len(rows), 3)
        self.assertEqual(page.rows(unit="job_7f3a.list_0"), rows)
        self.assertEqual(page.rows(unit="nothing"), [])
        with self.assertRaises(TypeError):
            page.rows("job_7f3a.list_0")                               # type: ignore[misc]
        self.assertEqual(page.page_id, self.server.pages[handle_of(URL)]["page_id"])
        self.assertIsNone(self.kit().read(html_v1(), URL, map=map_v1()).page_id, "a map file — no page")
        self.assertIsNone(self.kit().read(html_v1(), "https://elsewhere.example/").page_id)


# ── page options that match no page ───────────────────────────────────────────────────────────────────────────────


class T35PageIdShape(PagesCase):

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
