"""When the SDK talks to the server, where it keeps maps and what it logs: only `maps()` loads (the page list, and
the map files of the groups asked for); a read never asks the server.
"""

from __future__ import annotations

import logging
import os
import stat
import sys
import tempfile
import unittest
from typing import Any, List
from unittest import mock

import olssigo
from fake_server import DEFAULT_GROUP, FakeServer, KEY, handle_of, later, no_sleep
from support import PROJECT
from gathered import gathered
from olssigo import LogLevel, MemoryCache, Olssigo, PageOptions, settings
from olssigo.client import urllib_transport
from world import captured, html_v1, html_v2, map_v1, map_v2

A = "https://board.example/list"
B = "https://board.example/notice"
C = "https://city.example/news"


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.sleep = no_sleep(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = os.path.join(self.tmp.name, "cache")
        self.events: List[Any] = []
        self.a = self.server.put(A, body=map_v1(), extracted_at="2026-11-01T00:00:00Z", alias="Notices")
        self.b = self.server.put(B, body=map_v1(), extracted_at="2026-11-02T00:00:00Z", alias="Events")

    def kit(self, **kw: Any) -> Olssigo:
        kw.setdefault("cache", self.folder)
        return gathered(Olssigo(KEY, base_url=self.server.url, **kw), self.events)

    def calls(self) -> List[str]:
        return [r.path for r in self.server.seen()]

    def lists(self) -> int:
        return sum(1 for p in self.calls() if p == "/v1/sdk/sync")

    def files(self) -> List[str]:
        out = []
        for here, _, names in os.walk(self.folder):
            out += [os.path.join(here, n) for n in names]
        return out


class L01SettingsOnly(Case):

    def test_L01_no_group_no_network_no_disk(self) -> None:
        with self.assertRaises(TypeError):
            Olssigo(KEY, group="grp_city")                                # type: ignore[call-arg]
        self.kit(pages=[PageOptions("Notices")], log_level=LogLevel.INFO)
        self.assertEqual(self.calls(), [])
        self.assertFalse(os.path.exists(self.folder), "making an Olssigo wrote to disk")


class L02MapsLoadsOnce(Case):

    def test_L02_one_list_and_every_current_file_then_reads_are_free(self) -> None:
        kit = self.kit()
        lines = kit.maps(group="default")
        self.assertEqual(self.lists(), 1)
        self.assertEqual(sorted(self.server.batched),
                         sorted([self.a["meta"]["cause"]["job_id"], self.b["meta"]["cause"]["job_id"]]),
                         "every current file — in one batch")
        self.server.clear()
        for m in lines:
            self.assertEqual(kit.read(html_v1(), m.url, map=m).verdict, "ok")
        self.assertEqual(kit.read(html_v1(), A).verdict, "ok", "by the address — among the pages loaded")
        self.assertEqual(self.calls(), [], "read() called the server")
        later(self, settings.SYNC_INTERVAL_SECONDS + 600)
        kit.read(html_v1(), A)
        kit.fetch_plan(A)
        kit.schema(A)
        kit.map("Notices")
        kit.options("Events")
        self.assertEqual(self.calls(), [], "a read five minutes later called the server")


class L03Groups(Case):

    def setUp(self) -> None:
        super().setUp()
        self.server.add_group("grp_a", "A")
        self.server.add_group("grp_b", "B")
        self.server.move(handle_of(A), "grp_a")
        self.c = self.server.put(C, body=map_v1(), group="grp_b", alias="City")

    def test_L03_a_group_then_another(self) -> None:
        kit = self.kit()
        first = kit.maps(group="grp_a")
        self.assertEqual([(m.url, m.group) for m in first], [(A, "grp_a")])
        second = kit.maps(group="grp_b")
        self.assertEqual([(m.url, m.group) for m in second], [(C, "grp_b")])
        self.assertEqual(self.lists(), 2, "one list per group — no change request within the interval")
        self.server.clear()
        self.assertEqual(kit.read(html_v1(), A).verdict, "ok")
        self.assertEqual(kit.read(html_v1(), C).verdict, "ok")
        self.assertEqual(kit.read(html_v1(), B).verdict, "no_map", "the default group was not loaded")
        self.assertNotIn("map_not_loaded", [e.kind for e in self.events], "a page not loaded has no line")
        self.assertEqual(kit.map("City")["meta"]["id"], self.c["meta"]["id"])
        self.assertEqual(self.calls(), [])
        self.assertEqual([m.group for m in kit.maps(group="default")], [DEFAULT_GROUP])
        self.assertEqual(self.calls(), ["/v1/sdk/sync", "/v1/sdk/maps/batch"], "the default group's list and file")
        self.assertEqual(kit.read(html_v1(), B).verdict, "ok")


    def test_L03_a_group_by_its_name(self) -> None:
        """A name one group alone has loads that group (case aside), as its id does; a name more than one group has, or
        no group has, is a `ValueError` that says to pass the id."""
        kit = self.kit()
        self.assertEqual([(m.url, m.group) for m in kit.maps(group="a")], [(A, "grp_a")], "by the name")
        self.assertEqual([m.url for m in kit.maps(group="grp_a")], [A], "the name and the id are one group")
        self.assertEqual(self.server.first_lists()[0], {"group": "a"}, "the name goes to the server as given")
        self.server.add_group("grp_sub", "News", "grp_a")
        self.server.add_group("grp_top", "news")
        with self.assertRaises(ValueError) as twice:
            kit.maps(group="NEWS")
        self.assertIn("more than one group is named 'NEWS'", str(twice.exception))
        self.assertIn("pass the group id", str(twice.exception))
        with self.assertRaises(ValueError) as none:
            kit.maps(group="no such group")
        self.assertIn("no group 'no such group'", str(none.exception))
        self.assertEqual([m.url for m in kit.maps(group="grp_a")], [A], "a refused name left the loaded group alone")


class L04MapsAgain(Case):

    def test_L04_what_changed_only(self) -> None:
        kit = self.kit()
        kit.maps(group="default")
        self.server.clear()
        self.assertEqual(len(kit.maps(group="default")), 2)
        self.assertEqual(self.calls(), [], "asked again within the interval")
        edited = self.server.edit(handle_of(B))
        fresh = self.server.put(C, body=map_v1(), alias="City")
        later(self, settings.SYNC_INTERVAL_SECONDS + 1)
        lines = kit.maps(group="default")
        self.assertEqual(self.lists(), 1)
        self.assertEqual(sorted(self.server.batches()[-1]),
                         sorted([edited["meta"]["cause"]["job_id"], fresh["meta"]["cause"]["job_id"]]))
        self.assertEqual(self.server.bodies_fetched(), [])
        self.assertIn(C, [m.url for m in lines], "a page scanned since is listed")


class L05AnotherProcess(Case):

    def test_L05_the_same_folder(self) -> None:
        self.kit().maps(group="default")
        self.server.clear()
        self.assertEqual(len(self.kit().maps(group="default")), 2)
        self.assertEqual(self.calls(), [], "the interval and the files are in the folder — nothing asked")
        later(self, settings.SYNC_INTERVAL_SECONDS + 1)
        self.assertEqual(len(self.kit().maps(group="default")), 2)
        self.assertEqual(self.calls(), ["/v1/sdk/sync"], "what changed — once, no files")


class L06WithoutMaps(Case):

    def test_L06_a_read_before_maps_asks_nothing(self) -> None:
        kit = self.kit()
        self.assertEqual(kit.read(html_v1(), A).verdict, "no_map")
        self.assertIsNone(kit.fetch_plan(A))
        self.assertIsNone(kit.map(A))
        self.assertIsNone(kit.capture_script(A))
        self.assertEqual(self.calls(), [], "nothing loaded — and nothing asked")
        kit.maps(group="default")
        self.server.clear()
        self.assertEqual(kit.read(html_v1(), A).verdict, "ok")
        kit.read(html_v1(), B, map="Events")
        self.assertEqual(self.calls(), [])

    def test_L06_by_page_id_and_by_alias(self) -> None:
        page_id = self.server.pages[handle_of(B)]["page_id"]
        for given in (page_id, "Events"):
            with self.subTest(given):
                kit = self.kit(cache=MemoryCache())
                self.assertEqual(kit.read(html_v1(), "https://elsewhere.example/", map=given).verdict, "no_map")
                kit.maps(group="default")
                self.server.clear()
                self.assertEqual(kit.read(html_v1(), "https://elsewhere.example/", map=given).map_id,
                                 self.b["meta"]["id"])
                self.assertEqual(self.calls(), [])


class L07Stale(Case):

    def test_L07_a_page_that_stopped_fitting_asks_nothing(self) -> None:
        self.server.put(A, body=map_v2(), extracted_at="2026-10-01T00:00:00Z")      # a spare that fits v2
        kit = self.kit()
        kit.maps(group="default")
        self.server.clear()
        page = kit.read(html_v2(), A)
        self.assertEqual(page.map_role, "spare")
        self.assertEqual(self.calls(), [], "the spare's file came with maps()")


class L08CacheFolder(Case):

    def test_L08_the_default_folder(self) -> None:
        home = os.path.join(self.tmp.name, "home", ".olssigo")
        with mock.patch.object(settings, "CACHE_DIR", home):
            Olssigo(KEY, base_url=self.server.url).maps(group="default")
        self.assertTrue(any(n.endswith(".json") for _, _, names in os.walk(home) for n in names))

    def test_L08_a_folder_wins_and_memory_writes_nothing(self) -> None:
        home = os.path.join(self.tmp.name, "home", ".olssigo")
        with mock.patch.object(settings, "CACHE_DIR", home):
            self.kit().maps(group="default")
            self.kit(cache=MemoryCache()).maps(group="default")
        self.assertTrue(self.files())
        self.assertFalse(os.path.exists(home))

    def test_L08_an_unwritable_folder_falls_back_to_memory(self) -> None:
        blocker = os.path.join(self.tmp.name, "a-file")
        with open(blocker, "w") as handle:
            handle.write("x")
        kit = self.kit(cache=os.path.join(blocker, "cache"))
        with self.assertLogs("olssigo", "WARNING") as logs:
            self.assertEqual(len(kit.maps(group="default")), 2)
            self.assertEqual(kit.read(html_v1(), A).verdict, "ok")
            kit.maps(group="default")
        lines = [r.getMessage() for r in logs.records if "cache" in r.getMessage()]
        self.assertEqual(len(lines), 1, logs.output)
        self.assertIn("cache=", lines[0])

    @unittest.skipIf(sys.platform.startswith("win"), "no POSIX permissions")
    def test_L08_only_the_owner_reads(self) -> None:
        self.kit().maps(group="default")
        self.assertEqual(stat.S_IMODE(os.stat(self.folder).st_mode), 0o700)
        for path in self.files():
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600, path)
        for here, dirs, _ in os.walk(self.folder):
            for d in dirs:
                self.assertEqual(stat.S_IMODE(os.stat(os.path.join(here, d)).st_mode), 0o700)


