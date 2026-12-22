"""A rebuild that could not fix a list may add the one that took its place on the page (`RebuildUnit.ADDED`): the old
list stays as it was, the new one comes under a new key and says which it replaces. A page with a list no rebuild could
fix is never `ok` while that list does not read, and `reading.needs_rescan` says a person should scan it again."""

from __future__ import annotations

import unittest

from legacy import AutoReplace
from olssigo import LeftOutReason, RebuildReason, RebuildUnit, Verdict
from test_repair import LIST, REC, Case, no_heading, nothing, two
from world import URL, captured, html_challenge, html_v1, html_v2, map_v1, map_v2, map_v3

NEW = "job_9c1d.list_0"


def with_new(selector: str = "div.row"):
    """What the model found on the new layout: a list it could not match with the old one, in its place."""
    m = two(map_v3())
    (lst,) = m["extract"]["lists"]
    lst["list_id"], lst["sets"][0]["set_id"] = "list_1", "set_1"
    lst["sets"][0]["record_selector"] = selector
    bases = m["meta"]["baseline"]["units"]
    bases["set_1"] = dict(bases.pop("set_0"), replaces=LIST)
    return m


def neither(html: str) -> str:
    """The heading reads; no list does."""
    return html.replace('class="row"', 'class="gone"')


class AddedCase(Case):

    def added(self, **kw):
        """A kit whose page has the old list (marked), the heading and the list that replaced the old one."""
        self.builds(with_new())
        kit = self.kit(auto_replace=AutoReplace.ALWAYS, **kw)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "adopted", result)
        return kit, result


class A01TheRebuild(AddedCase):

    def test_A01_the_submit_says_it_takes_added_lists(self) -> None:
        self.added()
        self.assertIs(self.server.rescan_bodies[-1]["accept_added"], True)

    def test_A01_the_list_that_took_the_place_is_added(self) -> None:
        kit, result = self.added()
        self.assertEqual(result.units, {LIST: RebuildUnit.UNFIXED, REC: RebuildUnit.KEPT, NEW: RebuildUnit.ADDED})
        self.assertEqual(result.to_dict()["units"][NEW], "added")
        self.assertEqual(result.left_out, {})
        self.assertEqual(result.key_changes["lists"], {"kept": [LIST], "added": [NEW], "removed": []})
        self.assertEqual(self.current(kit)["extract"]["lists"][0], self.human["extract"]["lists"][0],
                         "the old list stays as it was")
        self.assertEqual({r["list_key"] for r in result.reading.rows()} - {REC}, {NEW})
        self.assertEqual(len(result.reading.rows(unit=NEW)), 3)

    def test_A01_never_is_ready_and_names_it(self) -> None:
        self.builds(with_new())
        result = self.kit().rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.units[NEW]), ("ready", RebuildUnit.ADDED))
        self.assertEqual(result.adopt().units[NEW], RebuildUnit.ADDED)

    def test_A01_core_kept_takes_it_too(self) -> None:
        self.builds(with_new())
        result = self.kit(auto_replace=AutoReplace.SAME_KEYS).rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.units[NEW]), ("adopted", RebuildUnit.ADDED),
                         "nothing is lost: the old list and its keys are still there")

    def test_A01_an_added_list_that_does_not_read_the_page_is_left_out(self) -> None:
        self.builds(with_new("div.nope"))
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "adopted", result)
        self.assertEqual(result.left_out, {NEW: LeftOutReason.NOT_READ})
        self.assertEqual(result.units, {LIST: RebuildUnit.UNFIXED, REC: RebuildUnit.KEPT})
        self.assertEqual([p.get("without") for p in self.server.adopt_payloads()], [[NEW]])
        self.assertEqual(self.event("rebuild_left_out").reasons, (f"{NEW}: the added list does not read the page",))
        self.assertEqual([lst["key"] for lst in self.current(kit)["extract"]["lists"]], [LIST])

    def test_A01_a_server_that_names_none(self) -> None:
        self.server.says_added = False
        self.builds(nothing(map_v2()))
        result = self.kit(auto_replace=AutoReplace.ALWAYS).rebuild(captured(html_v2()))
        self.assertEqual(result.units, {LIST: RebuildUnit.UNFIXED, REC: RebuildUnit.KEPT})


