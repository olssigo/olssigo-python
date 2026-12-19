"""The page list comes with sync (`GET /v1/sdk/sync` — lines only), the map files in batches
(`POST /v1/sdk/maps/batch`), and a call's events ride on what it returns (`page.events`, `result.events`,
`maps().events`, `line.events`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import unittest
import urllib.parse
from typing import Any, List

from fake_server import DEFAULT_GROUP, FakeServer, KEY, handle_of, later, past, no_sleep, waited_out
from support import PROJECT
from olssigo import DiskCache, MemoryCache, Olssigo as Connection, errors, settings
from legacy import Kit as Olssigo
from olssigo.errors import ServerUnavailable
from world import captured, html_v1, html_v2, map_v1, map_v2

A = "https://board.example/list"
B = "https://board.example/notice"


def url_of(i: int) -> str:
    return f"https://s{i}.example/list"


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.sleep = no_sleep(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = os.path.join(self.tmp.name, "cache")

    def kit(self, **kw: Any) -> Olssigo:
        kw.setdefault("cache", self.folder)
        return Olssigo(KEY, base_url=self.server.url, **kw)

    def paths(self) -> List[str]:
        return [r.path for r in self.server.seen()]

    def syncs(self) -> int:
        return sum(1 for p in self.paths() if p == "/v1/sdk/sync")


class Y01FirstLoad(Case):

    def test_Y01_lines_then_files_in_batches(self) -> None:
        for i in range(250):
            self.server.put(url_of(i), body=map_v1())
        kit = self.kit()
        lines = kit.maps(group="default")
        self.assertEqual(len(lines), 250)
        self.assertEqual(set(self.paths()), {"/v1/sdk/sync", "/v1/sdk/maps/batch"})
        self.assertEqual(self.syncs(), 3, "100 lines an answer")
        self.assertEqual([len(b) for b in self.server.batches()], [100, 100, 50], "100 files a batch")
        self.assertEqual(self.server.bodies_fetched(), [])
        self.server.clear()
        for m in lines:
            kit.read(html_v1(), m.url, map=m)
        self.assertEqual(self.paths(), [], "a read called the server")


class Y02Groups(Case):

    def setUp(self) -> None:
        super().setUp()
        self.server.add_group("grp_a", "A")
        self.server.add_group("grp_sub", "Sub", parent_id="grp_a")
        self.server.add_group("grp_b", "B")
        self.server.put(url_of(1), body=map_v1(), group="grp_a")
        self.server.put(url_of(2), body=map_v1(), group="grp_sub")
        self.server.put(url_of(3), body=map_v1(), group="grp_b")
        self.server.put(url_of(4), body=map_v1())                          # no relation — the default group

    def test_Y02_one_list_per_group(self) -> None:
        kit = self.kit()
        self.assertEqual(sorted(m.url for m in kit.maps(group="grp_a")), [url_of(1), url_of(2)], "with its subgroups")
        self.assertEqual([m.url for m in kit.maps(group="grp_b")], [url_of(3)])
        self.assertEqual([m.url for m in kit.maps(group="default")], [url_of(4)])
        self.assertEqual(self.server.first_lists(), [{"group": "grp_a"}, {"group": "grp_b"}, {"group": "default"}])
        self.assertEqual(sorted(m.url for m in kit.maps(group="grp_a")), [url_of(1), url_of(2)])
        self.assertEqual(self.syncs(), 3, "a group loaded already asked the server again within the interval")
        self.assertEqual({m.url: m.group for m in kit.maps(group="grp_a")}, {url_of(1): "grp_a", url_of(2): "grp_sub"})
        with self.assertRaises(ValueError) as caught:
            kit.maps(group="grp_nope")
        self.assertIn("grp_nope", str(caught.exception))
        self.assertEqual(self.syncs(), 4, "the server says which groups there are")


class Y03NextRun(Case):

    def test_Y03_another_process_then_a_new_page_then_a_move(self) -> None:
        self.server.add_group("grp_a", "A")
        self.server.put(A, body=map_v1(), alias="Notices")
        self.kit().maps(group="default")
        self.server.clear()
        kit = self.kit()                                                   # another process, the same folder
        self.assertEqual(len(kit.maps(group="default")), 1)
        self.assertEqual(self.paths(), [], "within the interval kept in the folder, with every file there")
        fresh = self.server.put(B, body=map_v1(), alias="Events")
        later(self, past())
        self.assertIn(B, [m.url for m in kit.maps(group="default")])
        self.assertEqual(self.syncs(), 1)
        self.assertEqual(self.server.batches(), [[fresh["meta"]["cause"]["job_id"]]], "only the new file")
        self.server.clear()
        self.server.move(handle_of(A), "grp_a")
        later(self, 2 * past())
        self.assertEqual([m.url for m in kit.maps(group="grp_a")], [A])
        self.assertEqual(self.paths(), ["/v1/sdk/sync", "/v1/sdk/sync"], "a move downloaded a file")
        self.assertEqual(self.server.first_lists(), [{"group": "grp_a"}], "the changes, then grp_a's list")
        self.assertEqual(kit.read(html_v1(), A).verdict, "ok")


class Y04WithoutTheFile(Case):

    def test_Y04_a_job_gone_before_the_batch(self) -> None:
        made = self.server.put(A, body=map_v1())
        kept = self.server.put(B, body=map_v1())
        self.server.drop_file(made["meta"]["cause"]["job_id"])           # deleted between the list and the batch
        kit = self.kit()
        self.assertEqual([m.url for m in kit.maps(group="default")], [B], "a missing job leaves the list")
        self.assertEqual(kit.read(html_v1(), A).verdict, "no_map")
        self.assertEqual(kit.read(html_v1(), B).map_id, kept["meta"]["id"])

    def test_Y04_a_file_over_the_answer_limit(self) -> None:
        small = self.server.put(A, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        size = len(json.dumps(small, separators=(",", ":")).encode("utf-8"))
        self.server.batch_bytes_max = size + 10
        big = map_v1()
        big["extract"]["lists"][0]["name_header"] = "x" * (size * 2)
        large = self.server.put(B, body=big, extracted_at="2026-11-01T00:00:00Z")
        kit = self.kit()
        lines = kit.maps(group="default")
        self.assertEqual(len(lines), 2)
        jobs = [small["meta"]["cause"]["job_id"], large["meta"]["cause"]["job_id"]]
        self.assertEqual(self.server.batches(), [jobs, jobs[1:]], "the rest goes in the next batch")
        self.assertEqual(kit.read(html_v1(), B).map_id, large["meta"]["id"])
        self.assertEqual(self.server.bodies_fetched(), [])


class Y05NoAnswer(Case):

    def test_Y05_the_cache_with_cached_maps(self) -> None:
        self.server.put(A, body=map_v1())
        self.kit().maps(group="default")
        self.server.stop()
        later(self, past())
        with self.assertLogs("olssigo", "WARNING") as logs:
            lines = self.kit().maps(group="default")
        self.assertEqual(len(lines), 1)
        self.assertEqual([e.kind for e in lines.events], ["cached_maps"])
        self.assertEqual(len([m for m in logs.output if "cached_maps" in m]), 1)

    def test_Y05_nothing_cached(self) -> None:
        self.server.stop()
        with self.assertRaises(ServerUnavailable):
            self.kit().maps(group="default")


class Y06OldFiles(Case):

    def test_Y06_the_old_list_files_go(self) -> None:
        self.server.put(A, body=map_v1())
        kit = self.kit()
        account = hashlib.sha256(f"{self.server.url}\n{KEY}".encode("utf-8")).hexdigest()[:20]
        old = DiskCache(self.folder)
        for name in ("list-all", "list-group-grp_a-sub", "groups"):
            old.put(f"accounts/{account}/{name}", {"layout": 1, "pages": {"not a key": {}}})
        old.put(f"accounts/{account}/lists", {"names": ["all", "group-grp_a-sub"]})
        self.assertEqual(len(kit.maps(group="default")), 1)
        left = sorted(os.listdir(os.path.join(self.folder, "accounts", account)))
        self.assertEqual(left, ["sync.json"])


class Y08PageEvents(Case):

    def setUp(self) -> None:
        super().setUp()
        self.server.put(A, body=map_v2(), extracted_at="2026-10-01T00:00:00Z", alias="Notices")  # a spare that fits v2
        self.server.put(A, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        self.page_id = self.server.pages[handle_of(A)]["page_id"]

    def test_Y08_a_map_file_has_no_page(self) -> None:
        page = self.kit().read(html_v1(), "https://elsewhere.example/x", map=map_v1())
        (event,) = [e for e in page.events if e.kind == "other_page"]
        self.assertEqual((event.page_id, event.alias), (None, None))
        self.assertNotIn("result", event.to_dict())


class Y09RebuildEvents(Case):

    def test_Y09_replaced_skipped_reverted(self) -> None:
        self.server.put(A, body=map_v1(), alias="Notices")
        self.server.rescan_builder = lambda body, current: map_v2()
        kit = self.kit(auto_replace=True)
        kit.maps(group="default")
        replaced = kit.rebuild(captured(html_v2(), url=A))
        self.assertEqual(replaced.status, "adopted")
        (event,) = [e for e in replaced.events if e.kind == "map_adopted"]
        self.assertIn("key_changes", event.data)
        self.assertIn("map_adopted", [e["kind"] for e in replaced.to_dict()["events"]])
        self.server.rescans_on = False
        skipped = kit.rebuild(captured(html_v2(), url=A))
        self.assertEqual(skipped.status, "skipped")
        self.assertIn("rebuild_skipped", [e.kind for e in skipped.events])
        self.server.rescans_on = True
        loud = self.kit()
        loud.maps(group="default")
        with self.assertLogs("olssigo", "INFO") as logs:
            loud.revert(A)
        self.assertTrue(any("map_reverted" in line for line in logs.output), "revert's event goes to the log")


class Y10Logs(Case):

    def test_Y10_the_apps_logging_chooses_and_events_are_there_either_way(self) -> None:
        self.server.put(A, body=map_v1(), alias="Notices")
        kit = self.kit()
        kit.maps(group="default")
        elsewhere = "https://elsewhere.example/x"
        with self.assertLogs("olssigo", "WARNING") as logs:
            page = kit.read(html_v1(), elsewhere, map=A)
        self.assertTrue(any(r.getMessage().startswith("other_page Notices") for r in logs.records))
        self.assertIn("other_page", [e.kind for e in page.events])
        logger = logging.getLogger("olssigo")
        saved = logger.disabled
        self.addCleanup(setattr, logger, "disabled", saved)
        logger.disabled = True                                       # the app turns the SDK's lines off
        quiet = self.kit(cache=MemoryCache())
        quiet.maps(group="default")
        page = quiet.read(html_v1(), elsewhere, map=A)
        self.assertIn("other_page", [e.kind for e in page.events])


class Y12PastTheMinuteLimit(Case):

    def test_Y12_a_large_first_load_waits_out_the_sync_limit(self) -> None:
        """The server cuts a sync answer at 300 pages and takes 6 syncs a key a minute: 2000 pages are seven answers,
        so the seventh is refused 429 until the minute ends (up to 60s) — `maps()` waits it out and has every page."""
        self.server.page_size = 300
        self.server.sync_per_minute = 6
        now = [0.0]                                      # at the start of a minute: the longest wait the server asks
        self.server.minute_clock = lambda: now[0]
        self.sleep.side_effect = lambda seconds: now.__setitem__(0, now[0] + seconds)
        for i in range(2000):
            self.server.put(url_of(i), body=map_v1())
        lines = self.kit(cache=MemoryCache()).maps(group="default")
        self.assertEqual(len(lines), 2000)
        self.assertEqual(len({m.url for m in lines}), 2000)
        self.assertEqual(self.syncs(), 8, "seven answers and one refused sync")
        self.assertTrue(waited_out(self.sleep, 60.0), "the 429 was not waited out")
        self.assertLessEqual(60.0, settings.RETRY_AFTER_MAX_SECONDS)


class Y13Targets(Case):
    """`maps()` loads one target — a group (and its subgroups) or Page IDs — and nothing else; what changed comes
    with one cursor for every target loaded."""

    def setUp(self) -> None:
        super().setUp()
        self.server.add_group("grp_a", "A")
        self.server.add_group("grp_b", "B")
        self.a = self.server.put(url_of(1), body=map_v1(), group="grp_a")
        self.b = self.server.put(url_of(2), body=map_v1(), group="grp_b")
        self.d = self.server.put(url_of(3), body=map_v1())                 # the default group

    def page_id(self, url: str) -> str:
        return self.server.pages[handle_of(url)]["page_id"]

    def urls(self, lines: Any) -> List[str]:
        return sorted(m.url for m in lines)

    def test_Y13_a_target_is_needed(self) -> None:
        olssigo_ = Connection(KEY, base_url=self.server.url, cache=MemoryCache())
        one = self.page_id(url_of(1))
        group_said = 'group is a group id or name from the console or "default", not {!r}'
        for call, value, said in (
                (olssigo_.group, None, group_said.format(None)),
                (olssigo_.group, "", group_said.format("")),
                (olssigo_.pages, [], "page_ids is a list of Page IDs (pg_…), not []"),
                (olssigo_.pages, one, f"page_ids is a list of Page IDs (pg_…), not {one!r}"),
                (olssigo_.pages, ["Notices"], "page_ids is a list of Page IDs (pg_…), not 'Notices'"),
                (olssigo_.pages, [7], "page_ids is a list of Page IDs (pg_…), not 7")):
            with self.subTest(call=call.__name__, value=value):
                with self.assertRaises(ValueError) as caught:
                    call(value)
                self.assertEqual(str(caught.exception), said)
        self.assertEqual(self.paths(), [], "asked the server before the arguments were checked")

    def test_Y13_a_group_gets_only_its_lines(self) -> None:
        lines = self.kit().maps(group="grp_a")
        self.assertEqual(self.urls(lines), [url_of(1)])
        self.assertEqual(self.server.first_lists(), [{"group": "grp_a"}])
        (sync,) = [r for r in self.server.seen("/v1/sdk/sync")]
        self.assertNotIn("since", sync.query)
        self.assertEqual(self.server.batches(), [[self.a["meta"]["cause"]["job_id"]]], "another group's file came")

    def test_Y13_page_ids(self) -> None:
        kit = self.kit()
        ids = [self.page_id(url_of(1)), self.page_id(url_of(3))]
        self.assertEqual(self.urls(kit.maps(page_ids=ids + ids[:1])), [url_of(1), url_of(3)])
        self.assertEqual(self.server.first_lists(), [{"pages": ",".join(ids)}], "a repeated id was sent twice")
        self.assertEqual(self.urls(kit.maps(page_ids=ids[1:])), [url_of(3)], "only the ids asked for")
        self.assertEqual(self.syncs(), 1, "ids loaded already were asked again")
        self.assertEqual(kit.read(html_v1(), url_of(2)).verdict, "no_map", "a page not asked for")

    def test_Y13_a_long_list_of_page_ids_in_requests_of_100(self) -> None:
        for i in range(10, 260):
            self.server.put(url_of(i), body=map_v1())
        ids = [self.page_id(url_of(i)) for i in range(10, 260)]
        lines = self.kit().maps(page_ids=ids)
        self.assertEqual(len(lines), 250)
        asked = [r for r in self.server.seen("/v1/sdk/sync") if "pages" in r.query]
        self.assertEqual([len(r.query["pages"].split(",")) for r in asked], [100, 100, 50])
        for r in asked:
            address = f"{self.server.url}{r.path}?{urllib.parse.urlencode(r.query)}"
            self.assertLess(len(address.encode()), 8192, "an address a gateway refuses (414)")

    def test_Y13_one_change_request_for_every_target(self) -> None:
        kit = self.kit()
        kit.maps(group="grp_a")
        kit.maps(group="grp_b")
        kit.maps(page_ids=[self.page_id(url_of(3))])
        self.assertEqual(self.server.change_syncs(), 0)
        later(self, past())
        kit.maps(group="grp_a")
        kit.maps(group="grp_b")
        kit.maps(page_ids=[self.page_id(url_of(3))])
        self.assertEqual((self.server.change_syncs(), len(self.server.first_lists())), (1, 3),
                         "a change request per target, or a list again")

    def test_Y13_moved_in_moved_out_and_rescanned(self) -> None:
        kit = self.kit()
        kit.maps(group="grp_a")
        self.server.move(handle_of(url_of(2)), "grp_a")                     # came in from grp_b
        self.server.move(handle_of(url_of(1)), "grp_b")                     # went out
        fresh = self.server.put(url_of(2), body=map_v1(), extracted_at="2026-11-05T00:00:00Z")   # scanned again
        later(self, past())
        lines = kit.maps(group="grp_a")
        self.assertEqual(self.urls(lines), [url_of(2)])
        self.assertEqual(lines[0].map_id, fresh["meta"]["id"])
        self.assertEqual(kit.read(html_v1(), url_of(1)).verdict, "no_map", "a page that went out is still read")
        self.assertEqual(self.server.first_lists(), [{"group": "grp_a"}], "the changes came without a list")
        kit.maps(group="grp_b")
        later(self, 2 * past())
        again = self.server.put(url_of(2), body=map_v1(), extracted_at="2026-11-06T00:00:00Z")
        later(self, 3 * past())
        refreshed = kit.maps(group="grp_a")
        (event,) = [e for e in refreshed.events if e.kind == "map_refreshed"]
        self.assertEqual((event.page_id, event.data["map_id"]), (self.page_id(url_of(2)), again["meta"]["id"]))

    def test_Y13_a_changed_tree_loads_the_group_again(self) -> None:
        kit = self.kit()
        kit.maps(group="grp_a")
        self.server.add_group("grp_sub", "Sub", parent_id="grp_b")
        self.server.put(url_of(4), body=map_v1(), group="grp_sub")
        self.server.reparent("grp_sub", "grp_a")                           # its pages are not changes of grp_a's
        later(self, past())
        self.assertEqual(self.urls(kit.maps(group="grp_a")), [url_of(1), url_of(4)])
        self.assertEqual(self.server.first_lists(), [{"group": "grp_a"}, {"group": "grp_a"}])
        self.server.reparent("grp_sub", "grp_b")
        later(self, 2 * past())
        self.assertEqual(self.urls(kit.maps(group="grp_a")), [url_of(1)], "a subgroup moved away stayed")

    def test_Y13_processes_sharing_a_folder_keep_each_others_lines(self) -> None:
        first, second = self.kit(), self.kit()
        first.maps(group="grp_a")
        second.maps(group="grp_b")                       # read the folder before the first wrote? both are kept
        first.maps(page_ids=[self.page_id(url_of(3))])
        before = len(self.server.seen())
        third = self.kit()                                # within the interval: loads from what the folder holds
        third.maps(group="grp_a")
        third.maps(group="grp_b")
        third.maps(page_ids=[self.page_id(url_of(3))])
        for url in (url_of(1), url_of(2), url_of(3)):
            with self.subTest(url):
                self.assertEqual(third.read(html_v1(), url).verdict, "ok")
        self.assertEqual(len(self.server.seen()), before, "nothing asked")

    def test_Y13_a_group_gone_since(self) -> None:
        kit = self.kit()
        kit.maps(group="grp_b")
        with self.server.lock:
            self.server.groups = [g for g in self.server.groups if g["id"] != "grp_b"]
            self.server.rev += 1
            self.server._member(handle_of(url_of(2)), DEFAULT_GROUP)
        later(self, past())
        with self.assertRaises(ValueError):
            kit.maps(group="grp_b")
        self.assertEqual(kit.read(html_v1(), url_of(2)).verdict, "no_map")

    def test_Y13_an_older_cache_layout_is_not_read(self) -> None:
        kit = self.kit()
        name = f"{kit._cache._account}/sync"
        DiskCache(self.folder).put("maps/old", {"meta": {"id": "old"}})
        DiskCache(self.folder).put(name, {"layout": 2, "pages": {handle_of(url_of(2)): {"page_key": "x"}},
                                          "files": {"old": 1.0}})
        self.assertEqual(self.urls(kit.maps(group="grp_a")), [url_of(1)], "the old lines were read")
        self.assertEqual(DiskCache(self.folder).get(name)["layout"], 3)
        self.assertIsNone(DiskCache(self.folder).get("maps/old"), "an old layout's file was never cleaned up")


class Y14Upgrade(Case):
    """A server that takes requests only from a newer SDK (426 `client_outdated`) — every path says to upgrade."""

    def test_Y14_sync_and_batch(self) -> None:
        self.server.put(A, body=map_v1())
        for path in ("/v1/sdk/sync", "/v1/sdk/maps/batch"):
            with self.subTest(path):
                self.server.fail(426, path=path, exact=True, code="client_outdated")
                with self.assertRaises(errors.OlssigoError) as caught:
                    self.kit(cache=MemoryCache()).maps(group="default")
                self.assertIn("pip install -U olssigo", str(caught.exception))
                self.assertIn("newer olssigo", str(caught.exception))


class Y15PageRemoved(Case):
    """A page that leaves the loaded list — its maps deleted, or moved out of every target loaded — gives
    `page_removed` once, on the load that saw it go. A first load and a load from the cache give none."""

    def setUp(self) -> None:
        super().setUp()
        self.server.add_group("grp_a", "A")
        self.server.add_group("grp_b", "B")
        self.one = self.server.put(url_of(1), body=map_v1(), group="grp_a")
        self.two = self.server.put(url_of(2), body=map_v1(), group="grp_a")

    @staticmethod
    def removed(lines: Any) -> List[Any]:
        return [e for e in lines.events if e.kind == "page_removed"]

    def line(self, url: str) -> Any:
        return self.server.pages[handle_of(url)]

    @staticmethod
    def urls(lines: Any) -> List[str]:
        return sorted(m.url for m in lines)

    def test_Y15_deleted(self) -> None:
        kit = self.kit()
        self.assertEqual(self.removed(kit.maps(group="grp_a")), [], "a first load gave page_removed")
        page_id = self.line(url_of(1))["page_id"]
        self.server.delete(handle_of(url_of(1)))
        later(self, past())
        with self.assertLogs("olssigo", "WARNING") as logs:
            lines = kit.maps(group="grp_a")
        (event,) = self.removed(lines)
        self.assertEqual((event.map_id, event.page_id), (self.one["meta"]["id"], page_id))
        self.assertEqual(event.data, {"reason": "deleted", "page_key": handle_of(url_of(1)), "url": url_of(1)})
        self.assertTrue(event.reasons)
        self.assertEqual(len([m for m in logs.output if "page_removed" in m]), 1, "not one warning line")
        self.assertEqual(self.urls(lines), [url_of(2)])
        self.assertEqual(kit.read(html_v1(), url_of(1)).verdict, "no_map")
        later(self, 2 * past())
        self.assertEqual(self.removed(kit.maps(group="grp_a")), [], "the same page was removed twice")

    def test_Y15_left_group(self) -> None:
        kit = self.kit()
        kit.maps(group="grp_a")
        self.server.move(handle_of(url_of(2)), "grp_b")
        later(self, past())
        (event,) = self.removed(kit.maps(group="grp_a"))
        self.assertEqual(event.data["reason"], "left_group")
        self.assertEqual(event.map_id, self.two["meta"]["id"])

    def test_Y15_moved_between_loaded_groups_is_not_removed(self) -> None:
        kit = self.kit()
        kit.maps(group="grp_a")
        kit.maps(group="grp_b")
        self.server.move(handle_of(url_of(2)), "grp_b")
        later(self, past())
        self.assertEqual(self.removed(kit.maps(group="grp_a")), [], "a page still in a loaded group was removed")

    def test_Y15_none_from_the_cache(self) -> None:
        self.kit().maps(group="grp_a")
        self.server.delete(handle_of(url_of(1)))
        self.server.stop()
        later(self, past())
        lines = self.kit().maps(group="grp_a")
        self.assertEqual([e.kind for e in lines.events], ["cached_maps"])

    def test_Y15_with_map_refreshed(self) -> None:
        kit = self.kit()
        kit.maps(group="grp_a")
        newer = self.server.put(url_of(2), body=map_v2(), extracted_at="2026-11-05T00:00:00Z", group="grp_a")
        self.server.delete(handle_of(url_of(1)))
        later(self, past())
        events = kit.maps(group="grp_a").events
        self.assertEqual(sorted(e.kind for e in events), ["map_refreshed", "page_removed"])
        (refreshed,) = [e for e in events if e.kind == "map_refreshed"]
        self.assertEqual(refreshed.data["map_id"], newer["meta"]["id"])

    def test_Y15_a_page_held_reads_no_map(self) -> None:
        olssigo_ = Connection(KEY, base_url=self.server.url, cache=self.folder)
        pages = olssigo_.group("grp_a")
        held = next(p for p in pages if p.url == url_of(1))
        self.server.delete(handle_of(url_of(1)))
        later(self, past())
        (event,) = [e for e in pages.refresh().events if e.kind == "page_removed"]
        self.assertEqual(event.data["reason"], "deleted")
        self.assertEqual(pages.find(url_of(1)), ())
        self.assertEqual(held.read(html_v1()).verdict, "no_map")


class Y11Docs(unittest.TestCase):

    def test_Y11_no_on_event_and_no_old_paths(self) -> None:
        root = PROJECT
        paths = sorted(os.path.join(root, n) for n in os.listdir(root) if n.endswith(".md"))
        folder = os.path.join(root, "examples")
        paths += [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if n.endswith(".py")]
        for path in paths:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            with self.subTest(os.path.basename(path)):
                for gone in ("on_event", "/v1/sdk/maps?", "/v1/sdk/groups"):
                    self.assertNotIn(gone, text)


if __name__ == "__main__":
    logging.getLogger("olssigo").addHandler(logging.NullHandler())
    unittest.main()
