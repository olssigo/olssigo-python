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
from unittest import mock
from typing import Any, List

from fake_server import DEFAULT_GROUP, FakeServer, KEY, handle_of, later, no_sleep
from support import PROJECT
from olssigo import DiskCache, LogLevel, MemoryCache, Olssigo, PageOptions, errors, settings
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
        self.server.add_group("grp_a", "A")
        self.server.add_group("grp_sub", "Sub", parent_id="grp_a")
        self.server.add_group("grp_b", "B")
        for i in range(250):
            group = ("grp_a", "grp_sub", "grp_b", None)[i % 4]
            self.server.put(url_of(i), body=map_v1(), group=group)
        kit = self.kit()
        lines = kit.maps()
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

    def test_Y02_one_sync_for_every_group(self) -> None:
        kit = self.kit()
        self.assertEqual(sorted(m.url for m in kit.maps(group="grp_a")), [url_of(1), url_of(2)], "with its subgroups")
        self.assertEqual([m.url for m in kit.maps(group="grp_b")], [url_of(3)])
        self.assertEqual([m.url for m in kit.maps(group="default")], [url_of(4)])
        self.assertEqual(len(kit.maps()), 4)
        self.assertEqual(self.syncs(), 1, "a group asked the server again")
        self.assertEqual({m.url: m.group for m in kit.maps()},
                         {url_of(1): "grp_a", url_of(2): "grp_sub", url_of(3): "grp_b", url_of(4): DEFAULT_GROUP})
        with self.assertRaises(ValueError) as caught:
            kit.maps(group="grp_nope")
        self.assertIn("grp_nope", str(caught.exception))
        self.assertEqual(self.syncs(), 1)


class Y03NextRun(Case):

    def test_Y03_another_process_then_a_new_page_then_a_move(self) -> None:
        self.server.add_group("grp_a", "A")
        self.server.put(A, body=map_v1(), alias="Notices")
        self.kit().maps()
        self.server.clear()
        kit = self.kit()                                                   # another process, the same folder
        self.assertEqual(len(kit.maps()), 1)
        self.assertEqual(self.paths(), [], "within the interval kept in the folder, with every file there")
        fresh = self.server.put(B, body=map_v1(), alias="Events")
        later(self, settings.SYNC_INTERVAL_SECONDS + 1)
        self.assertIn(B, [m.url for m in kit.maps()])
        self.assertEqual(self.syncs(), 1)
        self.assertEqual(self.server.batches(), [[fresh["meta"]["cause"]["job_id"]]], "only the new file")
        self.server.clear()
        self.server.move(handle_of(A), "grp_a")
        later(self, 2 * settings.SYNC_INTERVAL_SECONDS + 2)
        self.assertEqual([m.url for m in kit.maps(group="grp_a")], [A])
        self.assertEqual(self.paths(), ["/v1/sdk/sync"], "a move downloaded a file")
        self.assertEqual(kit.read(html_v1(), A).verdict, "ok")


class Y04WithoutTheFile(Case):

    def test_Y04_a_job_gone_before_the_batch(self) -> None:
        made = self.server.put(A, body=map_v1())
        kept = self.server.put(B, body=map_v1())
        self.server.drop_file(made["meta"]["cause"]["job_id"])           # deleted between the list and the batch
        kit = self.kit()
        self.assertEqual([m.url for m in kit.maps()], [B], "a missing job leaves the list")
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
        lines = kit.maps()
        self.assertEqual(len(lines), 2)
        jobs = [small["meta"]["cause"]["job_id"], large["meta"]["cause"]["job_id"]]
        self.assertEqual(self.server.batches(), [jobs, jobs[1:]], "the rest goes in the next batch")
        self.assertEqual(kit.read(html_v1(), B).map_id, large["meta"]["id"])
        self.assertEqual(self.server.bodies_fetched(), [])


class Y05NoAnswer(Case):

    def test_Y05_the_cache_with_cached_maps(self) -> None:
        self.server.put(A, body=map_v1())
        self.kit().maps()
        self.server.stop()
        later(self, settings.SYNC_INTERVAL_SECONDS + 1)
        with self.assertLogs("olssigo", "WARNING") as logs:
            lines = self.kit().maps()
        self.assertEqual(len(lines), 1)
        self.assertEqual([e.kind for e in lines.events], ["cached_maps"])
        self.assertEqual(len([m for m in logs.output if "cached_maps" in m]), 1)

    def test_Y05_nothing_cached(self) -> None:
        self.server.stop()
        with self.assertRaises(ServerUnavailable):
            self.kit().maps()


