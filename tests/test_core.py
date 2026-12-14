"""`Rules(core=…)`: only the core fields and areas make a unit `degraded` or `stale`; the rest is still found and given
apart (`outside_core`). Problems about the records themselves and the response always count."""

from __future__ import annotations

import unittest
from typing import Optional

from olssigo import Area, FieldRules, ProblemKind, Rules, Verdict
from olssigo.rules import RebuildRules
from olssigo.settings import REISSUE_THRESHOLDS
from olssigo.verdict import Core, core_for, judge
from support import kinds, texts
from test_units import MAIN, SIDE, page, shop_html, shop_map

BASE = {"list_count": 1, "record_count": 10,
        "fields": {"title": {"value_rate": 1.0}, "date": {"value_rate": 1.0}, "status": {"value_rate": 1.0},
                   "image_2": {"value_rate": 1.0}},
        "paginations": {"0": {"last_linked_page": 5}}}


def seen(**fields: float) -> dict:
    """An observation of 10 rows with the given miss rates (the rest of the fields full)."""
    miss = {"title": 0.0, "date": 0.0, "status": 0.0, "image_2": 0.0, **fields}
    return {"list_count": 1, "record_count": 10, "row_count": 10, "fields": miss, "pagers_found": 1}


def run(observed: dict, core: Optional[Rules] = None):
    applied = core_for((core or Rules()).core_spec, BASE["fields"])
    return judge(BASE, observed, {}, {}, REISSUE_THRESHOLDS, core=applied)


class Judge(unittest.TestCase):

    def test_no_core_is_as_before(self) -> None:
        got = run(seen(status=1.0))
        self.assertEqual((got.word, got.reasons, got.outside), ("degraded", ["field status miss 1.00"], []))

    def test_an_empty_field_outside_the_core_gives_no_word(self) -> None:
        got = run(seen(status=1.0), Rules(core=("title", "date")))
        self.assertEqual((got.word, got.problems), ("ok", []))
        (p,) = got.outside
        self.assertEqual((p.kind, p.area, p.field, p.before, p.now), (ProblemKind.FIELD_MISS, Area.FIELD, "status",
                                                                     0.0, 1.0))

    def test_an_empty_core_field_counts(self) -> None:
        got = run(seen(title=1.0, status=1.0), Rules(core=("title", "date", "image_2")))
        self.assertEqual((got.word, got.reasons), ("degraded", ["field title miss 1.00"]))
        self.assertEqual(texts(got.outside), ["2 of 4 fields empty", "field status miss 1.00"],
                         "the count over every field is told apart")
        half = run(seen(title=1.0), Rules(core=("title", "date")))
        self.assertEqual((half.word, half.reasons), ("stale", ["1 of 2 fields empty", "field title miss 1.00"]),
                         "half the core fields empty: the share rule over the core")

    def test_the_share_of_empty_fields_counts_the_core_only(self) -> None:
        many = seen(status=1.0, image_2=1.0)                    # 2 of 4 fields empty — half: stale without a core
        self.assertEqual(run(many).word, "stale")
        got = run(many, Rules(core=("title", "date")))
        self.assertEqual(got.word, "ok", "0 of the 2 core fields")
        self.assertIn(ProblemKind.FIELDS_EMPTY, kinds(got.outside), "the whole count is still told")
        both = run(seen(title=1.0, date=1.0), Rules(core=("title", "date")))
        self.assertEqual((both.word, both.reasons[0]), ("stale", "2 of 2 fields empty"))

    def test_areas(self) -> None:
        gone = dict(seen(), pagers_found=0)
        self.assertEqual(run(gone).word, "degraded", "no core: the pager counts")
        self.assertEqual(run(gone, Rules(core=("title",))).word, "ok")
        self.assertEqual(texts(run(gone, Rules(core=("title",))).outside), ["pager gone"])
        self.assertEqual(run(gone, Rules(core=("title", Area.PAGER))).word, "degraded")
        self.assertEqual(run(gone, Rules(core=(Area.PAGER,))).word, "degraded", "areas only")
        self.assertEqual(run(seen(status=1.0), Rules(core=(Area.PAGER,))).word, "degraded",
                         "areas only: every field still counts")

    def test_the_records_and_the_response_always_count(self) -> None:
        core = Rules(core=("title",))
        self.assertEqual(run({"list_count": 1, "record_count": 0}, core).word, "stale")
        self.assertEqual(run(dict(seen(), record_count=3), core).reasons, ["records 10 -> 3"])
        got = judge(BASE, seen(), {}, {"fetch": {"status": 403}}, REISSUE_THRESHOLDS,
                    core=core_for(core.core_spec, BASE["fields"]))
        self.assertEqual((got.word, got.problems[0].area, got.problems[0].now), ("blocked", Area.RESPONSE, 403))

    def test_a_map_without_the_core_keys_is_read_as_if_there_were_none(self) -> None:
        self.assertIsNone(core_for(Core(frozenset({"price"}), frozenset()), ["title", "date"]))
        self.assertEqual(run(seen(status=1.0), Rules(core=("price",))).word, "degraded")
        self.assertEqual(core_for(Core(frozenset({"title", "price"}), frozenset()), ["title", "date"]),
                         Core(frozenset({"title"}), frozenset()))


class ThroughTheReader(unittest.TestCase):

    def test_a_unit_says_its_core(self) -> None:
        html = shop_html().replace('<span class="c">New</span>', '<span class="c"></span>')   # the tag is gone
        plain = page(html, shop_map())
        self.assertEqual(plain.verdict, Verdict.DEGRADED)
        cored = page(html, shop_map(), rules=Rules(core=("title", "link")))
        self.assertEqual((cored.verdict, cored.problems), (Verdict.OK, []))
        main = next(u for u in cored.units if u.key == MAIN)
        self.assertEqual(main.core, ("link", "title"))
        self.assertEqual([(p.kind, p.field, p.unit) for p in main.outside_core],
                         [(ProblemKind.FIELD_MISS, "tag", MAIN)])
        self.assertEqual(cored.to_dict()["outside_core"][0]["field"], "tag")
        side = next(u for u in cored.units if u.key == SIDE)
        self.assertEqual(side.core, (), "the side list has neither key: judged as before")

    def test_the_rows_are_the_same(self) -> None:
        html = shop_html().replace('<span class="c">New</span>', '<span class="c"></span>')
        self.assertEqual(page(html, shop_map(), rules=Rules(core=("title",))).rows(),
                         page(html, shop_map()).rows())


class Values(unittest.TestCase):

    def test_wrong_values(self) -> None:
        for bad in ((Area.RECORDS,), (Area.RESPONSE,), (Area.FIELD,), ("",), (3,)):
            with self.subTest(bad), self.assertRaises(ValueError):
                Rules(core=bad)
        with self.assertRaises(ValueError):
            FieldRules(on=("a",), off=("a",))
        with self.assertRaises(ValueError):
            FieldRules(small_images="huge")
        with self.assertRaises(TypeError):
            FieldRules(hidden_fields="yes")
        with self.assertRaises(TypeError):
            Rules(fields={"small_images": "icons"})                    # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            RebuildRules(when=(Verdict.BLOCKED,))

    def test_a_key_and_an_area_of_the_same_name(self) -> None:
        spec = Rules(core=("pager", Area.PAGER)).core_spec
        self.assertEqual(spec, Core(frozenset({"pager"}), frozenset({Area.PAGER})), "text is a field key")


if __name__ == "__main__":
    unittest.main()
