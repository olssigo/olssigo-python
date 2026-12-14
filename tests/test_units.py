"""What a map holds and what a read found, per unit: the scan's facts in `schema(map)` (role · fill · hidden · same in
all · image size · headers · actions), `page.units` (one place per unit) and `page.verdict_for(units)` (the verdict
over the units a script keeps). They read the map and the read as they are — nothing is turned off or changed."""

from __future__ import annotations

import copy
import unittest
from unittest import mock
from typing import Any, Dict

from support import kinds, sample_map, texts
from olssigo import Area, MemoryCache, Problem, ProblemKind, UnitKind, UnitPlace, Verdict
from legacy import Kit as Olssigo
from olssigo.reader import read
from olssigo.results import UnitReading, reading_of
from test_read import Collect

URL = sample_map("detail")["page"]["url"]
MAIN, SIDE, SELLER = "job_s.list_0", "job_s.list_1", "job_s.rec_0"


def shop_map() -> Dict[str, Any]:
    """A shop page: the main list (a header, a title, its link, a price hidden in half the records, a tag that was the
    same in every record, a small picture, a button), a side list with no header, and the seller as a single record."""
    m = copy.deepcopy(sample_map("detail"))
    main = m["extract"]["lists"][0]
    main.update(key=MAIN, list_selector="section.main", paginations=[])
    main["sets"] = [{
        "set_id": "set_0", "key": "job_s.set_0", "record_selector": "li.item",
        "fields": [{"key": "title", "selector": "a.t", "type": "TEXT", "attr": "text", "role": "title"},
                   {"key": "link", "selector": "a.t", "type": "URL", "attr": "href", "role": None},
                   {"key": "price", "selector": "span.p", "type": "MONETARY", "attr": "text", "role": "value"},
                   {"key": "tag", "selector": "span.c", "type": "TEXT", "attr": "text", "role": "value"},
                   {"key": "thumb", "selector": "img", "type": "IMAGE", "attr": "src", "role": None}],
        "headings": [], "actions": [{"key": "more", "selector": "button.more", "href_selector": None, "off": False}],
        "name": None, "renamed": False, "off": False}]
    m["extract"]["lists"].append({
        "list_id": "list_1", "key": SIDE, "list_selector": None, "instance_key": None, "name_header": None,
        "block": False, "headers": [], "paginations": [],
        "sets": [{"set_id": "set_1", "key": "job_s.set_1", "record_selector": "ul.side li",
                  "fields": [{"key": "name", "selector": ":self", "type": "TEXT", "attr": "text", "role": "title"}],
                  "headings": [], "actions": [], "name": None, "renamed": False, "off": False}]})
    seller = m["extract"]["records"][0]
    seller.update(key=SELLER, selector="aside.seller")
    m["meta"]["baseline"]["units"] = {
        "set_0": {"list_count": 1, "record_count": 6, "headers": {},
                  "fields": {"title": {"match_rate": 1, "value_rate": 1, "same_in_all": False},
                             "link": {"match_rate": 1, "value_rate": 1, "same_in_all": None},
                             "price": {"match_rate": 1, "value_rate": 0.5, "hidden_rate": 0.5, "same_in_all": False},
                             "tag": {"match_rate": 1, "value_rate": 1, "same_in_all": True},
                             "thumb": {"match_rate": 1, "value_rate": 1, "size": "icon"}}},
        "set_1": {"record_count": 3, "fields": {"name": {"match_rate": 1, "value_rate": 1, "same_in_all": False}}},
        "rec_0": {"match_count": 1, "fields": {"name": {"match_rate": 1}}},
    }
    m["page"]["units"] = {}
    return m


