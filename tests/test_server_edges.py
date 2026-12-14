"""The edges of talking to the server: a server that does not take the SDK's requests, a map download that fails
once, the screens kept for rebuilds, and maps newer than this SDK reads.

- SD-01 — a 404 without an error code and a 400 on the first list are `ServerMismatch`; no public call lets the request
  layer's own exceptions out, whatever the server answers.
- SD-02 — the map download is a read: tried again; one that fails in the end says so (`data.cause`); other POSTs are
  sent once.
- SD-03 — a finished rebuild's captured screen is dropped; a limit holds the rest.
- SD-04 — every request says the newest map version this SDK reads; a newer map is `no_map` with `map_too_new`, read
  with a spare this SDK reads when there is one, and never an exception (but for a map file you pass).
- SD-05 — the result types import from `olssigo`; a Page ID that names no page has no line. (The examples' process
  pool and robots.txt: `test_examples`.)
- SD-06 — the waits before a request is sent again are spread at random (`RETRY_JITTER`), so clients that failed
  together do not come back together; a server's `Retry-After` is only lengthened, and judged against
  `RETRY_AFTER_MAX_SECONDS` before the spread.
"""

from __future__ import annotations

import copy
import unittest
from typing import Any, Callable, Dict, List
from unittest import mock

from fake_server import FakeServer, KEY, handle_of, no_sleep
from gathered import gathered
from olssigo import (Adopt, MapRole, MemoryCache, Olssigo as Connection, Page, PageSet, Reading, RebuildReason,
                     RebuildResult, RebuildRules, Rules, Verdict, errors, settings)
from legacy import Kit as Olssigo
from world import URL, captured, html_v1, html_v2, map_v1, map_v2
from support import texts

OTHER = "https://board.example/other"
THIRD = "https://board.example/third"


def newer(m: Dict[str, Any]) -> Dict[str, Any]:
    """A map file one version newer than this SDK reads."""
    m = copy.deepcopy(m)
    m["meta"]["version"] = settings.MAP_VERSION_MAX + 1
    return m


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.sleep = no_sleep(self)
        self.serve()

    def serve(self) -> None:
        """A new server with the board page (its map made in the extension)."""
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.events: List[Any] = []
        self.human = self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")

    def kit(self, *, loaded: bool = True, **kw: Any) -> Olssigo:
        kit = gathered(Olssigo(KEY, base_url=self.server.url, **kw), self.events)
        if loaded:
            kit.maps(group="default")
        return kit

    def of(self, kind: str) -> List[Any]:
        return [e for e in self.events if e.kind == kind]

    def posts(self, path: str) -> int:
        return len([r for r in self.server.seen(path) if r.method == "POST" and r.path == path])


