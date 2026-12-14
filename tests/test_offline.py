"""Reads without the server: `read` · `hints` · `scan` · `map` · `capture_script` work from what `group()` loaded
(in this process, else in the cache folder). `maps()` takes the whole page list, the map files of the groups asked for
in batches, and waits the interval the server gives — kept in the cache folder for every process.

    KT-01  a loaded kit reads (ok · stale · a spare · the remembered spare · stale as it is) with no request
    KT-02  another process reads from the cache folder · nothing cached is `no_map` · a listed page not loaded is
           `map_not_loaded`
    KT-03  `maps(group=…)` downloads only that group's current and spare files
    KT-04  within the interval nothing is asked — by this process or another on the same folder
    KT-05  the server's `sync_after_seconds`, else `settings.SYNC_INTERVAL_SECONDS` — give or take `SYNC_JITTER` of it
    KT-06  429: at the start with a kit → `throttled`, no wait · in the middle → wait and go on · first run, too long →
           `ServerUnavailable` · the next sync after a 429 is spread later, never sooner (the event says the server's
           wait)
    KT-07  a new current map → `map_refreshed` in `maps().events`, and the next read uses it
    KT-08  a batch's `rest` goes next · `missing` leaves the list · a file with another id moves the line to it
    KT-09  the cache cleanup — old files go after `CACHE_KEEP_SECONDS`, files lines point at stay, a user's store too
    KT-10  the snapshot's indexes find what scanning every line finds
    KT-11  threads read while `maps()` swaps snapshots · 200 reads in asyncio ask nothing
    KT-12  an `Olssigo` passes to other processes and reads there with no request · a transport that cannot be pickled
    KT-13  after `adopt` · `revert` the next read uses the new (old) map without `maps()`
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import glob
import json
import os
import pickle
import shutil
import tempfile
import threading
import unittest
from typing import Any, Dict, List
from unittest import mock

from fake_server import FakeServer, KEY, handle_of, later, no_sleep, past, waited_out
from gathered import gathered
from olssigo import MemoryCache, Olssigo as Connection, Page, errors, page_key, settings
from legacy import Kit as Olssigo
import olssigo.maps
from olssigo.maps import _after, _Kit
from world import URL, captured, html_v1, html_v2, map_v1, map_v2

URL2 = "https://board.example/notice"
CITY = "https://city.example/news"


def boom(method, url, headers, body, timeout):
    raise AssertionError(f"the server was asked: {method} {url}")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.sleep = no_sleep(self)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.events: List[Any] = []

    def kit(self, **kw: Any) -> Olssigo:
        kw.setdefault("cache", self.folder)
        return gathered(Olssigo(KEY, base_url=self.server.url, **kw), self.events)

    def kinds(self) -> List[str]:
        return [e.kind for e in self.events]

    def paths(self) -> List[str]:
        return [r.path for r in self.server.seen()]

    def groups(self) -> Dict[str, Any]:
        """Board pages in grp_a, the city page in grp_b — each with a spare."""
        self.server.add_group("grp_a", "A")
        self.server.add_group("grp_b", "B")
        made = {}
        for url, group in ((URL, "grp_a"), (URL2, "grp_a"), (CITY, "grp_b")):
            spare = self.server.put(url, body=map_v2(), extracted_at="2026-11-01T00:00:00Z", group=group)
            current = self.server.put(url, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", group=group)
            made[url] = (current, spare)
        return made


class KT01LoadedKit(Case):

    def test_KT01_reads_ask_nothing(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")      # a spare for the v2 layout
        current = self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        kit.maps(group="default")
        kit._wire._transport = boom
        self.assertEqual(kit.read(html_v1(), URL).verdict, "ok")
        spare = kit.read(html_v2(), URL)
        self.assertEqual((spare.verdict, spare.map_role), ("ok", "spare"))
        again = kit.read(html_v2(), URL)                                           # the spare remembered
        self.assertEqual(again.map_role, "spare")
        self.assertEqual(kit.read(html_v2(), URL, spares=False).verdict, "stale")
        self.assertEqual(kit.read("<html><body>nothing</body></html>", URL).verdict, "stale", "stale as it is")
        self.assertIsNotNone(kit.fetch_plan(URL))
        self.assertIsNotNone(kit.schema(URL))
        self.assertEqual(kit.map(URL)["meta"]["id"], current["meta"]["id"])
        self.assertEqual(len(kit.spare_maps(URL)), 1)
        self.assertIsNotNone(kit.capture_script(URL))
        self.assertEqual(kit.page(URL).id, self.server.pages[handle_of(URL)]["page_id"])


class KT02CacheFolder(Case):

    def test_KT02_another_process_reads_the_folder(self) -> None:
        current = self.server.put(URL, body=map_v1())
        self.kit().maps(group="default")
        self.server.clear()
        other = self.kit()                                    # another process: loads from the folder, asks nothing
        other._wire._transport = boom
        other.maps(group="default")
        self.assertEqual(other.read(html_v1(), URL).map_id, current["meta"]["id"])

    def test_KT02_nothing_cached(self) -> None:
        self.server.put(URL, body=map_v1())
        kit = self.kit()
        page = kit.read(html_v1(), URL)
        self.assertEqual((page.verdict, [e.kind for e in page.events]), ("no_map", []), "not even listed")
        self.assertEqual(self.paths(), [])

    def test_KT02_a_group_not_loaded(self) -> None:
        self.groups()
        self.kit().maps(group="grp_a")
        self.server.clear()
        other = self.kit()
        other._wire._transport = boom
        other.maps(group="grp_a")
        self.assertEqual(other.read(html_v1(), URL).verdict, "ok", "grp_a from the folder")
        page = other.read(html_v1(), CITY)
        self.assertEqual((page.verdict, [e.kind for e in page.events]), ("no_map", []), "grp_b has no line")
        self.assertEqual(self.paths(), [])


class KT03OneGroup(Case):

    def test_KT03_only_that_groups_files(self) -> None:
        made = self.groups()
        kit = self.kit()
        kit.maps(group="grp_a")
        jobs = lambda *urls: sorted(b["meta"]["cause"]["job_id"] for u in urls for b in made[u])  # noqa: E731
        self.assertEqual([sorted(b) for b in self.server.batches()], [jobs(URL, URL2)], "grp_a's current and spares")
        self.assertEqual(kit.read(html_v1(), CITY).verdict, "no_map")
        self.server.clear()
        kit.maps(group="grp_b")
        self.assertEqual(self.paths(), ["/v1/sdk/sync", "/v1/sdk/maps/batch"], "grp_b's list, then its files")
        self.assertEqual([sorted(b) for b in self.server.batches()], [jobs(CITY)])
        self.assertEqual(kit.read(html_v1(), CITY).verdict, "ok")


class KT04Interval(Case):

    def test_KT04_within_the_interval_nothing_is_asked(self) -> None:
        self.server.put(URL, body=map_v1())
        self.kit().maps(group="default")
        self.server.clear()
        self.kit().maps(group="default")                                     # another process on the same folder
        kit = self.kit()
        kit.maps(group="default")
        kit.maps(group="default")
        self.assertEqual(self.paths(), [])
        later(self, past())
        self.kit().maps(group="default")
        self.assertEqual(self.paths(), ["/v1/sdk/sync"])


class KT05ServerInterval(Case):

    def test_KT05_the_servers_interval(self) -> None:
        self.server.put(URL, body=map_v1())
        self.server.sync_after = 900
        self.kit().maps(group="default")
        self.server.clear()
        later(self, 600)
        self.kit().maps(group="default")
        self.assertEqual(self.paths(), [], "900 seconds from the server — not 300")
        later(self, past(900))
        self.kit().maps(group="default")
        self.assertEqual(self.paths(), ["/v1/sdk/sync"])

    def test_KT05_without_it_the_settings(self) -> None:
        self.server.put(URL, body=map_v1())
        self.server.sync_after = None
        with mock.patch.object(settings, "SYNC_INTERVAL_SECONDS", 50.0):
            self.kit().maps(group="default")
            self.server.clear()
            later(self, 40)
            self.kit().maps(group="default")
            self.assertEqual(self.paths(), [])
            later(self, past(50.0))
            self.kit().maps(group="default")
        self.assertEqual(self.paths(), ["/v1/sdk/sync"])

    def test_KT05_spread(self) -> None:
        """Clients that synced at the same moment do not stay in step: the wait is spread both ways, with the server's
        interval and without it."""
        for answer, interval in (({"sync_after_seconds": 900}, 900.0), ({}, settings.SYNC_INTERVAL_SECONDS)):
            with self.subTest(interval=interval):
                least, most = interval * (1 - settings.SYNC_JITTER), interval * (1 + settings.SYNC_JITTER)
                with mock.patch("olssigo.wire._draw", min):
                    self.assertEqual(_after(answer), least)
                with mock.patch("olssigo.wire._draw", max):
                    self.assertEqual(_after(answer), most)
                for _ in range(20):
                    self.assertTrue(least <= _after(answer) <= most)


class KT06TooManyRequests(Case):

    def test_KT06_at_the_start_with_a_kit(self) -> None:
        current = self.server.put(URL, body=map_v1())
        self.kit().maps(group="default")
        throttled = past()
        later(self, throttled)
        self.server.fail(429, path="/v1/sdk/sync", exact=True, headers={"Retry-After": "45"})
        kit = self.kit()
        lines = kit.maps(group="default")
        self.assertEqual([m.map_id for m in lines], [current["meta"]["id"]], "the kit already loaded")
        (event,) = [e for e in lines.events if e.kind == "throttled"]
        self.assertEqual(event.data["retry_after"], 45.0)
        self.sleep.assert_not_called()
        self.server.clear()
        later(self, throttled + 44)
        self.kit().maps(group="default")
        self.assertEqual(self.paths(), [], "Retry-After is kept in the folder")
        later(self, throttled + 45 * (1 + settings.RETRY_JITTER) + 1)
        self.kit().maps(group="default")
        self.assertEqual(self.paths(), ["/v1/sdk/sync"])

    def test_KT06_in_the_middle_it_waits(self) -> None:
        self.server.page_size = 2
        made = {self.server.put(f"https://a.example/p{i}")["meta"]["id"] for i in range(5)}
        original, asked = self.server.answer, []

        def answer(path, query, headers, **kw):
            if path == "/v1/sdk/sync":
                asked.append(query.get("since"))
                if len(asked) == 2:                       # the second page of the first list
                    return 429, {"Retry-After": "7"}, {"code": "rate_limited"}
            return original(path, query, headers, **kw)
        self.server.answer = answer  # type: ignore[method-assign]
        self.assertEqual({m.map_id for m in self.kit().maps(group="default")}, made)
        self.assertTrue(waited_out(self.sleep, 7.0), self.sleep.call_args_list)
        self.assertEqual(asked[1], asked[2], "the same page again")

    def throttled(self, start: float, draw: Any) -> Any:
        """(now, the next sync's time, the `throttled` event) for a 429 with `Retry-After: 45` on a kit loaded at
        `start` — the random draw pinned to `draw` (`min` · `max`), or as it is (None)."""
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        later(self, start)
        self.kit(cache=folder).maps(group="default")
        later(self, start + past())
        now = olssigo.maps.time()
        self.server.fail(429, path="/v1/sdk/sync", exact=True, headers={"Retry-After": "45"})
        with mock.patch("olssigo.wire._draw", draw) if draw else contextlib.nullcontext():
            lines = self.kit(cache=folder).maps(group="default")
        (event,) = [e for e in lines.events if e.kind == "throttled"]
        (state,) = glob.glob(os.path.join(folder, "**", "sync*"), recursive=True)
        with open(state, encoding="utf-8") as f:
            return now, json.load(f)["sync_after"], event

    def test_KT06_the_next_sync_never_sooner(self) -> None:
        self.server.put(URL, body=map_v1())
        most = 45 * (1 + settings.RETRY_JITTER)
        for i, (draw, low, high) in enumerate(((min, 45, 45), (max, most, most), (None, 45, most))):
            with self.subTest(draw=draw):
                now, after, event = self.throttled(10 * i * past(), draw)
                self.assertTrue(now + low <= after <= now + high, (now, after))
                self.assertEqual(event.data["retry_after"], 45.0, "the server's wait")

    def test_KT06_first_run_and_too_long(self) -> None:
        self.server.put(URL, body=map_v1())
        self.server.fail(429, path="/v1/sdk/sync", exact=True, headers={"Retry-After": "86400"})
        with self.assertRaises(errors.ServerUnavailable):
            self.kit().maps(group="default")
        self.sleep.assert_not_called()


class KT07Refreshed(Case):

    def test_KT07_a_new_current_map(self) -> None:
        old = self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        kit = self.kit()
        self.assertEqual([e.kind for e in kit.maps(group="default").events], [])
        newer = self.server.put(URL, body=map_v2(), extracted_at="2026-11-05T00:00:00Z")
        later(self, past())
        (event,) = kit.maps(group="default").events
        self.assertEqual((event.kind, event.data), ("map_refreshed", {"previous_map_id": old["meta"]["id"],
                                                                      "map_id": newer["meta"]["id"]}))
        self.assertEqual(event.page_id, self.server.pages[handle_of(URL)]["page_id"])
        self.assertEqual(kit.read(html_v2(), URL).map_id, newer["meta"]["id"])


class KT08Batches(Case):

    def test_KT08_rest_missing_and_another_id(self) -> None:
        bodies = [self.server.put(f"https://a.example/p{i}", body=map_v1(), extracted_at=f"2026-11-0{i + 1}T00:00:00Z")
                  for i in range(4)]
        size = len(json.dumps(bodies[0], separators=(",", ":")).encode("utf-8"))
        self.server.batch_bytes_max = int(size * 1.5)                  # one file an answer
        self.server.drop_file(bodies[0]["meta"]["cause"]["job_id"])    # gone between the list and the batch
        edited = self.server.edit_silently("a.example/p1")             # edited — the list does not know yet
        with mock.patch.object(settings, "BATCH_MAPS_MAX", 2):
            lines = self.kit().maps(group="default")
        self.assertEqual([len(b) for b in self.server.batches()], [2, 2, 2],
                         "two asked, one carried — the rest goes first in the next request")
        self.assertEqual(self.server.batches()[1][0], self.server.batches()[0][1])
        by_url = {m.url: m.map_id for m in lines}
        self.assertNotIn("https://a.example/p0", by_url, "a missing job leaves the list")
        self.assertEqual(by_url["https://a.example/p1"], edited["meta"]["id"], "the line follows the file")


class KT09Cleanup(Case):

    def files(self) -> List[str]:
        return sorted(n[:-5] for n in os.listdir(os.path.join(self.folder, "maps")))

    def test_KT09_old_files_go_after_the_wait(self) -> None:
        spare = self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        first = self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        kit.maps(group="default")
        edited = self.server.edit(URL[len("https://"):])
        later(self, past())
        kit.maps(group="default")
        self.assertIn(first["meta"]["id"], self.files(), "written less than CACHE_KEEP_SECONDS ago — kept")
        later(self, settings.CACHE_KEEP_SECONDS + 2 * settings.SYNC_INTERVAL_SECONDS)
        kit.maps(group="default")
        self.assertEqual(self.files(), sorted([spare["meta"]["id"], edited["meta"]["id"]]),
                         "the old file went; the current and the spare stay")

    def test_KT09_a_users_store(self) -> None:
        store = _ThreeMethods()
        self.server.put(URL, body=map_v1())
        kit = self.kit(cache=store)
        kit.maps(group="default")
        old = kit.map(URL)["meta"]["id"]
        self.server.edit(URL[len("https://"):])
        later(self, settings.SYNC_INTERVAL_SECONDS + settings.CACHE_KEEP_SECONDS + 1)
        kit.maps(group="default")
        self.assertIn(("delete", f"maps/{old}"), store.calls)
        self.assertNotIn(f"maps/{old}", store.data)


class _ThreeMethods:
    def __init__(self) -> None:
        self.data: Dict[str, str] = {}
        self.calls: List[Any] = []

    def get(self, name):
        return json.loads(self.data[name]) if name in self.data else None

    def put(self, name, value):
        self.data[name] = json.dumps(value)

    def delete(self, name):
        self.calls.append(("delete", name))
        self.data.pop(name, None)


class KT10Indexes(unittest.TestCase):

    def test_KT10_the_same_as_scanning_every_line(self) -> None:
        def line(i, url, key, alias=None, at="2026-11-01T00:00:00Z"):
            return {"page_id": f"pg_{i:032x}", "page_key": key, "url": url, "alias": alias, "group_id": "g",
                    "map": {"job_id": f"job{i}", "map_id": f"map{i}", "extracted_at": at}, "spares": []}
        pages = [line(1, "https://board.example/bbs/board.php?code=notice", "board.example/bbs/board.php#notice2x4m7q",
                      "Notices"),
                 line(2, "https://board.example/bbs/board.php?code=free", "board.example/bbs/board.php#freebrd5k3qz",
                      "Free", "2026-11-03T00:00:00Z"),
                 line(3, "https://www.shop.example/list", "shop.example/list#aaaaaaaaaaaa", "Notices"),
                 line(4, "http://localhost:8703/bbs", "localhost:8703/bbs#bbbbbbbbbbbb"),
                 line(5, "https://old.example/a?b=1", "old.example/a?b=1"),
                 line(6, "https://shop.example/list?x=1", "shop.example/list#cccccccccccc", None,
                      "2026-11-03T00:00:00Z")]
        kit = _Kit({"pages": {p["page_key"]: p for p in pages}, "groups": None})
        everyone = [{"key": p["page_key"], "url": p["url"], "extracted_at": p["map"]["extracted_at"], "line": p}
                    for p in pages]
        for url in ("https://board.example/bbs/board.php?code=notice&page=2", "https://board.example/bbs/board.php",
                    "https://board.example/bbs/board.php?code=qna", "https://shop.example/list",
                    "https://www.shop.example/list?x=1&y=2", "http://localhost:8703/bbs?a=1", "http://localhost/bbs",
                    "https://old.example/a?b=1&c=2", "https://old.example/a", "https://nowhere.example/", "nope"):
            with self.subTest(url):
                want = page_key.find(url, everyone)
                got = page_key.find(url, kit.by_base.get(page_key.page_base(url) or "", []))
                self.assertEqual((got.page and got.page["key"], [p["key"] for p in got.candidates]),
                                 (want.page and want.page["key"], [p["key"] for p in want.candidates]))
        for p in pages:
            self.assertIs(kit.by_page[p["page_id"]], p)
            self.assertIs(kit.by_id[p["map"]["map_id"]], p)
            self.assertIs(kit.by_id[p["map"]["job_id"]], p)
        self.assertEqual(kit.by_alias["Notices"], [p for p in kit.lines if p.get("alias") == "Notices"])


class KT11Concurrency(Case):

    def test_KT11_threads_read_while_maps_swaps(self) -> None:
        self.server.put(URL, body=map_v1())
        kit = self.kit()
        kit.maps(group="default")
        ids = {kit.map(URL)["meta"]["id"]}
        stop, seen, failed = threading.Event(), [], []

        def reader() -> None:
            while not stop.is_set():
                try:
                    page = kit.read(html_v1(), URL)
                    seen.append((page.verdict, page.map_id))
                except Exception as err:  # noqa: BLE001 — collected and asserted below
                    failed.append(repr(err))
        threads = [threading.Thread(target=reader) for _ in range(16)]
        for t in threads:
            t.start()
        try:
            for round_ in range(5):
                ids.add(self.server.edit(URL[len("https://"):])["meta"]["id"])
                later(self, (round_ + 1) * (settings.SYNC_INTERVAL_SECONDS + 1))
                kit.maps(group="default")
        finally:
            stop.set()
            for t in threads:
                t.join()
        self.assertEqual(failed, [])
        self.assertTrue(seen)
        self.assertEqual({v for v, _ in seen}, {"ok"})
        self.assertLessEqual({m for _, m in seen}, ids, "each read used one whole map")

    def test_KT11_asyncio_two_hundred_pages(self) -> None:
        urls = [f"https://a.example/p{i}" for i in range(200)]
        for url in urls:
            self.server.put(url, body=map_v1())
        kit = self.kit()
        kit.maps(group="default")
        self.server.clear()

        async def everything():
            return await asyncio.gather(*(asyncio.to_thread(kit.read, html_v1(), url) for url in urls))
        pages = asyncio.run(everything())
        self.assertEqual({p.verdict for p in pages}, {"ok"})
        self.assertEqual(self.paths(), [])


def _read_there(page: Page, html: str, url: str):
    """Run in a worker process."""
    return page.read(html, url=url)


class KT12Processes(Case):

    def test_KT12_a_worker_reads_with_no_request(self) -> None:
        current = self.server.put(URL, body=map_v1())
        for cache in ({"cache": self.folder}, {"cache": MemoryCache()}):
            with self.subTest(cache=type(cache.get("cache")).__name__):
                pages = Connection(KEY, base_url=self.server.url, **cache).group("default")
                self.server.clear()
                with concurrent.futures.ProcessPoolExecutor(max_workers=2) as pool:
                    got = list(pool.map(_read_there, [pages[0]] * 4, [html_v1()] * 4, [URL] * 4))
                self.assertEqual({(r.verdict, r.map_id) for r in got}, {("ok", current["meta"]["id"])})
                self.assertEqual(self.paths(), [], "a worker asked the server")

    def test_KT12_the_results_pass_too(self) -> None:
        self.server.put(URL, body=map_v1(), alias="Notices")
        pages = Connection(KEY, base_url=self.server.url, cache=self.folder).group("default")
        reading = pages[0].read(html_v1(), url=URL)
        self.assertEqual(pickle.loads(pickle.dumps(reading)).to_dict(), reading.to_dict())
        back = pickle.loads(pickle.dumps(pages))
        self.assertEqual([(p.id, p.name, p.map_id) for p in back], [(p.id, p.name, p.map_id) for p in pages])
        self.server.clear()
        self.assertEqual(back[0].read(html_v1(), url=URL).verdict, "ok")
        self.assertEqual(self.paths(), [])

    def test_KT12_a_transport_that_cannot_be_pickled(self) -> None:
        kit = Olssigo(KEY, base_url=self.server.url, transport=lambda *a: (200, {}, b"{}"))
        with self.assertRaises(TypeError) as caught:
            pickle.dumps(kit)
        self.assertIn("transport", str(caught.exception))


class KT13AdoptRevert(Case):

    def test_KT13_the_next_read_uses_it(self) -> None:
        human = self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        self.server.rescan_builder = lambda body, current: map_v2()
        kit = self.kit()
        kit.maps(group="default")
        ready = kit.rebuild(captured(html_v2()))
        self.assertEqual(ready.status, "ready")
        adopted = kit.adopt(ready)
        self.server.clear()
        page = kit.read(html_v2(), URL)
        self.assertEqual((page.verdict, page.map_id), ("ok", adopted.map_id))
        other = self.kit()
        other.maps(group="default")
        self.assertEqual(other.read(html_v2(), URL).map_id, adopted.map_id, "another process, the same folder")
        kit.revert(URL)
        self.assertNotIn("/v1/sdk/sync", self.paths(), "no maps() in between")
        self.assertEqual(kit.read(html_v1(), URL).map_id, human["meta"]["id"])


if __name__ == "__main__":
    unittest.main()
