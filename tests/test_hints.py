"""`info` · `hints` · `pages` — every hint field read from its place in the map."""

from __future__ import annotations

import copy
import unittest

from support import sample_map

from olssigo.mapinfo import hints, info, pages


def board(**edits):
    m = copy.deepcopy(sample_map("board"))
    for path, value in edits.items():
        here = m
        keys = path.split("__")
        for k in keys[:-1]:
            here = here.setdefault(k, {})
        if value is DELETE:
            here.pop(keys[-1], None)
        else:
            here[keys[-1]] = value
    return m


DELETE = object()


class Hints(unittest.TestCase):

    def test_access_check(self) -> None:
        h = hints(board())
        self.assertEqual(h.access_check, {"measured": "full", "measured_in": "user_browser",
                                          "checked_at": "2026-10-12T09:00:00.000Z", "cookie_recheck": True})
        self.assertFalse(hints(board(page__identity__session={"required": None, "method": "cookie_check_off"}))
                         .access_check["cookie_recheck"])

    def test_in_raw_html_any_false_any_unknown(self) -> None:
        self.assertTrue(hints(board()).fetch["in_raw_html"])
        self.assertFalse(hints(board(page__units={"set_0": {"in_raw_html": False}})).fetch["in_raw_html"])
        self.assertIsNone(hints(board(page__units={"set_0": {"in_raw_html": None}})).fetch["in_raw_html"])
        self.assertIsNone(hints(board(page__units={})).fetch["in_raw_html"], "a unit without access is unknown")

    def test_fields_in_raw_html(self) -> None:
        self.assertIsNone(hints(board()).fetch["fields_in_raw_html"], "an old map has no raw_missing_fields — unknown")
        full = board(page__units={"set_0": {"in_raw_html": True, "raw_missing_fields": []}})
        self.assertTrue(hints(full).fetch["fields_in_raw_html"])
        empty = board(page__units={"set_0": {"in_raw_html": True, "raw_missing_fields": ["text_2"]}})
        self.assertFalse(hints(empty).fetch["fields_in_raw_html"])
        self.assertEqual(hints(empty).ready[0]["raw_missing_fields"], ["text_2"])

    def test_plain_request(self) -> None:
        h = hints(board())
        self.assertEqual(h.fetch["plain_request"],
                         {"status": 200, "blocked": False, "final_url": None, "redirected": False})
        blocked = board(page__fetch__status=403)
        self.assertTrue(hints(blocked).fetch["plain_request"]["blocked"])
        off = board(page__fetch__method="off")
        self.assertIsNone(hints(off).fetch["plain_request"],
                          "no plain request at scan time — the status is the browser's")

    def test_fetch_identity_permission(self) -> None:
        h = hints(board())
        self.assertEqual(h.fetch["charset"], "UTF-8")
        self.assertFalse(h.fetch["js_rendered"])
        self.assertFalse(h.fetch["needs_sign_in"])
        self.assertEqual(h.identity, {"viewport": {"width": 1440, "height": 900}, "locale": ["ko-KR", "ko", "en-US"]})
        self.assertEqual(h.permission["robots"], {"state": "allowed", "rule": None, "crawl_delay": None})
        self.assertEqual(h.permission["meta_robots"], {"noindex": False, "nofollow": False})

    def test_network(self) -> None:
        h = hints(board())
        self.assertEqual(h.network, {"antibot": {"vendors_seen": []}, "proxy": None, "delay_ms": None,
                                     "delay_by": None})
        noted = board(page__network__proxy={"required": True, "country": "KR", "source": "user"},
                      page__network__rate={"delay_ms": 2000, "source": "robots"},
                      page__network__antibot={"detected": True, "vendors": ["cloudflare"]})
        n = hints(noted).network
        self.assertEqual(n["proxy"], {"required": True, "country": "KR", "by": "user"})
        self.assertEqual((n["delay_ms"], n["delay_by"]), (2000, "robots"))
        self.assertEqual(n["antibot"], {"vendors_seen": ["cloudflare"]})

    def test_ready_and_pagination(self) -> None:
        h = hints(board())
        self.assertEqual(h.ready, [{"unit": "job_7f3a.list_0", "in_raw_html": True, "raw_missing_fields": None,
                                    "grew_on_scroll": None, "selector": "section li",
                                    "filled_selector": "section li span", "expected_records": 3}])
        self.assertEqual(h.pagination, [{"unit": "job_7f3a.list_0", "kind": "numbered",
                                         "url_template": "https://board.example/list?p={v}", "first": 1, "step": 1,
                                         "last_linked_page": 3}])

    def test_grew_on_scroll(self) -> None:
        """Per list, as the scan saw it: True (more records appeared when scrolled), False (none appeared then), None
        (not measured — an older map without the field)."""
        for value in (True, False, None):
            with self.subTest(value=value):
                units = {"set_0": {"in_raw_html": True, "grew_on_scroll": value}}
                self.assertEqual(hints(board(page__units=units)).ready[0]["grew_on_scroll"], value)
        self.assertIsNone(hints(board()).ready[0]["grew_on_scroll"], "a map without the field")
        self.assertIsNone(hints(board(page__units={"set_0": {"grew_on_scroll": "yes"}})).ready[0]["grew_on_scroll"])

    def test_grew_on_scroll_not_for_a_single_record(self) -> None:
        m = copy.deepcopy(sample_map("detail"))
        m["page"]["units"] = {"set_0": {"grew_on_scroll": True}, "rec_0": {"grew_on_scroll": True}}
        ready = hints(m).ready
        self.assertEqual([r["grew_on_scroll"] for r in ready], [True, None], "a single record does not grow")

    def test_the_fetch_plan_names_the_lists_that_grew(self) -> None:
        from olssigo.plan import fetch_hints_of as fetch_plan_of
        for value, want in ((True, ("job_7f3a.list_0",)), (False, ()), (None, ())):
            with self.subTest(value=value):
                plan = fetch_plan_of(board(page__units={"set_0": {"grew_on_scroll": value}}), None)
                self.assertEqual(plan.grew_on_scroll, want)
                self.assertEqual(plan.to_dict()["grew_on_scroll"], list(want))
        self.assertEqual(fetch_plan_of(board(), None).grew_on_scroll, (), "a map without the field")

    def test_grew_on_scroll_leaves_the_mode_alone(self) -> None:
        from olssigo.mapinfo import fetch_mode
        for value in (True, False):
            with self.subTest(value=value):
                h = hints(board(page__units={"set_0": {"in_raw_html": True, "raw_missing_fields": [],
                                                      "grew_on_scroll": value}}))
                self.assertEqual(fetch_mode(h), "http")

    def test_measured_none(self) -> None:
        bare = board(meta__measured="none", page={"key": "board.example/list", "url": "https://board.example/list",
                                                   "domain": "board.example"})
        h = hints(bare)
        self.assertEqual(h.access_check["measured"], "none")
        self.assertIsNone(h.fetch["in_raw_html"])
        self.assertIsNone(h.fetch["plain_request"])
        self.assertIsNone(h.permission["robots"])
        self.assertIsNone(h.network["proxy"])

    def test_json(self) -> None:
        self.assertIn('"measured_in": "user_browser"', hints(board()).to_json())