class SD01ServerMismatch(Case):

    def test_SD01_a_path_the_server_does_not_have(self) -> None:
        for code in (None, "route_not_found"):
            with self.subTest(code=code):
                self.server.fail(404, path="/v1/sdk/sync", exact=True, code=code)
                with self.assertRaises(errors.ServerMismatch) as raised:
                    self.kit(loaded=False, cache=MemoryCache()).maps(group="default")
                self.assertEqual(raised.exception.path, "/v1/sdk/sync")
                self.assertIn("older than this SDK", str(raised.exception))

    def test_SD01_the_first_list_refused(self) -> None:
        self.server.fail(400, path="/v1/sdk/sync", exact=True, code="bad_request")
        with self.assertRaises(errors.ServerMismatch):
            self.kit(loaded=False, cache=MemoryCache()).maps(group="default")

    def test_SD01_a_kept_cursor_refused_starts_over(self) -> None:
        kit = self.kit(cache=MemoryCache())
        self.server.epoch += 1                                    # every cursor given so far is now refused (400)
        with mock.patch("olssigo.maps.time", lambda: 10 ** 10):   # past the interval: the list is asked again
            self.assertEqual(len(kit.maps(group="default")), 1, "a 400 on a kept cursor is not a mismatch")

    def test_SD01_the_download_on_a_server_without_it(self) -> None:
        self.server.fail(404, path="/v1/sdk/maps/batch", exact=True, code=None)
        with self.assertRaises(errors.ServerMismatch) as raised:
            self.kit(loaded=False, cache=MemoryCache()).maps(group="default")
        self.assertEqual(raised.exception.path, "/v1/sdk/maps/batch")

    def test_SD01_a_404_with_a_code_is_that_thing_missing(self) -> None:
        kit = self.kit()
        job = kit.maps(group="default")[0].job_id
        self.server.fail(404, path=f"/v1/sdk/maps/{job}/revert", exact=True, code="not_found")
        with self.assertRaises(errors.RevertRefused) as raised:
            kit.revert(URL)
        self.assertEqual(raised.exception.reason, "not_found")

    def test_SD01_nothing_of_the_request_layer_gets_out(self) -> None:
        """Every public call, with every path answering 400 · 403 · 404 · 409 · 422 · 426 · 429 (with the codes the
        SDK handles somewhere, and others): it returns, or raises an `olssigo.errors` error."""
        answers = [(400, "bad_request"), (403, "not_sdk_map"), (403, "server_off"), (404, None), (404, "not_found"),
                   (409, "candidate_changed"), (409, "conflict"), (422, "node_limit_exceeded"),
                   (422, "validation_failed"), (426, "client_too_old"), (426, "client_outdated"),
                   (429, "same_page"),
                   (429, None)]
        for status, code in answers:
            for name, call in self.calls():
                with self.subTest(status=status, code=code, call=name):
                    self.serve()
                    self.server.rescan_builder = lambda body, current: map_v2()
                    run = call()
                    self.server.fail(status, code=code, times=50)
                    try:
                        run()
                    except Exception as err:  # noqa: BLE001 — what got out is the test
                        self.assertEqual(type(err).__module__, "olssigo.errors", f"{type(err).__name__}: {err}")
                    self.server.stop()

    def calls(self) -> List[Any]:
        """(name, set-up) per public call: the set-up runs with the server answering, and gives the call to make."""
        def connection() -> Connection:
            return Connection(KEY, base_url=self.server.url, cache=MemoryCache())

        def page(**rebuild: Any) -> Page:
            (one,) = connection().group("default", rules=Rules(rebuild=RebuildRules(**rebuild)))
            return one

        def group() -> Callable[[], Any]:
            olssigo_ = connection()
            return lambda: olssigo_.group("default")

        def pages() -> Callable[[], Any]:
            olssigo_ = connection()
            page_id = self.server.pages[handle_of(URL)]["page_id"]
            return lambda: olssigo_.pages([page_id])

        def refresh() -> Callable[[], Any]:
            found = connection().group("default")

            def again() -> Any:
                with mock.patch("olssigo.maps.time", lambda: 10 ** 10):      # past the interval: asked again
                    return found.refresh()
            return again

        def read() -> Callable[[], Any]:
            one = page()
            return lambda: one.read(html_v1(), url=URL)

        def of_page(name: str) -> Callable[[], Callable[[], Any]]:
            def setup() -> Callable[[], Any]:
                one = page()
                return lambda: getattr(one, name)() if name == "capture_script" else getattr(one, name)
            return setup

        def rebuild() -> Callable[[], Any]:
            reading = page().read(html_v2(), url=URL)
            return lambda: reading.rebuild(captured(html_v2()))      # the model list, then the submit

        def resume() -> Callable[[], Any]:
            reading = page().read(html_v2(), url=URL)
            self.assertIn(reading.rebuild(captured(html_v2())).status, ("pending", "ready"), "an open rebuild")
            return lambda: reading.rebuild(captured(html_v2()))

        def adopt() -> Callable[[], Any]:
            ready = page(wait_seconds=60).read(html_v2(), url=URL).rebuild(captured(html_v2()))
            self.assertEqual(ready.status, "ready")
            return lambda: ready.adopt()

        def revert() -> Callable[[], Any]:
            one = page(adopt=Adopt.ALWAYS, wait_seconds=60)
            self.assertEqual(one.read(html_v2(), url=URL).rebuild(captured(html_v2())).status, "adopted")
            return lambda: one.revert()

        return [("group", group), ("pages", pages), ("refresh", refresh), ("read", read),
                *[(n, of_page(n)) for n in ("hints", "scan", "map", "capture_script")],
                ("rebuild", rebuild), ("resume", resume), ("adopt", adopt), ("revert", revert)]