class L09Retries(Case):

    def flaky(self, fail: int, how: str):
        seen = {"GET": 0, "POST": 0}

        def transport(method, url, headers, body, timeout):
            seen[method] = seen.get(method, 0) + 1
            if seen[method] <= fail:
                if how == "down":
                    raise OSError("connection refused")
                return 502, {}, b""
            return urllib_transport(method, url, headers, body, timeout)
        return transport, seen

    def test_L09_reads_are_tried_again(self) -> None:
        for how in ("down", "5xx"):
            with self.subTest(how):
                transport, seen = self.flaky(settings.SERVER_RETRIES, how)
                kit = self.kit(transport=transport, cache=MemoryCache())
                self.assertEqual(len(kit.maps(group="default")), 2)
                self.assertGreater(seen["GET"], settings.SERVER_RETRIES)

    def test_L09_posts_are_sent_once(self) -> None:
        kit = self.kit()
        kit.maps(group="default")
        transport, seen = self.flaky(99, "down")
        kit._wire._transport = transport
        result = kit.rebuild(captured(html_v2(), url=A))
        self.assertEqual((result.status, result.reason), ("skipped", "server"))
        self.assertEqual(seen["POST"], 1)

    def test_L09_no_answer_with_a_cache(self) -> None:
        kit = self.kit()
        kit.maps(group="default")
        transport, _ = self.flaky(99, "down")
        kit._wire._transport = transport
        later(self, settings.SYNC_INTERVAL_SECONDS + 1)
        self.assertEqual(len(kit.maps(group="default")), 2)
        self.assertIn("cached_maps", [e.kind for e in self.events])


