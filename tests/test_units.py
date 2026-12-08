"""What a map holds and what a read found, per unit: the scan's facts in `schema(map)` (role · fill · hidden · same in
all · image size · headers · actions), `page.units` (one place per unit) and `page.verdict_for(units)` (the verdict
over the units a script keeps). They read the map and the read as they are — nothing is turned off or changed."""

from __future__ import annotations

import copy
import unittest
from typing import Any, Dict

from support import sample_map
from olssigo import MemoryCache, Olssigo, UnitKind, UnitPlace, Verdict
from olssigo.reader import read
from olssigo.results import UnitResult, page_of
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
    return page_of(read(html, m, URL, check=False, on_event=Collect(), **kw))


class SchemaFacts(unittest.TestCase):

    def setUp(self) -> None:
        self.kit = Olssigo("olg_test", cache=MemoryCache())

    def test_fields_carry_what_the_scan_saw(self) -> None:
        units = {u.list_key: u for u in self.kit.schema(shop_map()).units}
        main = {f["key"]: f for f in units[MAIN].fields}
        self.assertEqual(main["title"], {"key": "title", "type": "TEXT", "attr": "text", "many": False, "pair": False,
                                         "role": "title", "fill_scan": 1.0, "hidden_scan": 0.0, "same_in_all": False,
                                         "image_size": None})
        self.assertIsNone(main["link"]["role"], "the record's main link has no role")
        self.assertEqual((main["price"]["fill_scan"], main["price"]["hidden_scan"]), (0.5, 0.5))
        self.assertIs(main["tag"]["same_in_all"], True)
        self.assertEqual(main["thumb"]["image_size"], "icon")
        self.assertIsNone(main["thumb"]["same_in_all"], "the scan did not say")
        self.assertIsNone(main["price"]["image_size"], "only image fields have a size")
        seller = units[SELLER].fields[0]
        self.assertEqual((seller["role"], seller["fill_scan"], seller["same_in_all"]), (None, 1.0, None))

    def test_units_carry_headers_and_actions(self) -> None:
        units = {u.list_key: u for u in self.kit.schema(shop_map()).units}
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
                with self.subTest(unit=unit.list_key, field=f["key"]):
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
        signals = page(shop_html(), m).signals[MAIN]["fields"]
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
        return {u.list_key: u.place for u in self.kit.schema(m).units}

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
        self.assertEqual({u.list_key: u.place for u in p.units}, self.places(m))
        self.assertNotIn("_places", p.to_dict())


class Units(unittest.TestCase):

    def test_one_place_per_unit_with_the_same_facts(self) -> None:
        p = page(shop_html(), shop_map())
        self.assertEqual([(u.list_key, u.kind) for u in p.units],
                         [(MAIN, UnitKind.LIST), (SIDE, UnitKind.LIST), (SELLER, UnitKind.RECORD)])
        items = {i["key"]: i for i in p.lists + p.single_records}
        for u in p.units:
            with self.subTest(u.list_key):
                self.assertIsInstance(u, UnitResult)
                self.assertEqual(u.verdict, items[u.list_key]["verdict"])
                self.assertEqual(list(u.reasons), items[u.list_key]["reasons"])
                self.assertEqual(u.name, items[u.list_key]["name"])
                signals = p.signals[u.list_key]
                self.assertEqual((u.records_now, u.records_scan),
                                 (signals["records"]["now"], signals["records"]["scan"]))
                self.assertEqual({k: {n: v for n, v in f.items() if n != "role"} for k, f in u.fields.items()},
                                 signals["fields"])
                self.assertEqual(u.rows(), p.records(list_key=u.list_key, all_units=True))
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


class VerdictFor(unittest.TestCase):

    def setUp(self) -> None:
        self.p = page(shop_html(side=False), shop_map())       # the side list is gone: the page is stale

    def test_keeping_the_units_that_fit(self) -> None:
        self.assertEqual(self.p.verdict, Verdict.STALE)
        main, side, seller = self.p.units
        self.assertEqual(self.p.verdict_for([main, seller]), Verdict.OK)
        self.assertEqual(self.p.verdict_for([main, side]), Verdict.STALE)
        self.assertEqual(self.p.verdict_for(self.p.units), Verdict.STALE)
        self.assertEqual(self.p.verdict_for([MAIN, SELLER]), Verdict.OK, "keys do as well")
        self.assertEqual(self.p.verdict_for(MAIN), Verdict.OK, "one unit alone")
        self.assertEqual((self.p.verdict, self.p.ok), (Verdict.STALE, False), "it only computes")

    def test_keeping_none_is_stale(self) -> None:
        self.assertEqual(page(shop_html(), shop_map()).verdict_for([]), Verdict.STALE)

    def test_a_key_of_another_page(self) -> None:
        with self.assertRaises(ValueError):
            self.p.verdict_for(["job_x.list_0"])

    def test_the_whole_pages_word_stays(self) -> None:
        for status, word in ((404, Verdict.GONE), (502, Verdict.UNAVAILABLE), (403, Verdict.BLOCKED)):
            with self.subTest(status):
                p = page(shop_html(), shop_map(), status=status)
                self.assertEqual(p.verdict, word)
                self.assertEqual(p.verdict_for([MAIN]), word)
                self.assertEqual(p.verdict_for([]), word)
        moved = page(shop_html(), shop_map(), final_url="https://shop.example.com/login")
        self.assertEqual((moved.verdict, moved.verdict_for([MAIN])), (Verdict.MOVED, Verdict.MOVED))
        browser = page('<html><head><script src="/app.js"></script></head><body><section class="main">'
                       '<h2>Shop</h2><ul></ul></section></body></html>', shop_map())
        self.assertEqual((browser.verdict, browser.verdict_for([MAIN])),
                         (Verdict.NEEDS_BROWSER, Verdict.NEEDS_BROWSER))


if __name__ == "__main__":
    unittest.main()