class Y06OldFiles(Case):

    def test_Y06_the_old_list_files_go(self) -> None:
        self.server.put(A, body=map_v1())
        kit = self.kit()
        account = hashlib.sha256(f"{self.server.url}\n{KEY}".encode("utf-8")).hexdigest()[:20]
        old = DiskCache(self.folder)
        for name in ("list-all", "list-group-grp_a-sub", "groups"):
            old.put(f"accounts/{account}/{name}", {"layout": 1, "pages": {"not a key": {}}})
        old.put(f"accounts/{account}/lists", {"names": ["all", "group-grp_a-sub"]})
        self.assertEqual(len(kit.maps()), 1)
        left = sorted(os.listdir(os.path.join(self.folder, "accounts", account)))
        self.assertEqual(left, ["sync.json"])


class Y07NoOnEvent(Case):

    def test_Y07_on_event_is_not_an_argument(self) -> None:
        self.server.put(A, body=map_v1(), alias="Notices")
        with self.assertRaises(TypeError):
            self.kit(on_event=print)
        with self.assertRaises(TypeError):
            PageOptions("Notices", on_event=print)                           # type: ignore[call-arg]
        kit = self.kit()
        with self.assertRaises(TypeError):
            kit.read(html_v1(), A, on_event=print)                           # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            kit.rebuild(captured(html_v2(), url=A), on_event=print)          # type: ignore[call-arg]


class Y08PageEvents(Case):

    def setUp(self) -> None:
        super().setUp()
        self.server.put(A, body=map_v2(), extracted_at="2026-10-01T00:00:00Z", alias="Notices")  # a spare that fits v2
        self.server.put(A, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        self.page_id = self.server.pages[handle_of(A)]["page_id"]

    def test_Y08_the_read_carries_its_events(self) -> None:
        kit = self.kit()
        kit.maps()
        stale = kit.read(html_v2(), A, spares=False)
        (event,) = [e for e in stale.events if e.kind == "stale"]
        self.assertEqual((event.page_id, event.alias), (self.page_id, "Notices"))
        self.assertIn("stale", [e["kind"] for e in stale.to_dict()["events"]])
        self.assertEqual(json.loads(stale.to_json())["events"], stale.to_dict()["events"])
        spare = kit.read(html_v2(), A)
        self.assertIn("spare_used", [e.kind for e in spare.events])
        self.assertEqual(kit.read(html_v1(), A).events, [], "a page that fits has no events")
        with self.assertRaises(errors.MapStale) as caught:
            kit.read(html_v2(), A, spares=False, raise_on=("stale",))
        self.assertIn("stale", [e.kind for e in caught.exception.result.events])

    def test_Y08_a_map_file_has_no_page(self) -> None:
        page = self.kit().read(html_v2(), A, map=map_v1())
        (event,) = [e for e in page.events if e.kind == "stale"]
        self.assertEqual((event.page_id, event.alias), (None, None))
        self.assertNotIn("result", event.to_dict())


class Y09RebuildEvents(Case):

    def test_Y09_replaced_skipped_reverted(self) -> None:
        self.server.put(A, body=map_v1(), alias="Notices")
        self.server.rescan_builder = lambda body, current: map_v2()
        kit = self.kit(auto_replace=True)
        kit.maps()
        replaced = kit.rebuild(captured(html_v2(), url=A))
        self.assertEqual(replaced.status, "replaced")
        (event,) = [e for e in replaced.events if e.kind == "map_replaced"]
        self.assertIn("key_changes", event.data)
        self.assertIn("map_replaced", [e["kind"] for e in replaced.to_dict()["events"]])
        self.server.rescans_on = False
        skipped = kit.rebuild(captured(html_v2(), url=A))
        self.assertEqual(skipped.status, "skipped")
        self.assertIn("rescan_skipped", [e.kind for e in skipped.events])
        self.server.rescans_on = True
        back = kit.revert(A)
        self.assertIn("map_reverted", [e.kind for e in back.events])
        self.assertIn("map_reverted", [e["kind"] for e in back.to_dict()["events"]])


class Y10Logs(Case):

    def test_Y10_logs_by_level_and_events_either_way(self) -> None:
        self.server.put(A, body=map_v1(), alias="Notices")
        kit = self.kit()
        kit.maps()
        with self.assertLogs("olssigo", "WARNING") as logs:
            page = kit.read(html_v2(), A, spares=False)
        self.assertTrue(any(" stale Notices" in m for m in logs.output))
        self.assertIn("stale", [e.kind for e in page.events])
        quiet = self.kit(log_level=LogLevel.OFF, cache=MemoryCache())
        quiet.maps()
        with self.assertNoLogs("olssigo", "DEBUG"):
            page = quiet.read(html_v2(), A, spares=False)
        self.assertIn("stale", [e.kind for e in page.events])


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
        lines = self.kit(cache=MemoryCache()).maps()
        self.assertEqual(len(lines), 2000)
        self.assertEqual(len({m.url for m in lines}), 2000)
        self.assertEqual(self.syncs(), 8, "seven answers and one refused sync")
        self.assertIn(mock.call(60.0), self.sleep.call_args_list, "the 429 was not waited out")
        self.assertLessEqual(60.0, settings.RETRY_AFTER_MAX_SECONDS)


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