class SD02BatchAgain(Case):

    def test_SD02_one_503_is_tried_again(self) -> None:
        self.server.fail(503, path="/v1/sdk/maps/batch", exact=True)
        kit = self.kit()
        self.assertEqual(self.posts("/v1/sdk/maps/batch"), 2)
        self.assertEqual(kit.read(html_v1(), URL).verdict, Verdict.OK, "read with this maps()")

    def test_SD02_failed_in_the_end(self) -> None:
        self.server.fail(503, path="/v1/sdk/maps/batch", exact=True, times=settings.SERVER_RETRIES + 1)
        kit = self.kit()
        self.assertEqual(self.posts("/v1/sdk/maps/batch"), settings.SERVER_RETRIES + 1)
        self.assertTrue(self.of("cached_maps"))
        page = kit.read(html_v1(), URL)
        self.assertEqual(page.verdict, Verdict.NO_MAP)
        (event,) = [e for e in page.events if e.kind == "map_not_loaded"]
        self.assertEqual(event.data["cause"], "download_failed")
        self.assertEqual(texts(page.problems), ["this page's map file could not be downloaded — call pages.refresh()"])
        kit.maps(group="default")                                           # within the interval: only the missing file
        self.assertEqual(kit.read(html_v1(), URL).verdict, Verdict.OK)

    def test_SD02_a_page_outside_the_group(self) -> None:
        self.server.add_group("grp_a", "A")
        self.server.add_group("grp_b", "B")
        self.server.put(OTHER, body=map_v1(), group="grp_b")
        self.server.move(handle_of(URL), "grp_a")
        kit = self.kit(loaded=False)
        kit.maps(group="grp_a")
        page = kit.read(html_v1(), OTHER)
        self.assertEqual(page.verdict, Verdict.NO_MAP, "a page of a group not loaded has no line")
        self.assertEqual([e for e in page.events if e.kind == "map_not_loaded"], [])
        self.assertNotIn(handle_of(OTHER), {ln.page_key for ln in kit.maps(group="grp_a")})

    def test_SD02_other_posts_are_sent_once(self) -> None:
        self.server.rescan_builder = lambda body, current: map_v2()
        kit = self.kit()
        self.server.fail(503, path="/v1/sdk/rescans", exact=True)
        self.assertEqual((kit.rebuild(captured(html_v2())).reason), RebuildReason.SERVER)
        self.assertEqual(self.posts("/v1/sdk/rescans"), 1)
        ready = kit.rebuild(captured(html_v2()), wait=60)          # the failed submit wrote no last_rebuild
        self.assertEqual(ready.status, "ready")
        adopt = f"/v1/sdk/rescans/{ready.id}/adopt"
        self.server.fail(503, path=adopt, exact=True)
        with self.assertRaises(errors.ServerUnavailable):
            kit.adopt(ready)
        self.assertEqual(self.posts(adopt), 1)
        self.assertEqual(kit.adopt(ready).status, "adopted")
        revert = f"/v1/sdk/maps/{kit.maps(group='default')[0].job_id}/revert"
        self.server.fail(503, path=revert, exact=True)
        with self.assertRaises(errors.ServerUnavailable):
            kit.revert(URL)
        self.assertEqual(self.posts(revert), 1)


class SD03Screens(Case):

    def screens(self, kit: Olssigo) -> List[str]:
        return list(kit._rebuilds._screens)

    def test_SD03_finished_rebuilds_drop_their_screen(self) -> None:
        cases = [("adopted", map_v2(), {"auto_replace": True}), ("rejected", map_v1(), {}), ("ready", map_v2(), {})]
        for status, candidate, kw in cases:
            with self.subTest(status):
                self.serve()
                self.server.rescan_builder = lambda body, current, c=candidate: c
                kit = self.kit(**kw)
                result = kit.rebuild(captured(html_v2()), wait=60)
                self.assertEqual(result.status, status)
                self.assertEqual(self.screens(kit), [result.id] if status == "ready" else [])
                if status == "ready":
                    kit.adopt(result)
                    self.assertEqual(self.screens(kit), [], "adopted: the screen goes")