def shop_html(*, side: bool = True) -> str:
    items = "".join(f'<li class="item"><a class="t" href="/p/{i}">Item {i}</a>'
                    f'<span class="p">{"$" + str(10 + i) if i % 2 == 0 else ""}</span><span class="c">New</span>'
                    f'<img src="/i/{i}.png"><button class="more">More</button></li>' for i in range(6))
    aside = '<ul class="side"><li>Alpha</li><li>Beta</li><li>Gamma</li></ul>' if side else ""
    return (f'<!doctype html><html><body><section class="main"><h2>Shop</h2><ul>{items}</ul></section>{aside}'
            f'<aside class="seller"><b class="nm">The shop</b></aside></body></html>')


def page(html: str, m: Dict[str, Any], **kw: Any):
    return reading_of(read(html, m, URL, on_event=Collect(), **kw))


class SchemaFacts(unittest.TestCase):

    def setUp(self) -> None:
        self.kit = Olssigo("olg_test", cache=MemoryCache())

    def test_fields_carry_what_the_scan_saw(self) -> None:
        units = {u.key: u for u in self.kit.schema(shop_map()).units}
        main = {f["key"]: f for f in units[MAIN].fields}
        self.assertEqual(main["title"], {"key": "title", "type": "TEXT", "attr": "text", "many": False, "pair": False,
                                         "off": False, "off_by": None, "role": "title", "fill_scan": 1.0,
                                         "hidden_scan": 0.0, "same_in_all": False, "image_size": None})
        self.assertIsNone(main["link"]["role"], "the record's main link has no role")
        self.assertEqual((main["price"]["fill_scan"], main["price"]["hidden_scan"]), (0.5, 0.5))
        self.assertIs(main["tag"]["same_in_all"], True)
        self.assertEqual(main["thumb"]["image_size"], "icon")
        self.assertIsNone(main["thumb"]["same_in_all"], "the scan did not say")
        self.assertIsNone(main["price"]["image_size"], "only image fields have a size")
        seller = units[SELLER].fields[0]
        self.assertEqual((seller["role"], seller["fill_scan"], seller["same_in_all"]), (None, 1.0, None))

    def test_units_carry_headers_and_actions(self) -> None:
        units = {u.key: u for u in self.kit.schema(shop_map()).units}
        self.assertEqual([(k, u.has_headers, u.actions) for k, u in units.items()],
                         [(MAIN, True, ("more",)), (SIDE, False, ()), (SELLER, False, ())])
        plain = self.kit.schema(shop_map()).to_dict()["units"][0]
        self.assertEqual((plain["has_headers"], plain["actions"]), (True, ["more"]))
        self.assertEqual(list(plain["fields"][0])[-5:], ["role", "fill_scan", "hidden_scan", "same_in_all",
                                                         "image_size"])

    def test_an_older_map_says_none(self) -> None:
        m = shop_map()
        for lst in m["extract"]["lists"]:
            for s in lst["sets"]:
                for f in s["fields"]:
                    del f["role"]
        for base in m["meta"]["baseline"]["units"].values():
            del base["fields"]
        for unit in self.kit.schema(m).units:
            for f in unit.fields:
                with self.subTest(unit=unit.key, field=f["key"]):
                    self.assertEqual([f[k] for k in ("role", "fill_scan", "hidden_scan", "same_in_all", "image_size")],
                                     [None] * 5)

    def test_fill_scan_is_the_signals_one(self) -> None:
        """One calculation: a field in two sets (layouts) weighs each set's rate by its records, in both places."""
        m = shop_map()
        second = copy.deepcopy(m["extract"]["lists"][0]["sets"][0])
        second.update(set_id="set_2", key="job_s.set_2", record_selector="li.alt")
        m["extract"]["lists"][0]["sets"].append(second)
        m["meta"]["baseline"]["units"]["set_2"] = {"record_count": 2, "fields": {
            "title": {"match_rate": 1, "value_rate": 0.5}, "price": {"match_rate": 1, "value_rate": 1}}}
        schema = {f["key"]: f for f in self.kit.schema(m).units[0].fields}
        signals = {i["key"]: i for i in page(shop_html(), m).lists}[MAIN]["signals"]["fields"]
        self.assertEqual(schema["title"]["fill_scan"], 0.875)
        for key in ("title", "link", "price", "tag", "thumb"):
            with self.subTest(key):
                self.assertEqual(schema[key]["fill_scan"], signals[key]["fill_scan"])


