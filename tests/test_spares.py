"""`Olssigo.read` tries the current map, then the page's spare maps on the same HTML, then gives `stale` — without
the server: `maps()` loads the spares with the current maps, and a newer map comes in with the next `maps()`."""

from __future__ import annotations

import threading
import unittest
from typing import Any, Dict, List
from unittest import mock

from fake_server import FakeServer, KEY, later, no_sleep
from gathered import gathered
from olssigo import Olssigo, PageOptions, Verdict, errors, settings
from test_units import MAIN, SELLER, SIDE, URL as SHOP, shop_html, shop_map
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
        kit.maps(group="default")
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
        refreshed = [e for e in kit.maps(group="default").events if e.kind == "map_refreshed"]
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



class K11ReadSomeUnits(Case):
    """`read(units=…)` with loaded maps: a spare is used only when it has every chosen unit, `PageOptions.units`
    gives the page's choice, and the map cut to the chosen units is made once and never mixed up."""

    def put_shop(self, body: Dict[str, Any], day: int, **kw: Any) -> Dict[str, Any]:
        return self.server.put(SHOP, body=body, extracted_at=f"2026-11-{day:02d}T00:00:00Z", **kw)

    @staticmethod
    def broken_main() -> Dict[str, Any]:
        m = shop_map()
        m["extract"]["lists"][0]["sets"][0]["record_selector"] = "li.gone"
        return m

    @staticmethod
    def without_main() -> Dict[str, Any]:
        m = shop_map()
        del m["extract"]["lists"][0]
        return m

    def test_K11_a_spare_with_every_chosen_unit_is_used(self) -> None:
        full = self.put_shop(shop_map(), 1)
        self.put_shop(self.without_main(), 2)                  # newer, and fits what it has — but has no MAIN
        self.put_shop(self.broken_main(), 3)                   # current: MAIN no longer fits
        kit = self.kit()
        res = kit.read(shop_html(), SHOP, units=[MAIN], rendered=True)
        self.assertEqual((res.verdict, res.map_role, res.map_id), (Verdict.OK, "spare", full["meta"]["id"]))
        self.assertEqual([u.list_key for u in res.units], [MAIN])
        self.assertIn("spare_used", self.kinds())

    def test_K11_a_spare_without_a_chosen_unit_is_skipped(self) -> None:
        self.put_shop(self.without_main(), 1)
        current = self.put_shop(self.broken_main(), 2)
        kit = self.kit()
        res = kit.read(shop_html(), SHOP, units=[MAIN, SELLER], rendered=True)
        self.assertEqual((res.verdict, res.map_role, res.map_id), (Verdict.STALE, "current", current["meta"]["id"]))
        self.assertNotIn("spare_used", self.kinds(), "nothing else is read in its place")
        ok = kit.read(shop_html(), SHOP, units=[SIDE, SELLER], rendered=True)
        self.assertEqual((ok.verdict, ok.map_role), (Verdict.OK, "current"), "the current map fits these")

    def test_K11_plain_html_on_the_spare_path_asks_the_whole_map_too(self) -> None:
        """MAIN's markup changed (plain HTML), the other units have records. The current map and a spare both miss
        MAIN: the page is `stale` · `rescan`, not `needs_browser`."""
        html = shop_html().replace('class="item"', 'class="row"')
        nope = shop_map()
        nope["extract"]["lists"][0]["sets"][0]["record_selector"] = "li.nope"
        self.put_shop(nope, 2)
        current = self.put_shop(shop_map(), 3)
        kit = self.kit()
        res = kit.read(html, SHOP, units=[MAIN])
        self.assertEqual((res.verdict, res.advice[0].kind, res.map_id),
                         (Verdict.STALE, "rescan", current["meta"]["id"]))

    def test_K11_plain_html_a_current_map_too_new_reads_with_a_spare_that_misses(self) -> None:
        """The current map is newer than this SDK reads, so the spare reads the page even though MAIN misses: still
        `stale` · `rescan` while the other units have records."""
        html = shop_html().replace('class="item"', 'class="row"')
        spare = self.put_shop(shop_map(), 1)
        newer = shop_map()
        newer["meta"]["version"] = settings.MAP_VERSION_MAX + 1
        self.put_shop(newer, 2)
        res = self.kit().read(html, SHOP, units=[MAIN])
        self.assertEqual((res.verdict, res.advice[0].kind, res.map_role, res.map_id),
                         (Verdict.STALE, "rescan", "spare", spare["meta"]["id"]))

    def test_K11_plain_html_a_spare_that_fits_the_chosen_unit_reads_it(self) -> None:
        html = shop_html().replace('class="item"', 'class="row"')
        fits = shop_map()
        fits["extract"]["lists"][0]["sets"][0]["record_selector"] = "li.row"
        spare = self.put_shop(fits, 1)
        self.put_shop(shop_map(), 2)
        res = self.kit().read(html, SHOP, units=[MAIN])
        self.assertEqual((res.verdict, res.map_role, res.map_id), (Verdict.OK, "spare", spare["meta"]["id"]))

    def test_K11_a_key_the_current_map_does_not_read(self) -> None:
        self.put_shop(shop_map(), 1)
        self.put_shop(self.without_main(), 2)
        with self.assertRaisesRegex(ValueError, "is not a unit this map reads"):
            self.kit().read(shop_html(), SHOP, units=[MAIN])

    def test_K11_page_options_and_the_call(self) -> None:
        self.put_shop(shop_map(), 1, alias="Shop")
        kit = self.kit(pages=[PageOptions("Shop", units=[SIDE])])
        self.assertEqual(kit.maps(group="default")[0].options.units, (SIDE,))
        self.assertEqual([u.list_key for u in kit.read(shop_html(), map="Shop").units], [SIDE])
        self.assertEqual([u.list_key for u in kit.read(shop_html(), map="Shop", units=[MAIN]).units], [MAIN],
                         "the call's own argument wins")
        with self.assertRaisesRegex(ValueError, "units is empty"):
            PageOptions("Shop", units=[])

    def test_K11_choices_in_turn_are_not_mixed(self) -> None:
        self.put_shop(shop_map(), 1)
        kit = self.kit()
        turns = (([MAIN], None, [MAIN]), ([SIDE], None, [SIDE]), (None, None, [MAIN, SIDE, SELLER]),
                 ([SIDE, MAIN], None, [MAIN, SIDE]), ([MAIN], False, [MAIN]), ([MAIN], None, [MAIN]))
        for units, pagination, want in turns:
            with self.subTest(units=units, pagination=pagination):
                res = kit.read(shop_html(), SHOP, units=units, pagination=pagination)
                self.assertEqual([u.list_key for u in res.units], want)
        cut = kit._maps.kit().cut
        self.assertEqual(len(cut), 4, "one copy per (map, pagers, keys) — the keys in any order")

    def test_K11_threads_read_one_map_with_their_own_units(self) -> None:
        self.put_shop(shop_map(), 1)
        kit = self.kit()
        choices = ([MAIN], [SIDE], [SELLER], [MAIN, SELLER], None)
        wrong: List[Any] = []

        def run(n: int) -> None:
            for i in range(30):
                units = choices[(n + i) % len(choices)]
                got = [u.list_key for u in kit.read(shop_html(), SHOP, units=units).units]
                if got != (units and [k for k in (MAIN, SIDE, SELLER) if k in units] or [MAIN, SIDE, SELLER]):
                    wrong.append((units, got))
        threads = [threading.Thread(target=run, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(wrong, [])


if __name__ == "__main__":
    unittest.main()
