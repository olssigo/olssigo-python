"""A rebuild fixes only the units that do not read the page: what is sent (`units` — keys only), what is not sent at
all (`not_broken` · `blocked` · `already_tried`), the check of a candidate that fixed only some units (`kept` must
read as before; a fix that still does not read, or drops a field key with `same_keys`, is left out and the candidate is
asked for once more `without` it), and the mark a rebuild leaves on a unit it could not fix (`unrepaired_at`)."""

from __future__ import annotations

import copy
import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from fake_server import FakeServer, KEY, handle_of, no_sleep
from gathered import gathered
from olssigo import (AutoReplace, LeftOutReason, MemoryCache, Olssigo, PageOptions, RebuildReason, RebuildUnit,
                     Verdict)
from world import URL, captured, html_challenge, html_v1, html_v2, map_v1, map_v2

LIST = "job_7f3a.list_0"
REC = "job_7f3a.rec_0"


def two(m):
    """A map with two units: the board's list and the heading as a single record (`section > h2`)."""
    m = copy.deepcopy(m)
    m["extract"]["records"] = [{"record_id": "rec_0", "key": REC, "selector": "section > h2", "fields": [
        {"key": "title", "selector": ":self", "type": "TEXT", "attr": "text", "is_hidden": False, "subtype": None,
         "role": None, "votes": None, "margin": None, "inferred": True}], "headings": [], "actions": [],
        "name": None, "renamed": False, "off": False}]
    m["meta"]["baseline"]["units"]["rec_0"] = {"match_count": 1, "fields": {"title": {"match_rate": 1}}}
    return m


def nothing(m):
    """The model found nothing on the page."""
    m = copy.deepcopy(m)
    m["extract"] = {"lists": [], "records": []}
    m["meta"]["baseline"]["units"] = {}
    return m


def no_heading(html: str) -> str:
    return html.replace("<h2>", "<h3>").replace("</h2>", "</h3>")


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.sleep = no_sleep(self)
        self.events: list = []
        self.human = self.server.put(URL, body=two(map_v1()), extracted_at="2026-11-01T00:00:00Z")
        self.server.rescan_dedupe = False

    def kit(self, **kw) -> Olssigo:
        kw.setdefault("rebuild_every", None)              # these tests rebuild one page many times
        kit = gathered(Olssigo(KEY, base_url=self.server.url, cache=MemoryCache(), **kw), self.events)
        kit.maps(group="default")
        return kit

    def builds(self, candidate) -> None:
        self.server.rescan_builder = lambda body, current: candidate

    def posts(self) -> int:
        return len(self.server.rescan_bodies)

    def event(self, kind: str):
        found = [e for e in self.events if e.kind == kind]
        self.assertTrue(found, f"no {kind} event in {[e.kind for e in self.events]}")
        return found[-1]

    def current(self, kit: Olssigo):
        (line,) = kit.maps(group="default")
        return self.server.bodies[line.job_id]


