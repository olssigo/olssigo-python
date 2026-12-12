"""The server side of `Olssigo` against a fake server — the page list (`maps()`) and its deltas, groups, the map a read
finds by address, map files, errors and the cache."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

import olssigo
from olssigo import Olssigo, settings
from olssigo.events import Event
from olssigo.errors import KeyRejected, ServerUnavailable
from fake_server import DEFAULT_GROUP, FakeServer, KEY, handle_of, later, past, no_sleep, waited_out
from gathered import gathered

#: Any page — the fake server's plain maps extract nothing; these tests look at which map read it.
HTML = "<!doctype html><html><body><p>a page</p></body></html>"


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = folder.name
        self.sleep = no_sleep(self)
        self.warnings: list = []

    def kit(self, **kwargs) -> Olssigo:
        """An Olssigo on a disk cache — a second one on the same folder is another process."""
        kwargs.setdefault("cache", self.cache)
        return gathered(Olssigo(kwargs.pop("api_key", KEY), base_url=self.server.url, **kwargs),
                        self.warnings)

    def ids(self, lines) -> set:
        return {ln.map_id for ln in lines}

    def lists(self) -> list:
        return [r for r in self.server.seen() if r.path == "/v1/sdk/sync"]


class TheList(Case):

    def test_first_list_gives_one_line_per_page_and_every_current_file(self) -> None:
        a = self.server.put("https://board.example.kr/bbs/list.php?bbsNo=97", alias="Notices")
        b = self.server.put("https://board.example.kr/bbs/list.php?bbsNo=42")
        lines = self.kit().maps(group="default")
        self.assertEqual(self.ids(lines), {a["meta"]["id"], b["meta"]["id"]})
        got = {ln.map_id: ln for ln in lines}[a["meta"]["id"]]
        self.assertEqual((got.url, got.page_key), ("https://board.example.kr/bbs/list.php?bbsNo=97",
                                                   handle_of("https://board.example.kr/bbs/list.php?bbsNo=97")))
        self.assertEqual(got.alias, "Notices")
        self.assertEqual(got.job_id, a["meta"]["cause"]["job_id"])
        self.assertEqual(got.group, DEFAULT_GROUP, "the group the page lives in")
        self.assertEqual(json.loads(json.dumps(got.to_dict()))["map_id"], a["meta"]["id"])
        self.assertEqual(self.server.batches(), [[a["meta"]["cause"]["job_id"], b["meta"]["cause"]["job_id"]]],
                         "the current map files came in one batch")
        self.assertEqual(self.server.bodies_fetched(), [])
        self.assertEqual(self.warnings, [])

    def test_every_request_says_sdk_and_its_version_and_nothing_else(self) -> None:
        self.server.put("https://a.example/list")
        self.kit().maps(group="default")
        allowed = {"host", "accept-encoding", "authorization", "x-olssigo-client", "user-agent", "accept", "connection",
                   "content-type", "content-encoding", "content-length", "x-olssigo-map-max"}
        self.assertEqual([r.path for r in self.server.seen()], ["/v1/sdk/sync", "/v1/sdk/maps/batch"])
        for request in self.server.seen():
            with self.subTest(request):
                self.assertEqual(request.headers["X-Olssigo-Client"], f"sdk/{olssigo.__version__}")
                self.assertEqual(request.headers["Authorization"], f"Bearer {KEY}")
                self.assertEqual(request.headers["X-Olssigo-Map-Max"], str(settings.MAP_VERSION_MAX))
                self.assertLessEqual({h.lower() for h in request.headers}, allowed)
                self.assertNotIn("Python", request.headers.get("User-Agent", ""))

    def test_pages_of_the_list_are_followed(self) -> None:
        self.server.page_size = 2
        made = {self.server.put(f"https://a.example/p{i}")["meta"]["id"] for i in range(5)}
        self.assertEqual(self.ids(self.kit().maps(group="default")), made)
        self.assertEqual(len(self.lists()), 3)

    def test_the_next_list_reads_only_the_changes(self) -> None:
        a = self.server.put("https://a.example/a", extracted_at="2026-11-01T00:00:00Z")
        b = self.server.put("https://a.example/b")
        self.server.put("https://a.example/c")
        kit = self.kit()
        kit.maps(group="default")
        self.server.clear()
        newer = self.server.put("https://a.example/a", extracted_at="2026-11-02T00:00:00Z")   # a new scan
        self.server.delete("a.example/b")                                                      # map: null
        edited = self.server.edit("a.example/c")                                               # an edit
        d = self.server.put("https://a.example/d")                                             # a new page
        later(self, past())
        lines = kit.maps(group="default")
        self.assertEqual(self.ids(lines), {newer["meta"]["id"], edited["meta"]["id"], d["meta"]["id"]})
        listed = self.lists()
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0].query["since"].startswith("after-"), "the second list is not a delta")
        self.assertNotIn("group", listed[0].query)
        self.assertNotIn(a["meta"]["id"], self.ids(lines))
        self.assertNotIn(b["meta"]["id"], self.ids(lines))

    def test_a_new_process_reads_the_cache_and_downloads_nothing_again(self) -> None:
        urls = [f"https://a.example/p{i}" for i in range(3)]
        for url in urls:
            self.server.put(url)
        first = self.kit()
        first.maps(group="default")
        seen = [first.read(HTML, url).map_id for url in urls]
        self.assertNotIn(None, seen)
        self.server.clear()
        again = self.kit()                                     # a new Olssigo on the same folder = a new process
        self.assertEqual([again.read(HTML, url).map_id for url in urls], seen, "read from the cache folder")
        again.maps(group="default")                                # within the interval: nothing missing, nothing asked
        self.assertEqual(self.server.seen(), [])

    def test_newest_extraction_first(self) -> None:
        old = self.server.put("https://a.example/old", extracted_at="2026-10-01T00:00:00Z")
        new = self.server.put("https://a.example/new", extracted_at="2026-11-01T00:00:00Z")
        self.assertEqual([ln.map_id for ln in self.kit().maps(group="default")], [new["meta"]["id"], old["meta"]["id"]])

    def test_a_cursor_the_server_no_longer_takes_starts_the_list_again(self) -> None:
        self.server.put("https://a.example/x")
        kit = self.kit()
        kit.maps(group="default")
        self.server.epoch += 1
        y = self.server.put("https://a.example/y")
        later(self, past())
        self.assertIn(y["meta"]["id"], self.ids(kit.maps(group="default")))

    def test_gzip_answers(self) -> None:
        self.server.gzip_bodies = True
        made = self.server.put("https://a.example/x")
        kit = self.kit()
        kit.maps(group="default")
        self.assertEqual(kit.read(HTML, "https://a.example/x").map_id, made["meta"]["id"])


class ManyMaps(Case):

    def test_a_first_list_of_500_pages(self) -> None:
        made = {self.server.put(f"https://a.example/p{i}")["meta"]["id"] for i in range(500)}
        self.assertEqual(self.ids(self.kit().maps(group="default")), made)
        self.assertEqual(len(set(self.server.batched)), 500, "every current file, once")
        self.assertEqual([len(b) for b in self.server.batches()], [settings.BATCH_MAPS_MAX] * 5)
        self.assertEqual(self.server.bodies_fetched(), [])
        self.assertEqual(len(self.lists()), 5)

    def test_downloads_are_paced(self) -> None:
        for i in range(5):
            self.server.put(f"https://a.example/p{i}")
        with mock.patch.object(settings, "BATCH_MAPS_MAX", 2):
            self.kit().maps(group="default")
        self.assertEqual(len(self.server.batches()), 3)
        waits = [c.args[0] for c in self.sleep.call_args_list]
        self.assertGreaterEqual(len(waits), 2, "batches went without a pause")
        self.assertTrue(all(0 < w <= settings.BODY_FETCH_INTERVAL_SECONDS for w in waits), waits)


class TooManyRequests(Case):

    def test_retry_after_is_waited_for(self) -> None:
        self.server.put("https://a.example/x")
        self.server.fail(429, path="/v1/sdk/sync", exact=True, headers={"Retry-After": "7"})
        self.assertEqual(len(self.kit().maps(group="default")), 1)
        self.assertTrue(waited_out(self.sleep, 7.0), self.sleep.call_args_list)

    def test_header_less_429s_mixed_in_still_finish(self) -> None:
        urls = [f"https://a.example/p{i}" for i in range(6)]
        made = {self.server.put(url)["meta"]["id"] for url in urls}
        self.server.fail(429, path="/v1/sdk/maps/batch", times=3)   # the gateway throttle sends no Retry-After
        with mock.patch.object(settings, "BODY_FETCH_INTERVAL_SECONDS", 0.0):
            kit = self.kit()
            kit.maps(group="default")
            self.assertEqual({kit.read(HTML, url).map_id for url in urls}, made)
        backoff = [c.args[0] for c in self.sleep.call_args_list]           # no pacing: every wait is a backoff
        base = [settings.RATE_LIMIT_BACKOFF_SECONDS * 2 ** i for i in range(3)]
        self.assertEqual(len(backoff), len(base), backoff)
        for wait, b in zip(backoff, base, strict=True):
            self.assertTrue(b * (1 - settings.RETRY_JITTER) <= wait <= b * (1 + settings.RETRY_JITTER),
                            f"no growing backoff: {backoff}")

    def test_429_that_does_not_stop_raises(self) -> None:
        self.server.put("https://a.example/x")
        self.server.fail(429, path="/v1/sdk/sync", exact=True, times=settings.RATE_LIMIT_RETRIES + 1)
        with self.assertRaises(ServerUnavailable):
            self.kit().maps(group="default")
        self.assertEqual(len(self.server.seen("/v1/sdk/sync")), settings.RATE_LIMIT_RETRIES + 1)

    def test_a_retry_after_too_long_is_not_slept_through(self) -> None:
        self.server.put("https://a.example/x")
        self.server.fail(429, path="/v1/sdk/sync", exact=True, headers={"Retry-After": "86400"})
        with self.assertRaises(ServerUnavailable):
            self.kit().maps(group="default")
        self.sleep.assert_not_called()


class Interrupted(Case):

    def test_calling_again_after_an_interruption_goes_on_where_it_stopped(self) -> None:
        self.server.page_size = 2
        made = {self.server.put(f"https://a.example/p{i}")["meta"]["id"] for i in range(5)}
        original = self.server.answer
        asked: list = []

        def answer(path, query, headers, **kw):                 # the second page of the list does not come
            if path == "/v1/sdk/sync":
                asked.append(dict(query))
                if 2 <= len(asked) <= 2 + settings.SERVER_RETRIES:     # and not when tried again
                    return 503, {}, {"code": "injected"}
            return original(path, query, headers, **kw)

        self.server.answer = answer  # type: ignore[method-assign]
        with self.assertRaises(ServerUnavailable):
            self.kit().maps(group="default")
        self.server.answer = original  # type: ignore[method-assign]
        self.server.clear()
        self.assertEqual(self.ids(self.kit().maps(group="default")), made)
        again = self.lists()
        self.assertEqual(len(again), 2, "the list started over")
        self.assertEqual(again[0].query.get("since"), asked[1].get("since"))
        self.assertEqual(self.warnings, [])


class Errors(Case):

    def test_key_rejected(self) -> None:
        self.server.put("https://a.example/x")
        with self.assertRaises(KeyRejected):
            self.kit(api_key="olg_wrong").maps(group="default")
        self.assertEqual(self.kit(api_key="olg_wrong").read(HTML, "https://a.example/x").verdict, "no_map",
                         "a read asks nothing — maps() is where the key is checked")

    def test_default_server(self) -> None:
        self.assertEqual(Olssigo(KEY).base_url, settings.API_URL)

    def test_account_being_deleted(self) -> None:
        self.server.fail(403, path="/v1/sdk/sync", exact=True)
        with self.assertRaises(KeyRejected):
            self.kit().maps(group="default")

    def test_server_down_without_a_cache(self) -> None:
        self.server.stop()
        with self.assertRaises(ServerUnavailable):
            self.kit().maps(group="default")
        self.assertEqual(self.kit().read(HTML, "https://a.example/x").verdict, "no_map", "a read asks nothing")

    def test_server_error_without_a_cache(self) -> None:
        self.server.fail(500, path="/v1/sdk/sync", exact=True, times=settings.SERVER_RETRIES + 1)
        with self.assertRaises(ServerUnavailable):
            self.kit().maps(group="default")

    def test_server_down_with_a_cache_answers_from_it(self) -> None:
        made = {self.server.put(f"https://a.example/p{i}")["meta"]["id"] for i in range(2)}
        self.kit().maps(group="default")
        self.server.stop()
        later(self, past())
        lines = self.kit().maps(group="default")
        self.assertEqual(self.ids(lines), made)
        self.assertEqual(len(self.warnings), 1)
        w = self.warnings[0]
        self.assertIsInstance(w, Event)
        self.assertEqual((w.kind, w.map_id, w.unit), ("cached_maps", None, None))
        self.assertTrue(w.reasons)

    def test_reading_goes_on_with_cached_maps(self) -> None:
        made = self.server.put("https://a.example/x")
        self.kit().maps(group="default")
        self.server.stop()
        later(self, past())
        kit = self.kit()                                         # another process: loads — no answer, the cache
        kit.maps(group="default")
        self.assertEqual(kit.read(HTML, "https://a.example/x").map_id, made["meta"]["id"])
        self.assertEqual([w.kind for w in self.warnings], ["cached_maps"])

    def test_without_a_handler_a_warning_is_a_log_line(self) -> None:
        self.server.put("https://a.example/x")
        Olssigo(KEY, base_url=self.server.url, cache=self.cache).maps(group="default")
        self.server.fail(502, path="/v1/sdk/sync", exact=True, times=settings.SERVER_RETRIES + 1)
        later(self, past())
        with self.assertLogs("olssigo", "WARNING") as logged:
            Olssigo(KEY, base_url=self.server.url, cache=self.cache).maps(group="default")
        self.assertEqual(len(logged.output), 1)
        self.assertIn("cached_maps", logged.output[0])

    def test_two_keys_do_not_share_a_list(self) -> None:
        self.server.put("https://a.example/x")
        self.kit().maps(group="default")
        self.server.key = "olg_other"
        self.server.delete("a.example/x")
        y = self.server.put("https://a.example/y")
        self.assertEqual([ln.map_id for ln in self.kit(api_key="olg_other").maps(group="default")], [y["meta"]["id"]])

    def test_cache_writes_leave_no_temporary_files(self) -> None:
        kit = self.kit()
        for i in range(3):
            self.server.put(f"https://a.example/p{i}")
        kit.maps(group="default")
        for i in range(3):
            self.assertIsNotNone(kit.read(HTML, f"https://a.example/p{i}").map_id)
        for base, _dirs, names in os.walk(self.cache):
            for name in names:
                with self.subTest(name):
                    self.assertFalse(name.startswith(".tmp-"))
                    with open(os.path.join(base, name), encoding="utf-8") as handle:
                        json.load(handle)

    def test_a_broken_cache_file_is_downloaded_again(self) -> None:
        made = self.server.put("https://a.example/x")
        self.kit().maps(group="default")
        with open(os.path.join(self.cache, "maps", f"{made['meta']['id']}.json"), "w", encoding="utf-8") as handle:
            handle.write('{"meta": ')
        self.server.clear()
        kit = self.kit()                                         # another process — the file is broken
        self.assertEqual(kit.read(HTML, "https://a.example/x").verdict, "no_map")
        self.assertIn("map_not_loaded", [w.kind for w in self.warnings])
        kit.maps(group="default")                                           # within the interval: only the missing file
        self.assertEqual(kit.read(HTML, "https://a.example/x").map_id, made["meta"]["id"])
        self.assertEqual(self.server.batches(), [[made["meta"]["cause"]["job_id"]]])
        self.assertEqual(self.lists(), [])


class FindByAddress(Case):
    """`read(html, url)` picks the map by the address (rule table `page-key.json`, R6)."""

    def setUp(self) -> None:
        super().setUp()
        self.index = self.server.put("https://forum.example.com/index.php", extracted_at="2026-11-20T00:00:00Z")
        self.notice = self.server.put("https://forum.example.com/index.php?mid=notice",
                                      extracted_at="2026-11-01T00:00:00Z")

    def test_the_most_specific_page(self) -> None:
        kit = self.kit()
        kit.maps(group="default")
        self.assertEqual(kit.read(HTML, "https://forum.example.com/index.php?mid=notice&page=2").map_id,
                         self.notice["meta"]["id"])
        self.assertEqual(kit.read(HTML, "https://www.forum.example.com/index.php?mid=free").map_id,
                         self.index["meta"]["id"])
        self.assertEqual(kit.read(HTML, "https://forum.example.com/board.php").verdict, "no_map")
        self.assertEqual(kit.read(HTML, "chrome://extensions").verdict, "no_map")

    def test_reads_ask_nothing(self) -> None:
        kit = self.kit()
        self.assertEqual(kit.read(HTML, "https://forum.example.com/index.php").verdict, "no_map", "nothing loaded")
        self.assertEqual(self.server.seen(), [])
        kit.maps(group="default")
        self.assertEqual(sorted(self.server.batched),
                         sorted([self.notice["meta"]["cause"]["job_id"], self.index["meta"]["cause"]["job_id"]]))
        self.server.clear()
        kit.read(HTML, "https://forum.example.com/index.php?mid=notice")
        kit.read(HTML, "https://forum.example.com/index.php")
        self.assertEqual(self.server.seen(), [])

    def test_a_fresh_list_is_not_asked_again(self) -> None:
        kit = self.kit()
        kit.maps(group="default")
        self.server.clear()
        kit.read(HTML, "https://forum.example.com/index.php")
        self.assertEqual(self.lists(), [])

    def test_maps_again_reads_the_changes_once(self) -> None:
        kit = self.kit()
        kit.maps(group="default")
        self.server.clear()
        fresh = self.server.put("https://forum.example.com/index.php?mid=qna")
        self.assertEqual(kit.read(HTML, "https://forum.example.com/index.php?mid=qna").map_id, self.index["meta"]["id"],
                         "a read does not ask for the list")
        later(self, past())
        kit.maps(group="default")
        found = kit.read(HTML, "https://forum.example.com/index.php?mid=qna")
        self.assertEqual(found.map_id, fresh["meta"]["id"])
        listed = self.lists()
        self.assertEqual(len(listed), 1)
        self.assertIn("since", listed[0].query)


class Groups(Case):
    """default ─ p1 (no relation row) · a ─ p2 · a/b ─ p3."""

    def setUp(self) -> None:
        super().setUp()
        self.server.add_group("grp_a", "A")
        self.server.add_group("grp_b", "B", parent_id="grp_a")
        self.p1 = self.server.put("https://g.example/p1")
        self.p2 = self.server.put("https://g.example/p2", group="grp_a")
        self.p3 = self.server.put("https://g.example/p3", group="grp_b")

    def ids_of(self, *bodies) -> set:
        return {b["meta"]["id"] for b in bodies}

    def test_each_group_loads_its_own_list(self) -> None:
        kit = self.kit()
        self.assertEqual(self.ids(kit.maps(group="grp_a")), self.ids_of(self.p2, self.p3))
        self.assertEqual(self.ids(kit.maps(group="default")), self.ids_of(self.p1))
        self.assertEqual(self.ids(kit.maps(group="grp_a")), self.ids_of(self.p2, self.p3))
        synced = [r.query for r in self.server.seen() if r.path == "/v1/sdk/sync"]
        self.assertEqual(synced, [{"group": "grp_a"}, {"group": "default"}],
                         "one list per group, then nothing within the interval")

    def test_each_line_says_its_group(self) -> None:
        got = {ln.url: ln.group for ln in self.kit().maps(group="grp_a")}
        self.assertEqual(got, {"https://g.example/p2": "grp_a", "https://g.example/p3": "grp_b"})

    def test_pages_moving_in_and_out(self) -> None:
        kit = self.kit()
        kit.maps(group="grp_a")
        self.server.clear()
        self.server.move("g.example/p1", "grp_b")          # came in
        self.server.move("g.example/p3", DEFAULT_GROUP)    # went out
        p2 = self.server.edit("g.example/p2")              # changed inside
        p4 = self.server.put("https://g.example/p4")       # a new page outside
        later(self, past())
        lines = kit.maps(group="grp_a")
        self.assertEqual(self.ids(lines), self.ids_of(self.p1, p2))
        self.assertNotIn(p4["meta"]["id"], self.ids(lines))
        self.assertEqual([r.path for r in self.server.seen()], ["/v1/sdk/sync", "/v1/sdk/maps/batch"])
        self.assertEqual(sorted(self.server.batches()[0]),
                         sorted([p2["meta"]["cause"]["job_id"], self.p1["meta"]["cause"]["job_id"]]),
                         "the edit's file and the page that came in — not the page outside")

    def test_a_moved_group_is_listed_again(self) -> None:
        kit = self.kit()
        self.assertEqual(self.ids(kit.maps(group="grp_a")), self.ids_of(self.p2, self.p3))
        self.server.reparent("grp_b", None)
        self.server.clear()
        later(self, past())
        self.assertEqual(self.ids(kit.maps(group="grp_a")), self.ids_of(self.p2))
        self.assertEqual(self.server.bodies_fetched(), [])

    def test_reading_a_page_of_another_group(self) -> None:
        kit = self.kit()
        kit.maps(group="grp_b")
        self.assertEqual(kit.read(HTML, "https://g.example/p3").map_id, self.p3["meta"]["id"])
        other = kit.read(HTML, "https://g.example/p2")
        self.assertEqual(other.verdict, "no_map", "only grp_b was loaded")
        self.assertEqual([e for e in other.events if e.kind == "map_not_loaded"], [])
        kit.maps(group="grp_a")
        self.assertEqual(kit.read(HTML, "https://g.example/p2").map_id, self.p2["meta"]["id"])

    def test_unknown_group(self) -> None:
        with self.assertRaises(ValueError):
            self.kit().maps(group="grp_nope")


class KeyStaysHome(unittest.TestCase):
    """A redirect is not followed — urllib would send the Authorization header to wherever it points."""

    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.elsewhere = FakeServer().start()

    def tearDown(self) -> None:
        self.server.stop()
        self.elsewhere.stop()

    def test_a_redirect_elsewhere_never_gets_the_key(self) -> None:
        self.server.fail(302, path="/v1/sdk/sync", headers={"Location": self.elsewhere.url + "/v1/sdk/sync"})
        with self.assertRaises(ServerUnavailable):
            Olssigo(KEY, base_url=self.server.url).maps(group="default")
        self.assertEqual(self.elsewhere.seen(""), [], "the other address got a request (with the key)")


class PacingAcrossThreads(unittest.TestCase):
    """Body downloads keep their gap even when several threads share one Olssigo."""

    def test_the_gap_holds(self) -> None:
        import threading
        import time
        from olssigo.client import _Wire
        wire = _Wire("http://unused.test", KEY)
        stamps = []
        lock = threading.Lock()

        def paced() -> None:
            wire._pace()
            with lock:
                stamps.append(time.monotonic())

        with mock.patch.object(settings, "BODY_FETCH_INTERVAL_SECONDS", 0.05):
            threads = [threading.Thread(target=paced) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        stamps.sort()
        gaps = [b - a for a, b in zip(stamps, stamps[1:], strict=False)]
        self.assertTrue(all(g >= 0.045 for g in gaps), gaps)


if __name__ == "__main__":
    unittest.main()