class SD04TooNew(Case):

    def test_SD04_every_request_says_the_newest_version(self) -> None:
        self.server.rescan_builder = lambda body, current: map_v2()
        kit = self.kit(auto_replace=True)
        kit.rebuild(captured(html_v2()), wait=60)
        kit.revert(URL)
        seen = self.server.seen("")
        self.assertEqual({r.method for r in seen}, {"GET", "POST"})
        for request in seen:
            self.assertEqual(request.headers.get("X-Olssigo-Map-Max"), str(settings.MAP_VERSION_MAX), request)

    def test_SD04_a_newer_map_is_no_map_not_an_exception(self) -> None:
        self.server.put(URL, body=newer(map_v1()), extracted_at="2026-11-05T00:00:00Z")
        self.server.drop_file(self.human["meta"]["cause"]["job_id"])     # no spare to fall back on
        kit = self.kit(loaded=False)
        for _ in range(2):
            lines = kit.maps(group="default")
            (event,) = [e for e in lines.events if e.kind == "map_too_new"]
            self.assertEqual(dict(event.data), {"version": settings.MAP_VERSION_MAX + 1,
                                                "max": settings.MAP_VERSION_MAX})
            self.assertEqual(event.page_id, lines[0].page_id)
            self.assertIn("upgrade olssigo", event.reasons[0])
        page = kit.read(html_v1(), URL)
        self.assertEqual(page.verdict, Verdict.NO_MAP)
        self.assertEqual([e.kind for e in page.events], ["map_too_new"])
        self.assertIsNone(kit.fetch_plan(URL))
        self.assertIsNone(kit.schema(URL))
        self.assertIsNone(kit.capture_script(URL))
        self.assertEqual(kit.map(URL)["meta"]["version"], settings.MAP_VERSION_MAX + 1, "the file as it is")

    def test_SD04_read_with_a_spare_this_sdk_reads(self) -> None:
        self.server.put(URL, body=newer(map_v1()), extracted_at="2026-11-05T00:00:00Z")
        kit = self.kit()
        page = kit.read(html_v1(), URL)
        self.assertEqual(page.verdict, Verdict.OK)
        self.assertEqual((page.map_role, page.map_id), (MapRole.SPARE, self.human["meta"]["id"]))
        self.assertEqual([e.kind for e in page.events if e.kind in ("map_too_new", "spare_used")],
                         ["map_too_new", "spare_used"])
        self.assertIsNotNone(kit.page(URL).hints, "the hints of the spare it reads")
        self.assertEqual([u.key for u in kit.schema(URL).units], ["job_7f3a.list_0"])
        self.assertIsNone(kit.capture_script(URL), "a rebuild of a newer map is not for this SDK")
        self.assertEqual(kit.read(html_v1(), URL, spares=False).verdict, Verdict.NO_MAP, "spares=False: none")

    def test_SD04_a_rebuild(self) -> None:
        kit = self.kit()
        self.server.rescan_builder = lambda body, current: newer(map_v2())
        result = kit.rebuild(captured(html_v2()), wait=60)
        self.assertEqual((result.status, result.reason), ("rejected", RebuildReason.SDK_TOO_OLD))
        rejected = [e for e in result.events if e.kind == "rebuild_rejected"]
        self.assertEqual(rejected[0].data["reason"], "sdk_too_old")
        self.assertEqual(self.server.declined(), [], "left on the server for a newer SDK")
        self.server.fail(426, path="/v1/sdk/rescans", exact=True, code="client_too_old")
        refused = kit.rebuild(captured(html_v2()), force=True)
        self.assertEqual((refused.status, refused.reason), ("skipped", RebuildReason.SDK_TOO_OLD))

    def test_SD04_a_rebuild_of_a_newer_map_is_not_sent(self) -> None:
        self.server.put(URL, body=newer(map_v1()), extracted_at="2026-11-05T00:00:00Z")
        kit = self.kit()
        self.server.clear()
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", RebuildReason.SDK_TOO_OLD))
        self.assertEqual(self.server.seen(""), [])

    def test_SD04_a_map_file_you_pass_raises(self) -> None:
        with self.assertRaises(errors.UnknownMapVersion):
            self.kit(loaded=False).read(html_v1(), URL, map=newer(map_v1()))