def placed_map() -> Dict[str, Any]:
    """The shop page with where each unit was at the scan (1440 × 900 window, a 1440 × 3000 document): the main list in
    the middle column, the side list on the right, the seller at the bottom."""
    m = shop_map()
    units = m["meta"]["baseline"]["units"]
    for uid, (x, y, w, h) in {"set_0": (300, 200, 800, 1800), "set_1": (1150, 200, 250, 400),
                               "rec_0": (300, 2600, 800, 200)}.items():
        units[uid]["place"] = {"x": x, "y": y, "w": w, "h": h, "page_w": 1440, "page_h": 3000}
    m["page"]["identity"] = {"viewport": {"width": 1440, "height": 900}}
    return m


class Places(unittest.TestCase):

    def setUp(self) -> None:
        self.kit = Olssigo("olg_test", cache=MemoryCache())

    def places(self, m: Dict[str, Any]) -> Dict[str, Any]:
        return {u.key: u.place for u in self.kit.schema(m).units}

    def test_where_each_unit_was_at_the_scan(self) -> None:
        main = self.places(placed_map())[MAIN]
        self.assertEqual(main, UnitPlace(x=300, y=200, width=800, height=1800, page_width=1440, page_height=3000,
                                         window_width=1440, window_height=900))
        self.assertEqual((main.width_share, main.area_share, main.left_share, main.top_share, main.in_first_screen),
                         (0.5556, 0.3333, 0.2083, 0.0667, True))
        seller = self.places(placed_map())[SELLER]
        self.assertIs(seller.in_first_screen, False)
        self.assertEqual(self.kit.schema(placed_map()).to_dict()["units"][0]["place"],
                         {"x": 300, "y": 200, "width": 800, "height": 1800, "page_width": 1440, "page_height": 3000,
                          "window_width": 1440, "window_height": 900})

    def test_a_unit_of_two_layouts_is_one_rectangle_around_both(self) -> None:
        m = placed_map()
        second = copy.deepcopy(m["extract"]["lists"][0]["sets"][0])
        second.update(set_id="set_2", key="job_s.set_2", record_selector="li.alt")
        m["extract"]["lists"][0]["sets"].append(second)
        m["meta"]["baseline"]["units"]["set_2"] = {"record_count": 2, "fields": {}, "place": {
            "x": 250, "y": 2100, "w": 900, "h": 300, "page_w": 1440, "page_h": 3000}}
        main = self.places(m)[MAIN]
        self.assertEqual((main.x, main.y, main.width, main.height), (250, 200, 900, 2200))

    def test_an_older_map_has_none(self) -> None:
        self.assertEqual(set(self.places(shop_map()).values()), {None})
        self.assertIsNone(self.kit.schema(shop_map()).to_dict()["units"][0]["place"])

    def test_without_the_document_or_window_size_only_those_shares_are_none(self) -> None:
        m = placed_map()
        del m["page"]["identity"]
        for place in m["meta"]["baseline"]["units"].values():
            del place["place"]["page_w"]
        main = self.places(m)[MAIN]
        self.assertEqual((main.x, main.width, main.page_width, main.page_height, main.window_width),
                         (300, 800, None, 3000, None))
        self.assertEqual((main.width_share, main.area_share, main.left_share, main.top_share, main.in_first_screen),
                         (None, None, None, 0.0667, None))

    def test_a_read_gives_the_same_place(self) -> None:
        m = placed_map()
        p = page(shop_html(), m)
        self.assertEqual({u.key: u.place for u in p.units}, self.places(m))
        self.assertNotIn("_places", p.to_dict())