class R01WhatIsSent(Case):

    def test_R01_a_page_every_unit_reads_is_not_sent_even_with_force(self) -> None:
        kit = self.kit()
        for force in (False, True):
            with self.subTest(force=force):
                result = kit.rebuild(captured(html_v1()), force=force)
                self.assertEqual((result.status, result.reason), ("skipped", RebuildReason.NOT_BROKEN))
        self.assertEqual(self.posts(), 0, "no request")
        e = self.event("rescan_skipped")
        self.assertEqual(e.data, {"reason": "not_broken"})
        self.assertEqual(e.reasons, ("every unit reads the captured page — nothing to rebuild",))

    def test_R01_only_the_keys_of_the_units_that_do_not_read(self) -> None:
        self.kit().rebuild(captured(html_v2(header="secret-heading-7f3a")))
        (body,) = self.server.rescan_bodies
        self.assertEqual(body["units"], [LIST], "the heading reads — only the list is sent to be fixed")
        sent = json.dumps(body)
        for word in ("no records matched", "stale", "secret-heading-7f3a", "record_count"):
            self.assertNotIn(word, sent)

    def test_R01_both_units_when_both_do_not_read(self) -> None:
        self.kit().rebuild(captured(no_heading(html_v2())))
        self.assertEqual(self.server.rescan_bodies[-1]["units"], [LIST, REC])

    def test_R01_a_block_screen_is_not_sent_even_with_force(self) -> None:
        kit = self.kit()
        for force in (False, True):
            with self.subTest(force=force):
                result = kit.rebuild(captured(html_challenge()), force=force)
                self.assertEqual((result.status, result.reason), ("skipped", RebuildReason.BLOCKED))
        self.assertEqual(self.posts(), 0)
        e = self.event("rescan_skipped")
        self.assertEqual(e.data, {"reason": "blocked"})
        self.assertTrue(e.reasons[0].startswith("the captured page is a block screen (bot protection appeared)"))

    def test_R01_a_unit_turned_off_since_maps_is_map_changed(self) -> None:
        """The server's map no longer reads a unit this SDK sends (turned off in the extension after `maps()`):
        the server answers 422 naming `units` → `skipped` / `map_changed`, not an exception."""
        kit = self.kit()
        body = self.server.bodies[self.human["meta"]["cause"]["job_id"]]
        body["extract"]["lists"][0]["sets"][0]["off"] = True             # in the extension, without a new map id
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", RebuildReason.MAP_CHANGED))
        e = self.event("rescan_skipped")
        self.assertEqual(e.data, {"reason": "map_changed"})
        self.assertEqual(e.reasons, ("the server's map of this page changed since maps() (a unit turned off or "
                                     "rescanned in the extension) — call maps() again",))
        self.assertIsNone(result.retry_at)


class R02Repair(Case):

    def test_R02_only_the_unit_that_did_not_read_is_fixed(self) -> None:
        self.builds(two(map_v2()))
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "replaced", result)
        self.assertEqual(result.units, {LIST: RebuildUnit.REPAIRED, REC: RebuildUnit.KEPT})
        self.assertEqual(result.left_out, {})
        self.assertEqual(result.to_dict()["units"], {LIST: "repaired", REC: "kept"})
        page = kit.read(html_v2(), URL)
        self.assertEqual(page.verdict, Verdict.OK)
        self.assertEqual(self.current(kit)["extract"]["records"], self.human["extract"]["records"],
                         "the unit that read is the previous map's")

    def test_R02_another_process_checks_it_with_the_ticket(self) -> None:
        self.builds(None)
        self.server.rescan_builder = None                                # not finished yet
        first = self.kit().rebuild(captured(html_v2()))
        self.assertEqual(first.status, "pending")
        self.server.finish_rescan(first.ticket["id"], two(map_v2()))
        elsewhere = self.kit(auto_replace=AutoReplace.ALWAYS)
        done = elsewhere.rebuild_result(json.loads(json.dumps(first.ticket)), captured=captured(html_v2()))
        self.assertEqual(done.status, "replaced", done)
        self.assertEqual(done.units, {LIST: RebuildUnit.REPAIRED, REC: RebuildUnit.KEPT})

    def test_R02_a_candidate_built_whole_has_no_marks(self) -> None:
        self.builds(two(map_v2()))
        result = self.kit(auto_replace=AutoReplace.ALWAYS).rebuild(captured(no_heading(html_v2())))
        self.assertEqual(self.server.rescan_bodies[-1]["units"], [LIST, REC])
        self.assertIsNone(result.units, "every unit did not read — built anew, checked whole")
        self.assertEqual(result.to_dict()["units"], None)

    def test_R02_a_kept_unit_that_reads_otherwise_is_rejected_and_declined(self) -> None:
        self.builds(two(map_v2()))
        built = self.server._built

        def broken(r, without=()):
            out, marks = built(r, without)
            out = copy.deepcopy(out)
            out["extract"]["records"][0]["selector"] = "section > h9"   # assembled wrong
            return out, marks
        self.server._built = broken
        result = self.kit(auto_replace=AutoReplace.ALWAYS).rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("rejected", RebuildReason.CHECK))
        self.assertEqual(len(self.server.declined()), 1)
        e = self.event("rescan_rejected")
        self.assertEqual(e.data["units"], [REC])