class L10Logs(Case):

    def test_L10_each_event_at_its_level(self) -> None:
        self.assertEqual(settings.EVENT_LEVELS["rescan_failed"], "error")
        self.assertEqual(settings.EVENT_LEVELS["stale"], "warning")
        self.assertEqual(settings.EVENT_LEVELS["spare_used"], "info")
        self.assertEqual(set(settings.EVENT_LEVELS), {k.value for k in olssigo.EventKind})

    def test_L10_the_level_filters_and_the_events_are_all_there(self) -> None:
        self.server.put(A, body=map_v2(), extracted_at="2026-10-01T00:00:00Z")      # a spare: spare_used (info)
        for level, want in ((LogLevel.WARNING, {"stale"}), (LogLevel.INFO, {"stale", "spare_used"})):
            with self.subTest(level):
                self.events.clear()
                kit = self.kit(log_level=level, cache=MemoryCache(), spares=False)
                kit.maps(group="default")
                with self.assertLogs("olssigo", "INFO") as logs:
                    kit.read(html_v2(), A)                                # stale (no spares tried)
                    kit.read(html_v2(), A, spares=True)                  # spare_used
                kinds = {k for k in ("stale", "spare_used") if any(f" {k} " in m for m in logs.output)}
                self.assertEqual(kinds, want)
                self.assertTrue(any("Notices" in m for m in logs.output), "the line names the page (its alias)")
                self.assertLessEqual({"stale", "spare_used"}, {e.kind for e in self.events},
                                     "the calls' events are all there")

    def test_L10_off_is_silent(self) -> None:
        kit = self.kit(log_level=LogLevel.OFF)
        kit.maps(group="default")
        with self.assertNoLogs("olssigo", "DEBUG"):
            kit.read(html_v2(), A)
        self.assertIn("stale", [e.kind for e in self.events])

    def test_L10_a_handler_only_without_the_apps(self) -> None:
        logger, root = logging.getLogger("olssigo"), logging.getLogger()
        saved = (logger.handlers[:], root.handlers[:], logger.level, logger.propagate)
        self.addCleanup(lambda: (setattr(logger, "handlers", saved[0]), setattr(root, "handlers", saved[1]),
                                 logger.setLevel(saved[2]), setattr(logger, "propagate", saved[3])))
        logger.handlers, root.handlers = [], []
        kit = self.kit(log_level=LogLevel.INFO)
        kit.maps(group="default")
        kit.read(html_v2(), A)
        kit.read(html_v2(), A)
        self.assertEqual(len(logger.handlers), 1, "one handler for a script without logging")
        logger.handlers = []
        root.handlers = [logging.NullHandler()]                            # the app set logging up
        other = self.kit(log_level=LogLevel.INFO, cache=MemoryCache())
        other.maps(group="default")
        other.read(html_v2(), A)
        self.assertEqual(logger.handlers, [], "the SDK added a handler next to the app's")