class Units(unittest.TestCase):

    def test_one_place_per_unit_with_the_same_facts(self) -> None:
        p = page(shop_html(), shop_map())
        self.assertEqual([(u.key, u.kind) for u in p.units],
                         [(MAIN, UnitKind.LIST), (SIDE, UnitKind.LIST), (SELLER, UnitKind.RECORD)])
        items = {i["key"]: i for i in p.lists + p.single_records}
        for u in p.units:
            with self.subTest(u.key):
                self.assertIsInstance(u, UnitReading)
                self.assertEqual(u.verdict, items[u.key]["verdict"])
                self.assertEqual(texts(u.problems), texts(items[u.key]["problems"]))
                self.assertEqual(u.name, items[u.key]["name"])
                signals = items[u.key]["signals"]
                self.assertEqual((u.records_now, u.records_scan),
                                 (signals["records"]["now"], signals["records"]["scan"]))
                self.assertEqual({k: {n: v for n, v in f.items() if n != "role"} for k, f in u.fields.items()},
                                 signals["fields"])
                self.assertEqual(u.rows(), p.rows(unit=u.key, include_broken=True))
        main, side, seller = p.units
        self.assertEqual((main.records_now, main.records_scan, main.boxes), (6, 6, 1))
        self.assertEqual((side.records_now, side.boxes), (3, 1))
        self.assertEqual((seller.records_now, seller.boxes), (1, 1))
        self.assertEqual({k: f["role"] for k, f in main.fields.items()},
                         {"title": "title", "link": None, "price": "value", "tag": "value", "thumb": None})
        self.assertEqual(main.fields["price"]["fill_now"], 0.5)

    def test_not_in_the_json(self) -> None:
        p = page(shop_html(), shop_map())
        self.assertNotIn("units", p.to_dict())
        self.assertNotIn("_roles", p.to_dict())

    def test_a_unit_not_found(self) -> None:
        p = page(shop_html(side=False), shop_map())
        side = p.units[1]
        self.assertEqual((side.verdict, side.records_now, side.boxes, side.rows()), (Verdict.STALE, 0, 1, []))


class Kinds(unittest.TestCase):
    """`unit.problems` — each a `Problem` made with its kind, area and field; the same in the JSON."""

    def test_one_problem_each(self) -> None:
        p = page(shop_html(side=False), shop_map())
        main, side, seller = p.units
        self.assertEqual((main.problems, main.outside_core, main.core), ((), (), ()))
        self.assertIn(ProblemKind.NO_RECORDS, kinds(side.problems))
        self.assertTrue(all(type(x) is Problem for x in side.problems))
        self.assertTrue(all(type(x.kind) is ProblemKind for x in side.problems), "constants, not text")
        (gone,) = [x for x in side.problems if x.kind is ProblemKind.NO_RECORDS]
        self.assertEqual((gone.area, gone.unit, gone.text), (Area.RECORDS, SIDE, "no records matched"))

    def test_in_the_json(self) -> None:
        p = page(shop_html(side=False), shop_map())
        plain = p.to_dict()
        (side,) = [u for u in plain["lists"] if u["key"] == SIDE]
        self.assertEqual(side["problems"], [x.to_dict() for x in p.units[1].problems])
        self.assertEqual(plain["problems"], [x.to_dict() for x in p.problems])
        self.assertIn(ProblemKind.NO_RECORDS, kinds(p.problems), "compares with the constant")
        self.assertEqual(set(plain["problems"][0]), {"kind", "area", "field", "before", "now", "unit", "text"})

    def test_a_blocked_page_says_which(self) -> None:
        p = page(shop_html(), shop_map(), status=403)
        self.assertEqual(p.verdict, Verdict.BLOCKED)
        self.assertTrue(all(ProblemKind.HTTP_STATUS in kinds(u.problems) for u in p.units))
        (status,) = {(x.area, x.now) for x in p.problems if x.kind is ProblemKind.HTTP_STATUS}
        self.assertEqual(status, (Area.RESPONSE, 403))

    def test_a_whole_page_verdict_has_no_kind(self) -> None:
        for kw in ({"status": 404}, {"status": 502}, {"final_url": "https://shop.example.com/login"}):
            with self.subTest(kw):
                p = page(shop_html(), shop_map(), **kw)
                self.assertTrue(p.problems)
                self.assertEqual(set(kinds(p.problems)), {None})
                self.assertTrue(all(u.problems and set(kinds(u.problems)) == {None} for u in p.units))
                self.assertTrue(all(x.area is Area.RESPONSE for x in p.problems))