class Info(unittest.TestCase):

    def test_units(self) -> None:
        i = info(board())
        self.assertEqual(i.map_id, "map_11111111111111111111111111111111")
        self.assertEqual(i.page, {"url": "https://board.example/list", "domain": "board.example",
                                  "key": "board.example/list#boardaaaaaaa"})
        unit = i.units[0]
        self.assertEqual(unit["fields"], [{"key": "text", "type": "TEXT", "attr": "text"},
                                          {"key": "text_2", "type": "TEXT", "attr": "text"}])
        self.assertEqual((unit["scoped"], unit["expected_records"], unit["expected_boxes"]), (True, 3, 1))
        self.assertEqual(unit["pagination"], {"kind": "numbered", "url_pattern": True, "last_linked_page": 3})
        self.assertIsNone(unit["name"], "a name the user did not give is not in the map (version 4)")

    def test_off_fields_and_kinds(self) -> None:
        m = board()
        fields = m["extract"]["lists"][0]["sets"][0]["fields"]
        fields[1]["off"] = True
        fields.append({"key": "files", "selector": "a", "type": "URL", "attr": "href", "many": True})
        fields.append({"key": "dept", "selector": "dl", "type": "TEXT", "attr": "text", "pair_selector": "dt"})
        m["extract"]["lists"][0]["sets"][0].update({"renamed": True, "name": "Notices"})
        unit = info(m).units[0]
        self.assertEqual([f["key"] for f in unit["fields"]], ["text", "files", "dept"])
        self.assertTrue(unit["fields"][1]["many"])
        self.assertTrue(unit["fields"][2]["pair"])
        self.assertEqual(unit["name"], "Notices")

    def test_single_record(self) -> None:
        units = info(sample_map("detail")).units
        unit = next(u for u in units if u["kind"] == "record")
        self.assertEqual(unit["expected_records"], 1)
        self.assertNotIn("scoped", unit)


class Pages(unittest.TestCase):

    def test_from_the_pattern(self) -> None:
        self.assertEqual(pages(board(), upto=2), [{"n": 1, "url": "https://board.example/list?p=1"},
                                                  {"n": 2, "url": "https://board.example/list?p=2"}])
        self.assertEqual(len(pages(board())), 3, "default: the last page number seen at scan time")

    def test_no_pattern_no_pages(self) -> None:
        m = board()
        del m["extract"]["lists"][0]["paginations"][0]["url_pattern"]
        self.assertEqual(pages(m), [])


if __name__ == "__main__":
    unittest.main()
