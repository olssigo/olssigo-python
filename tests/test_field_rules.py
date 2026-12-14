"""Turning fields on and off in the SDK only (`Rules(fields=FieldRules(small_images=…, constant_fields=…,
action_fields=…, hidden_fields=…, on=…, off=…))`): the map's own rules by default; a value replaces the map's and may
turn fields off or back on; a field its owner switched (`switched_by: user`) is left as it is."""

from __future__ import annotations

import copy
import unittest
from typing import Any, Dict

from olssigo import FieldRules, Rules, SmallImages, Verdict
from olssigo.rules import off_by, switch_fields
from test_units import MAIN, page, shop_html, shop_map


def fields(m: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {f["key"]: f for f in m["extract"]["lists"][0]["sets"][0]["fields"]}


def columns(p: Any) -> set:
    return {k for row in p.rows(unit=MAIN) for k in row if not k.startswith("_") and k != "list_key"}


def map_with_rules(**rules: Any) -> Dict[str, Any]:
    """The shop map as the server sends it with map rules on: their fields already off, named in `switched_by`."""
    m = shop_map()
    m["meta"]["rules"] = {"small_images": "none", "constant_fields": False, "action_fields": False,
                          "hidden_fields": False, **rules}
    for key, by in (("thumb", "small_images") if rules.get("small_images") == "icons" else (None, None),
                    ("tag", "constant_fields") if rules.get("constant_fields") else (None, None)):
        if key:
            fields(m)[key].update(off=True, switched_by=by)
    return m


class Default(unittest.TestCase):

    def test_no_rules_change_nothing(self) -> None:
        m = map_with_rules(small_images="icons")
        self.assertIs(switch_fields(m, Rules()), m)
        self.assertIs(switch_fields(m, None), m)
        self.assertNotIn("thumb", columns(page(shop_html(), m)), "the map turned it off")


class MoreOff(unittest.TestCase):

    def test_small_images(self) -> None:
        m = shop_map()
        got = switch_fields(m, Rules(fields=FieldRules(small_images=SmallImages.ICONS)))
        self.assertEqual((fields(got)["thumb"]["off"], fields(got)["thumb"]["switched_by"]), (True, "small_images"))
        self.assertNotIn("off", fields(m)["thumb"], "the map itself is left as it is")
        p = page(shop_html(), m, rules=Rules(fields=FieldRules(small_images="icons")))
        self.assertNotIn("thumb", columns(p))
        self.assertNotIn("thumb", next(u for u in p.units if u.key == MAIN).fields)
        self.assertIn("thumb", columns(page(shop_html(), m)))

    def test_constant_and_hidden_fields(self) -> None:
        m = shop_map()
        fields(m)["price"]["is_hidden"] = True
        fields(m)["link"]["is_hidden"] = True
        got = fields(switch_fields(m, Rules(fields=FieldRules(constant_fields=True, hidden_fields=True))))
        self.assertEqual({k for k, f in got.items() if f.get("off")}, {"tag", "price"}, "the main link stays on")
        self.assertEqual(off_by(got["tag"]), "rule:constant_fields")

    def test_action_fields(self) -> None:
        p = page(shop_html(), shop_map(), rules=Rules(fields=FieldRules(action_fields=True)))
        main = next(lst for lst in p.lists if lst["key"] == MAIN)
        self.assertEqual({a for box in main["boxes"] for row in box["rows"] for a in row["actions"]}, set())
        self.assertIn("more", {a for box in next(lst for lst in page(shop_html(), shop_map()).lists
                                                  if lst["key"] == MAIN)["boxes"]
                               for row in box["rows"] for a in row["actions"]})

    def test_fields_off_is_judged_no_more(self) -> None:
        html = shop_html().replace('<span class="c">New</span>', '<span class="c"></span>')   # the tag is gone
        self.assertEqual(page(html, shop_map()).verdict, Verdict.DEGRADED)
        p = page(html, shop_map(), rules=Rules(fields=FieldRules(off=("tag",))))
        self.assertEqual((p.verdict, p.problems), (Verdict.OK, []))
        got = fields(switch_fields(shop_map(), Rules(fields=FieldRules(off=("tag",)))))
        self.assertEqual(off_by(got["tag"]), "fields_off")


class BackOn(unittest.TestCase):

    def test_a_field_a_map_rule_turned_off_comes_back(self) -> None:
        m = map_with_rules(small_images="icons", constant_fields=True)
        got = fields(switch_fields(m, Rules(fields=FieldRules(small_images="none"))))
        self.assertNotIn("off", got["thumb"])
        self.assertNotIn("switched_by", got["thumb"])
        self.assertTrue(got["tag"]["off"], "constant_fields still follows the map")
        p = page(shop_html(), m, rules=Rules(fields=FieldRules(small_images="none")))
        self.assertIn("thumb", columns(p))
        self.assertIn("thumb", next(u for u in p.units if u.key == MAIN).fields, "judged with the baseline")

    def test_back_on_is_judged(self) -> None:
        m = map_with_rules(small_images="icons")
        html = shop_html().replace('<img src', '<img data-src')               # no picture now
        self.assertEqual(page(html, m).verdict, Verdict.OK, "off in the map: not judged")
        self.assertEqual(page(html, m, rules=Rules(fields=FieldRules(small_images="none"))).verdict, Verdict.DEGRADED)

    def test_a_field_its_owner_switched_stays(self) -> None:
        m = shop_map()
        fields(m)["thumb"].update(off=True, switched_by="user")
        got = fields(switch_fields(m, Rules(fields=FieldRules(small_images="none"))))
        self.assertTrue(got["thumb"]["off"])
        self.assertEqual(off_by(got["thumb"]), "map")
        on = fields(switch_fields(m, Rules(fields=FieldRules(on=("thumb",)))))
        self.assertNotIn("off", on["thumb"])
        self.assertIsNone(off_by(on["thumb"]))

    def test_an_old_map_without_rules(self) -> None:
        m = shop_map()
        m["meta"].pop("rules", None)
        fields(m)["thumb"]["off"] = True                                       # off, no reason written
        got = fields(switch_fields(m, Rules(fields=FieldRules(small_images="none"))))
        self.assertTrue(got["thumb"]["off"], "no reason: its owner's")
        self.assertEqual(off_by(got["thumb"]), "map")


class Copy(unittest.TestCase):

    def test_the_map_is_not_changed(self) -> None:
        m = map_with_rules(small_images="icons")
        before = copy.deepcopy(m)
        switch_fields(m, Rules(fields=FieldRules(small_images="none", off=("price",), action_fields=True)))
        self.assertEqual(m, before)


if __name__ == "__main__":
    unittest.main()