def main_reasons(p: Any) -> list:
    return texts(next(u for u in p.units if u.key == MAIN).problems)


class ReadSomeUnits(unittest.TestCase):
    """`read(units=…)`: only the units chosen are read — the others are not in the verdict, the reasons, the advice,
    `page.units` or the rows. The map is not changed."""

    def setUp(self) -> None:
        self.kit = Olssigo("olg_test", cache=MemoryCache())

    def read(self, html: str, **kw: Any):
        return self.kit.read(html, URL, map=shop_map(), **kw)

    def test_the_rows_are_the_same_as_a_whole_read_gives(self) -> None:
        whole = self.read(shop_html())
        some = self.read(shop_html(), units=[MAIN])
        self.assertEqual(some.rows(), whole.rows(unit=MAIN))

    def test_the_units_not_chosen_are_read_only_for_that(self) -> None:
        from olssigo import reader
        with mock.patch.object(reader, "_found_in", wraps=reader._found_in) as asked:
            self.read(shop_html(side=False), units=[MAIN])                              # ok
            self.read(shop_html().replace('class="item"', 'class="row"'), units=[MAIN], rendered=True)   # stale
            self.read(shop_html(), units=[MAIN], status=404)                            # gone
        self.assertEqual(asked.call_count, 0)

    def test_schema_units_and_unit_results_choose_too(self) -> None:
        lists = [u for u in self.kit.schema(shop_map()).units if u.kind == UnitKind.LIST]
        by_schema = self.read(shop_html(side=False), units=lists)
        self.assertEqual([u.key for u in by_schema.units], [MAIN, SIDE])
        whole = self.read(shop_html())
        by_result = self.read(shop_html(), units=[u for u in whole.units if u.key == SELLER])
        self.assertEqual([u.key for u in by_result.units], [SELLER])
        twice = self.read(shop_html(), units=[MAIN, MAIN])
        self.assertEqual(twice.read_units, [MAIN], "a key given twice is read once")

    def test_a_key_the_map_does_not_read(self) -> None:
        with self.assertRaisesRegex(ValueError, r"'job_x.list_0' is not a unit this map reads .*page\.scan\.units"):
            self.read(shop_html(), units=[MAIN, "job_x.list_0"])
        off = shop_map()
        off["extract"]["lists"][1]["sets"][0]["off"] = True             # turned off in the extension
        with self.assertRaisesRegex(ValueError, "turned off in the extension"):
            self.kit.read(shop_html(), URL, map=off, units=[SIDE])
        self.assertNotIn(SIDE, [u.key for u in self.kit.schema(off).units])

    def test_nothing_chosen_or_not_a_list(self) -> None:
        with self.assertRaisesRegex(ValueError, "units is empty"):
            self.read(shop_html(), units=[])
        for wrong in (MAIN, {MAIN: 1}, 3, [3], [None]):
            with self.subTest(wrong=wrong), self.assertRaises(TypeError):
                self.read(shop_html(), units=wrong)

    def test_the_map_is_not_changed(self) -> None:
        m = shop_map()
        before = copy.deepcopy(m)
        self.kit.read(shop_html(), URL, map=m, units=[SELLER])
        self.assertEqual(m, before)

    def test_a_whole_page_verdict_stays(self) -> None:
        for status, word in ((404, Verdict.GONE), (502, Verdict.UNAVAILABLE)):
            with self.subTest(status):
                self.assertEqual(self.read(shop_html(), units=[MAIN], status=status).verdict, word)
        moved = self.read(shop_html(), units=[MAIN], final_url="https://shop.example.com/login")
        self.assertEqual(moved.verdict, Verdict.MOVED)


if __name__ == "__main__":
    unittest.main()