class L11EventsSayThePage(Case):

    def test_L11_read_and_rebuild_events(self) -> None:
        self.server.rescan_builder = lambda body, current: map_v2()
        kit = self.kit(auto_replace=True)
        kit.maps(group="default")
        page_id = self.server.pages[handle_of(A)]["page_id"]
        kit.read(html_v2(), A, spares=False)
        result = kit.rebuild(captured(html_v2(), url=A))
        self.assertEqual(result.page_id, page_id)
        self.assertEqual(result.to_dict()["page_id"], page_id)
        mine = [e for e in self.events if e.kind in ("stale", "rescan_submitted", "map_replaced")]
        self.assertEqual({e.kind for e in mine}, {"stale", "rescan_submitted", "map_replaced"})
        for e in mine:
            self.assertEqual((e.page_id, e.alias), (page_id, "Notices"), e.kind)
            self.assertEqual((e.to_dict()["page_id"], e.to_dict()["alias"]), (page_id, "Notices"))

    def test_L11_a_map_file_has_no_page(self) -> None:
        kit = self.kit()
        kit.read(html_v2(), A, map=map_v1())
        (stale,) = [e for e in self.events if e.kind == "stale"]
        self.assertEqual((stale.page_id, stale.alias), (None, None))


class L12UnmatchedPageOptions(Case):

    def test_L12_not_for_a_group(self) -> None:
        """A group holds only some pages, so loading groups never warns — an alias may be in another one."""
        self.server.add_group("grp_a", "A")
        self.server.move(handle_of(A), "grp_a")
        kit = self.kit(pages=[PageOptions("Events"), PageOptions("Nowhere")])
        with self.assertLogs("olssigo", "WARNING") as logs:
            kit.maps(group="grp_a")
            later(self, settings.SYNC_INTERVAL_SECONDS + 1)
            kit.maps(group="default")
            logging.getLogger("olssigo").warning("end")
        self.assertEqual([m for m in logs.output if "PageOptions" in m], [])


class L13Docs(unittest.TestCase):

    def test_L13_readme_examples_docs(self) -> None:
        root = PROJECT
        paths = sorted(os.path.join(root, n) for n in os.listdir(root) if n.endswith(".md"))
        folder = os.path.join(root, "examples")
        paths += [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if n.endswith(".py")]
        for path in paths:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
            with self.subTest(os.path.basename(path)):
                self.assertNotIn("Olssigo(group=", text.replace(" ", ""))
                self.assertNotRegex(text, r"Olssigo\([^)]*\bgroup=")
        with open(os.path.join(root, "README.md"), encoding="utf-8") as handle:
            readme = handle.read()
        self.assertIn("## Requests to the server", readme)
        self.assertIn("~/.olssigo", readme)


if __name__ == "__main__":
    unittest.main()