class A02ThePage(AddedCase):

    def test_A02_read_through_the_new_list_is_degraded_and_needs_a_rescan(self) -> None:
        kit, _ = self.added()
        page = kit.read(html_v2(), URL)
        self.assertEqual((page.verdict, page.usable, page.needs_rescan), (Verdict.DEGRADED, True, True))
        self.assertEqual(page.unfixed, [LIST])
        self.assertEqual({p.unit for p in page.problems}, {LIST}, "the problems name the list")
        self.assertEqual({u.key: u.replaces for u in page.units}, {LIST: None, NEW: LIST, REC: None})
        self.assertEqual([lst["replaces"] for lst in page.to_dict()["lists"]], [None, LIST])
        self.assertIs(page.to_dict()["needs_rescan"], True)

    def test_A02_the_old_list_back_is_ok_and_the_new_one_is_left_out(self) -> None:
        kit, _ = self.added()
        page = kit.read(html_v1(), URL)
        self.assertEqual({u.key: u.verdict for u in page.units},
                         {LIST: Verdict.OK, NEW: Verdict.STALE, REC: Verdict.OK})
        self.assertEqual((page.verdict, page.needs_rescan, page.unfixed), (Verdict.OK, False, [LIST]))

    def test_A02_the_old_list_back_counts_as_any_other(self) -> None:
        kit, _ = self.added()
        page = kit.read(html_v1(rows=1), URL)
        (old,) = [u for u in page.units if u.key == LIST]
        self.assertEqual(old.verdict, Verdict.DEGRADED, "fewer records than at the scan")
        self.assertEqual((page.verdict, page.needs_rescan), (Verdict.DEGRADED, False))

    def test_A02_the_new_list_breaks_too(self) -> None:
        kit, _ = self.added()
        page = kit.read(neither(html_v2()), URL)
        self.assertEqual((page.verdict, page.needs_rescan), (Verdict.STALE, True),
                         "a list no rebuild has tried yet is broken")

    def test_A02_no_list_replaced_it(self) -> None:
        self.builds(nothing(map_v2()))
        kit = self.kit(auto_replace=AutoReplace.ALWAYS)
        kit.rebuild(captured(html_v2()))
        page = kit.read(html_v2(), URL)
        self.assertEqual((page.verdict, page.needs_rescan), (Verdict.DEGRADED, True), "never ok while it is missing")
        only = kit.read(html_v2(), URL, units=[LIST])
        self.assertEqual((only.verdict, only.needs_rescan), (Verdict.STALE, True), "no unit reads")
        rest = kit.read(html_v2(), URL, units=[REC])
        self.assertEqual((rest.verdict, rest.needs_rescan), (Verdict.OK, False), "the list was not asked for")

    def test_A02_a_page_that_says_nothing_about_the_map_needs_no_rescan(self) -> None:
        kit, _ = self.added()
        self.assertEqual(kit.read(html_v2(), URL, status=404).needs_rescan, False)
        blocked = kit.read(html_challenge(), URL, status=403)
        self.assertEqual((blocked.verdict, blocked.needs_rescan), (Verdict.BLOCKED, False))
        plain = kit.read("<!doctype html><html><head><script src='/app.js'></script></head><body></body></html>", URL)
        self.assertEqual((plain.verdict, plain.needs_rescan), (Verdict.NEEDS_BROWSER, False))

    def test_A02_a_map_without_marks_never_asks(self) -> None:
        kit = self.kit()
        self.assertEqual([kit.read(h, URL).needs_rescan for h in (html_v1(), html_v2())], [False, False],
                         "a rebuild comes first")


class A03WhatElse(AddedCase):

    def test_A03_a_unit_outside_the_core_does_not_change_the_word(self) -> None:
        self.builds(nothing(map_v2()))
        marking = self.kit(auto_replace=AutoReplace.ALWAYS)
        marking.rebuild(captured(no_heading(html_v1())))                    # the heading: nothing found
        gone = no_heading(html_v1())
        page = self.kit().read(gone, URL)
        self.assertEqual((page.verdict, page.needs_rescan), (Verdict.DEGRADED, True))
        fields = {u.key: set(u.fields) for u in page.units}
        (mine, *_) = sorted(fields[LIST] - fields[REC])
        page = self.kit(core=[mine]).read(gone, URL)
        self.assertEqual((page.verdict, page.needs_rescan), (Verdict.OK, False), "the core is in the list")
        self.assertEqual(page.unfixed, [REC], "the record of it stays")
        page = self.kit(core=["no_such_field"]).read(gone, URL)
        self.assertEqual((page.verdict, page.needs_rescan), (Verdict.DEGRADED, True), "a core no unit has is none")

    def test_A03_a_rebuild_is_not_repeated(self) -> None:
        kit, _ = self.added()
        posts = self.posts()
        again = kit.rebuild(captured(html_v2()))
        self.assertEqual((again.status, again.reason), ("skipped", RebuildReason.ALREADY_TRIED))
        self.assertEqual(self.posts(), posts)
        kit.rebuild(captured(neither(html_v2())))
        self.assertEqual(self.posts(), posts + 1, "the new list broke — it goes")
        self.assertEqual(self.server.rescan_bodies[-1]["units"], [LIST, NEW])

    def test_A03_a_spare_with_a_marked_list_is_still_used(self) -> None:
        spare = two(map_v2())
        spare["meta"]["baseline"]["units"]["rec_0"]["unrepaired_at"] = "2026-11-01T00:00:00.000Z"
        put = self.server.put(URL, body=spare, extracted_at="2026-11-02T00:00:00Z")
        self.server.put(URL, body=two(map_v1()), extracted_at="2026-11-03T00:00:00Z")
        kit = self.kit()
        for _ in range(2):                                 # the second read starts from the one that fit
            page = kit.read(no_heading(html_v2()), URL)
            self.assertEqual((page.map_role, page.map_id), ("spare", put["meta"]["id"]))
            self.assertEqual((page.verdict, page.needs_rescan), (Verdict.DEGRADED, True))
            self.assertEqual(len(page.rows()), 3)


if __name__ == "__main__":
    unittest.main()