class SD05Surface(Case):

    def test_SD05_the_result_types(self) -> None:
        rules = Rules(rebuild=RebuildRules())
        pages = Connection(KEY, base_url=self.server.url, cache=MemoryCache()).group("default", rules=rules)
        self.assertIsInstance(pages, PageSet)
        self.assertIsInstance(pages[0], Page)
        reading = pages[0].read(html_v2(), url=URL)
        self.assertIsInstance(reading, Reading)
        self.assertIsInstance(reading.rebuild(captured(html_v2())), RebuildResult)

    def test_SD05_a_page_id_with_no_page(self) -> None:
        missing = "pg_" + "0" * 32
        pages = Connection(KEY, base_url=self.server.url, cache=MemoryCache()).pages([missing])
        self.assertEqual((len(pages), list(pages)), (0, []), "no line for a page that is not there")


class SD06SpreadWaits(Case):

    def setUp(self) -> None:
        super().setUp()
        paced = mock.patch.object(settings, "BODY_FETCH_INTERVAL_SECONDS", 0.0)    # only the retry waits are asked
        paced.start()
        self.addCleanup(paced.stop)

    def waits(self, run: Callable[[], Any], draw: Any = None) -> List[float]:
        """The waits `run` asks for — with chance as it is, or with the random draw at its lowest (`min`) or highest
        (`max`)."""
        self.sleep.reset_mock()
        if draw is None:
            run()
        else:
            with mock.patch("olssigo.wire._draw", lambda low, high: draw(low, high)):
                run()
        return [c.args[0] for c in self.sleep.call_args_list]

    def check(self, run: Callable[[], Any], low: List[float], high: List[float]) -> None:
        self.assertEqual(self.waits(run, min), low)
        self.assertEqual(self.waits(run, max), high)
        for _ in range(20):
            waits = self.waits(run)
            self.assertEqual(len(waits), len(low))
            for wait, least, most in zip(waits, low, high, strict=True):
                self.assertTrue(least <= wait <= most, (least, wait, most))

    def loaded(self) -> None:
        self.assertEqual(len(self.kit(loaded=False, cache=MemoryCache()).maps(group="default")), 1)

    def test_SD06_after_a_5xx(self) -> None:
        def run() -> None:
            self.server.fail(503, path="/v1/sdk/maps/batch", exact=True, times=settings.SERVER_RETRIES)
            self.loaded()
        base = [settings.SERVER_RETRY_SECONDS * 2 ** i for i in range(settings.SERVER_RETRIES)]
        jitter = settings.RETRY_JITTER
        self.check(run, [b * (1 - jitter) for b in base], [b * (1 + jitter) for b in base])

    def test_SD06_after_a_429_without_retry_after(self) -> None:
        def run() -> None:
            self.server.fail(429, path="/v1/sdk/maps/batch", exact=True, code=None)
            self.loaded()
        base = settings.RATE_LIMIT_BACKOFF_SECONDS
        self.check(run, [base * (1 - settings.RETRY_JITTER)], [base * (1 + settings.RETRY_JITTER)])

    def test_SD06_never_sooner_than_retry_after(self) -> None:
        def run() -> None:
            self.server.fail(429, path="/v1/sdk/sync", exact=True, headers={"Retry-After": "10"})
            self.loaded()
        self.check(run, [10.0], [10.0 * (1 + settings.RETRY_JITTER)])

    def test_SD06_the_longest_retry_after_is_judged_before_the_spread(self) -> None:
        longest = settings.RETRY_AFTER_MAX_SECONDS

        def run(seconds: float) -> Callable[[], None]:
            def go() -> None:
                self.server.fail(429, path="/v1/sdk/sync", exact=True, headers={"Retry-After": f"{seconds:g}"})
                self.loaded()
            return go
        self.assertEqual(self.waits(run(longest), max), [longest * (1 + settings.RETRY_JITTER)], "waited as before")
        with self.assertRaises(errors.ServerUnavailable):
            self.waits(run(longest + 1), min)
        self.sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