class R03LeftOut(Case):

    def asks(self) -> list:
        return [r.query.get("without") for r in self.server.seen("/v1/sdk/rescans/") if r.method == "GET"]

    def test_R03_a_fix_that_still_does_not_read_is_left_out(self) -> None:
        wrong = two(map_v2())
        wrong["extract"]["lists"][0]["sets"][0]["record_selector"] = "div.nope"
        self.builds(wrong)
        result = self.kit(auto_replace=AutoReplace.ALWAYS).rebuild(captured(html_v2()))
        self.assertEqual(result.status, "replaced", result)
        self.assertEqual(result.left_out, {LIST: LeftOutReason.NOT_READ})
        self.assertEqual(result.units, {LIST: RebuildUnit.UNREPAIRED, REC: RebuildUnit.KEPT})
        self.assertEqual(self.posts(), 1, "the model ran once")
        self.assertEqual(self.asks(), [None, LIST], "asked once more, without the fix")
        self.assertEqual([p.get("without") for p in self.server.adopt_payloads()], [[LIST]])
        e = self.event("rescan_left_out")
        self.assertEqual(e.data["left_out"], {LIST: "not_read"})
        self.assertEqual(e.reasons, (f"{LIST}: the fix still does not read the page",))
        adopted = self.current(self.kit())
        self.assertEqual(adopted["extract"]["lists"], self.human["extract"]["lists"], "the unit stays as it was")
        self.assertTrue(adopted["meta"]["baseline"]["units"]["set_0"]["unrepaired_at"].endswith("Z"))

    def test_R03_same_keys_leaves_out_a_fix_that_drops_a_field(self) -> None:
        lost = two(map_v2())
        lost["extract"]["lists"][0]["sets"][0]["fields"].pop()           # the fix lost the date field
        self.builds(lost)
        same = self.kit(auto_replace=AutoReplace.SAME_KEYS).rebuild(captured(html_v2()))
        self.assertEqual(same.status, "replaced", same)
        self.assertEqual(same.left_out, {LIST: LeftOutReason.KEYS_LOST})
        self.assertEqual(same.units[LIST], RebuildUnit.UNREPAIRED)
        self.assertEqual(self.event("rescan_left_out").reasons,
                         (f"{LIST}: the fix drops field keys (auto_replace=same_keys)",))
        # then by hand: `always`, past the mark with force=True — the fix is taken
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        self.assertEqual(kit.rebuild(captured(html_v2())).reason, RebuildReason.ALREADY_TRIED)
        forced = kit.rebuild(captured(html_v2()), force=True)
        self.assertEqual(forced.status, "replaced", forced)
        self.assertEqual(forced.units, {LIST: RebuildUnit.REPAIRED, REC: RebuildUnit.KEPT})
        self.assertEqual(forced.left_out, {})

    def test_R03_never_is_ready_and_the_adopt_carries_without(self) -> None:
        wrong = two(map_v2())
        wrong["extract"]["lists"][0]["sets"][0]["record_selector"] = "div.nope"
        self.builds(wrong)
        kit = self.kit()
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "ready")
        self.assertEqual(self.server.adopt_payloads(), [], "not adopted by itself")
        self.assertIsNone(kit.read(html_v2(), URL).units[0].unrepaired_at, "the map is not changed yet")
        adopted = kit.adopt(result)
        self.assertEqual(adopted.status, "replaced")
        self.assertEqual(adopted.left_out, {LIST: LeftOutReason.NOT_READ})
        self.assertEqual([p.get("without") for p in self.server.adopt_payloads()], [[LIST]])
        self.assertIsNotNone(kit.read(html_v2(), URL).units[0].unrepaired_at, "adopted — the mark shows")


