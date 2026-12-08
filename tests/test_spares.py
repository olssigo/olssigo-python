"""`Olssigo.read` tries the current map, then the page's spare maps on the same HTML, then gives `stale` — without
the server: `maps()` loads the spares with the current maps, and a newer map comes in with the next `maps()`."""

from __future__ import annotations

import unittest
from unittest import mock

from fake_server import FakeServer, KEY, later, no_sleep
from gathered import gathered
from olssigo import Olssigo, errors, settings
from world import URL, html_v1, html_v2, map_v1, map_v2


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.store = __import__("olssigo").MemoryCache()      # one cache shared by "processes" of a test
        no_sleep(self)
        self.events: list = []

    def kit(self, **kw) -> Olssigo:
        """One Olssigo with the maps loaded (`maps()` — what a script does first)."""
        kit = gathered(Olssigo(KEY, base_url=self.server.url, cache=self.store, **kw), self.events)
        kit.maps()
        return kit

    def kinds(self) -> list:
        return [e.kind for e in self.events]


class K07SpareFits(Case):

    def test_K07_a_spare_that_fits_reads_the_page(self) -> None:
        spare = self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")      # the B layout's map
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")              # current: A layout
        kit = self.kit()
        self.server.clear()
        res = kit.read(html_v2(), URL)
        self.assertEqual(res.verdict, "ok")
        self.assertEqual((res.map_id, res.map_role), (spare["meta"]["id"], "spare"))
        self.assertIn("spare_used", self.kinds())
        self.assertEqual(self.server.seen(), [], "the spare came with maps() — reading asks nothing")
        rows = res.lists[0].boxes[0].rows
        self.assertEqual(len(rows), 3)

    def test_K07_the_current_map_is_used_when_it_fits(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        current = self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        self.server.clear()
        res = kit.read(html_v1(), URL)
        self.assertEqual((res.map_id, res.map_role), (current["meta"]["id"], "current"))
        self.assertEqual(self.server.seen(), [], "a fitting current map asks nothing")
        self.assertNotIn("spare_used", self.kinds())

    def test_K07_maps_loads_the_spares_with_the_current_map(self) -> None:
        spare = self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        current = self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        self.assertEqual(self.server.bodies_fetched(), [], "no file alone")
        jobs = [current["meta"]["cause"]["job_id"], spare["meta"]["cause"]["job_id"]]
        self.assertEqual(self.server.batches(), [jobs], "the current map and its spare, in one batch")
        the_map = kit._maps.locate(URL)[0]
        self.assertEqual(len(the_map.spares), 1)
        self.assertEqual(set(the_map.spares[0]), {"job_id", "map_id", "extracted_at"})

    def test_K07_the_spare_is_cached_by_its_id(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        self.kit().read(html_v2(), URL)
        self.server.clear()
        self.kit().read(html_v2(), URL)                        # another process, the same cache
        self.assertEqual(self.server.seen(), [], "the list and the spare file came from the cache")


class K08Choosing(Case):

    def test_K08_the_newest_fitting_spare(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        newer = self.server.put(URL, body=map_v2(), extracted_at="2026-11-02T00:00:00Z")
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-03T00:00:00Z")
        res = self.kit().read(html_v2(), URL)
        self.assertEqual(res.map_id, newer["meta"]["id"])

    def test_K08_a_degraded_spare_is_not_used(self) -> None:
        fits = self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        self.server.put(URL, body=map_v2(record_count=20), extracted_at="2026-11-02T00:00:00Z")   # reads, but degraded
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-03T00:00:00Z")
        res = self.kit().read(html_v2(), URL)
        self.assertEqual(res.map_id, fits["meta"]["id"])
        self.assertEqual(res.verdict, "ok")

    def test_K08_a_spare_whose_file_is_gone_is_skipped(self) -> None:
        fits = self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        gone = self.server.put(URL, body=map_v2(), extracted_at="2026-11-02T00:00:00Z")
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-03T00:00:00Z")
        self.server.drop_file(gone["meta"]["cause"]["job_id"])        # gone between the list and the batch
        kit = self.kit()
        self.assertEqual([s["map_id"] for s in kit._maps.locate(URL)[0].spares], [fits["meta"]["id"]],
                         "a spare the batch called missing leaves the line")
        res = kit.read(html_v2(), URL)
        self.assertEqual(res.map_id, fits["meta"]["id"])


class K09NewerMap(Case):

    def test_K09_a_newer_map_comes_with_the_next_maps(self) -> None:
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        kit = self.kit()
        newer = self.server.put(URL, body=map_v2(), extracted_at="2026-11-05T00:00:00Z")   # someone rescanned
        self.server.clear()
        self.assertEqual(kit.read(html_v2(), URL).verdict, "stale", "a read does not ask for a newer map")
        self.assertEqual(self.server.seen(), [])
        later(self, settings.SYNC_INTERVAL_SECONDS + 1)
        refreshed = [e for e in kit.maps().events if e.kind == "map_refreshed"]
        self.assertEqual([e.data["map_id"] for e in refreshed], [newer["meta"]["id"]])
        res = kit.read(html_v2(), URL)
        self.assertEqual((res.map_id, res.map_role), (newer["meta"]["id"], "current"))
        self.assertNotIn("spare_used", self.kinds())

    def test_K09_nothing_fits_then_map_stale(self) -> None:
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        kit = self.kit()
        self.server.clear()
        res = kit.read(html_v2(), URL)
        self.assertEqual((res.verdict, res.map_role), ("stale", "current"))
        self.assertIn("stale", self.kinds())
        self.assertEqual(self.server.seen(), [], "stale asks nothing — what next is the script's call")

    def test_K09_raise_on_stale_gives_map_stale(self) -> None:
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        with self.assertRaises(errors.MapStale) as caught:
            self.kit(raise_on=("stale",)).read(html_v2(), URL)
        self.assertEqual(caught.exception.result.map_role, "current")

    def test_K09_not_stale_means_no_spare(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        self.server.clear()
        self.assertEqual(kit.read("<html><body>gone</body></html>", URL, status=404).verdict, "gone")
        self.assertEqual(self.server.seen(), [], "a vanished page is not a map problem — nothing to ask")
        self.assertNotIn("spare_used", self.kinds())


class K10Remember(Case):

    def test_K10_the_last_fitting_map_is_tried_first(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        kit.read(html_v2(), URL)
        import olssigo.reader
        with mock.patch("olssigo.reader.read", wraps=olssigo.reader.read) as reads:
            res = kit.read(html_v2(), URL)
        self.assertEqual(res.map_role, "spare")
        self.assertEqual(reads.call_count, 1, "the spare that fit last time is read first")

    def test_K10_a_new_olssigo_starts_from_the_current_map(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        self.kit().read(html_v2(), URL)
        second = self.kit()
        import olssigo.reader
        with mock.patch("olssigo.reader.read", wraps=olssigo.reader.read) as reads:
            second.read(html_v2(), URL)
        self.assertEqual(reads.call_count, 2, "memory is per process — current first, then the spare")

    def test_K10_when_the_remembered_map_stops_fitting_the_current_is_back(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        current = self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        kit = self.kit()
        kit.read(html_v2(), URL)                                     # B → spare remembered
        res = kit.read(html_v1(), URL)                               # A again
        self.assertEqual((res.map_id, res.map_role), (current["meta"]["id"], "current"))


if __name__ == "__main__":
    unittest.main()