class R04Marks(Case):
    """A unit a rebuild could not fix is marked; the next rebuild of the same screen is not sent."""

    def mark(self, kit: Olssigo) -> datetime:
        self.builds(nothing(map_v2()))                                  # the model found nothing
        result = kit.rebuild(captured(no_heading(html_v1())))
        self.assertEqual(result.status, "replaced", result)
        self.assertEqual(result.units, {LIST: RebuildUnit.KEPT, REC: RebuildUnit.UNREPAIRED})
        (unit,) = [u for u in kit.read(html_v1(), URL).units if u.list_key == REC]
        return unit.unrepaired_at

    def test_R04_an_empty_rebuild_is_not_a_failure_and_the_loop_stops(self) -> None:
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        at = self.mark(kit)
        self.assertEqual(at.tzinfo, timezone.utc)
        before = len(self.server.seen())
        again = kit.rebuild(captured(no_heading(html_v1())))
        self.assertEqual((again.status, again.reason), ("skipped", RebuildReason.ALREADY_TRIED))
        self.assertEqual(len(self.server.seen()), before, "no request at all")
        self.assertEqual(again.retry_at, at + timedelta(days=30))
        e = self.event("rescan_skipped")
        self.assertEqual(e.data, {"reason": "already_tried", "retry_at": again.to_dict()["retry_at"],
                                  "units": [REC]})
        self.assertEqual(e.reasons, ("every unit that does not read was tried by a rebuild that could not fix it "
                                     f"(unrepaired_at) — next from {again.to_dict()['retry_at']}, or pass "
                                     "force=True",))
        page = kit.read(no_heading(html_v1()), URL)
        self.assertEqual(page.verdict, Verdict.STALE, "the mark changes no verdict")

    def test_R04_force_a_lapsed_mark_or_a_new_break_goes(self) -> None:
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        self.mark(kit)
        posts = self.posts()
        self.assertEqual(kit.rebuild(captured(no_heading(html_v1())), force=True).status, "replaced")
        self.assertEqual(self.posts(), posts + 1)
        (unit,) = [u for u in kit.read(html_v1(), URL).units if u.list_key == REC]
        later = unit.unrepaired_at + timedelta(days=30)                  # the forced rebuild renewed the mark
        with mock.patch("olssigo.rebuilding.utc_now", return_value=later):
            kit.rebuild(captured(no_heading(html_v1())))
        self.assertEqual(self.posts(), posts + 2, "exactly retry_unrepaired_every later — it goes")
        kit.rebuild(captured(no_heading(html_v2())))                       # the list stopped reading too
        self.assertEqual(self.server.rescan_bodies[-1]["units"], [LIST, REC], "the marked unit goes along")

    def test_R04_the_settings(self) -> None:
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        self.mark(kit)
        off = self.kit(retry_unrepaired_every=None)
        result = off.rebuild(captured(no_heading(html_v1())))
        self.assertEqual((result.reason, result.retry_at), (RebuildReason.ALREADY_TRIED, None))
        self.assertIn("retry_unrepaired_every is off, pass force=True", self.event("rescan_skipped").reasons[0])
        page_id = self.server.pages[handle_of(URL)]["page_id"]
        anytime = self.kit(pages=[PageOptions(page_id, retry_unrepaired_every=0)])
        posts = self.posts()
        anytime.rebuild(captured(no_heading(html_v1())))
        self.assertEqual(self.posts(), posts + 1, "the page's PageOptions win")
        self.assertEqual(Olssigo(KEY).retry_unrepaired_every, 30 * 24 * 60 * 60.0)
        self.assertEqual(Olssigo(KEY, retry_unrepaired_every=timedelta(hours=1)).retry_unrepaired_every, 3600.0)
        for bad, error in ((-1, ValueError), ("30d", TypeError), (True, TypeError)):
            with self.subTest(bad=bad), self.assertRaises(error):
                Olssigo(KEY, retry_unrepaired_every=bad)
        with self.assertRaises(ValueError):
            PageOptions("Board", retry_unrepaired_every=-1)

    def test_R04_the_mark_shows_and_changes_no_verdict(self) -> None:
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        at = self.mark(kit)
        marked = self.current(kit)
        plain = copy.deepcopy(marked)
        plain["meta"]["baseline"]["units"]["rec_0"].pop("unrepaired_at")
        for html in (html_v1(), no_heading(html_v1()), html_v2()):
            a, b = kit.read(html, URL, map=marked), kit.read(html, URL, map=plain)
            self.assertEqual((a.verdict, a.reasons, a.reason_kinds), (b.verdict, b.reasons, b.reason_kinds))
        page = kit.read(html_v1(), URL, map=marked)
        self.assertEqual([u.unrepaired_at for u in page.units], [None, at])
        self.assertEqual([s.get("unrepaired_at") for s in page.to_dict()["single_records"]],
                         [at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"])
        self.assertIsNone(page.to_dict()["lists"][0]["unrepaired_at"])
        schema = kit.schema(marked)
        self.assertEqual([u.unrepaired_at for u in schema.units], [None, at])
        self.assertEqual(schema.to_dict()["units"][1]["unrepaired_at"], page.to_dict()["single_records"][0]
                         ["unrepaired_at"])


class R05Chosen(Case):
    """`rebuild(units=…)`: the caller picks the units — sent as they are."""

    def test_R05_a_unit_that_reads_is_rebuilt_and_the_rest_stays(self) -> None:
        self.builds(two(map_v2()))
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        (rec,) = [u for u in kit.schema(URL).units if u.list_key == REC]
        result = kit.rebuild(captured(html_v2()), units=[rec])          # the heading reads; the list does not
        self.assertEqual(self.server.rescan_bodies[-1]["units"], [REC])
        self.assertEqual(result.status, "replaced", result)
        self.assertEqual(result.units, {LIST: RebuildUnit.KEPT, REC: RebuildUnit.REPAIRED},
                         "the list was not chosen — it stays, stale")
        self.assertEqual(kit.read(html_v2(), URL).verdict, Verdict.STALE)

    def test_R05_every_unit_is_the_whole_map(self) -> None:
        self.builds(two(map_v2()))
        result = self.kit(auto_replace=AutoReplace.ALWAYS).rebuild(captured(html_v1()), units=[LIST, REC])
        self.assertEqual(self.server.rescan_bodies[-1]["units"], [LIST, REC])
        self.assertIsNone(result.units, "built anew")

    def test_R05_a_marked_unit_goes_and_the_interval_holds(self) -> None:
        self.builds(nothing(map_v2()))
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        kit.rebuild(captured(no_heading(html_v1())))
        self.assertEqual(kit.rebuild(captured(no_heading(html_v1()))).reason, RebuildReason.ALREADY_TRIED)
        posts = self.posts()
        self.assertEqual(kit.rebuild(captured(no_heading(html_v1())), units=[REC]).status, "replaced")
        self.assertEqual(self.posts(), posts + 1, "the mark does not hold a chosen unit back")
        daily = self.kit(rebuild_every=timedelta(days=1))
        result = daily.rebuild(captured(html_v1()), units=[LIST])
        self.assertEqual((result.status, result.reason), ("skipped", RebuildReason.INTERVAL))
        posts = self.posts()
        self.assertNotEqual(daily.rebuild(captured(html_v1()), units=[LIST], force=True).status, "skipped")
        self.assertEqual(self.posts(), posts + 1, "force passes the interval")

    def test_R05_a_block_screen_is_not_sent(self) -> None:
        result = self.kit().rebuild(captured(html_challenge()), units=[LIST, REC], force=True)
        self.assertEqual((result.status, result.reason), ("skipped", RebuildReason.BLOCKED))
        self.assertEqual(self.posts(), 0)

    def test_R05_what_units_takes(self) -> None:
        kit = self.kit()
        for bad, error in (([], ValueError), (LIST, TypeError), ({LIST: 1}, TypeError), ([3], TypeError)):
            with self.subTest(bad=bad), self.assertRaises(error):
                kit.rebuild(captured(html_v2()), units=bad)
        with self.assertRaises(ValueError) as caught:
            kit.rebuild(captured(html_v2()), units=["job_x.list_0"])
        self.assertIn("'job_x.list_0' is not a unit this map reads", str(caught.exception))
        self.assertEqual(self.posts(), 0)


if __name__ == "__main__":
    unittest.main()
