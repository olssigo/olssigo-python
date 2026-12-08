"""Signals — each unit of a read carries the scan's numbers next to this read's; they never change the verdict
or the events, and a number the scan did not record is None."""

from __future__ import annotations

import copy
import unittest

from olssigo.reader import read
from test_read import URL, Collect, board_html, board_map

GIF = "data:image/gif;base64,R0lGOD"


def with_link(m: dict) -> dict:
    """The board with a link and an image field per row (scan: every row had its own link and picture)."""
    m = copy.deepcopy(m)
    s = m["extract"]["lists"][0]["sets"][0]
    s["fields"] += [{"key": "link", "selector": "a", "type": "URL", "attr": "href", "is_hidden": False},
                    {"key": "img", "selector": "img", "type": "IMAGE", "attr": "src", "is_hidden": False}]
    base = m["meta"]["baseline"]["units"]["set_0"]["fields"]
    base["link"] = {"match_rate": 1, "value_rate": 1}
    base["img"] = {"match_rate": 1, "value_rate": 1}
    return m


def linked_html(links, images) -> str:
    items = "".join(f'<li>{100 + i} <span>2026.11.{i + 1:02d}</span><a href="{a}">go</a><img src="{p}"></li>'
                    for i, (a, p) in enumerate(zip(links, images, strict=True)))
    return (f'<!doctype html><html><body><section><h2>Notice<span class="blind"> board</span></h2><ul>{items}</ul>'
            '<div class="pager"><strong>1</strong><a href="?p=2">2</a><a href="?p=3">3</a></div></section></body>'
            '</html>')


class Signals(unittest.TestCase):

    def test_the_scans_numbers_next_to_this_reads(self) -> None:
        res = read(board_html(), board_map(), URL)
        sig = res.lists[0].signals
        self.assertEqual(sig["records"], {"scan": 3, "now": 3})
        self.assertEqual(sig["fields"]["text_2"], {"fill_scan": 1.0, "fill_now": 1.0, "same_now": False,
                                                   "placeholder_now": None,
                                                   "shape_scan": {"digits": "most", "length": "short"},
                                                   "shape_now": {"digits": "most", "length": "short"}})
        self.assertIn("signals", res.to_dict()["lists"][0])

    def test_a_field_emptied_in_some_rows_shows_and_the_verdict_stays(self) -> None:
        """The date is gone from one of three rows: fill_now 0.67, the verdict is what the table says."""
        html = board_html().replace("<span>2026.11.02</span>", "")
        events = Collect()
        res = read(html, board_map(), URL, on_event=events)
        self.assertEqual(round(res.lists[0].signals["fields"]["text_2"]["fill_now"], 2), 0.67)
        self.assertEqual(res.lists[0].signals["fields"]["text_2"]["fill_scan"], 1.0)
        self.assertEqual(res.page.verdict, "ok", "signals do not make a verdict")
        self.assertEqual(events.kinds(), [])

    def test_every_link_the_same_shows(self) -> None:
        """Every link became '#': same_now True; the verdict is the table's."""
        res = read(linked_html(["#"] * 3, ["/a.png", "/b.png", "/c.png"]), with_link(board_map()), URL)
        self.assertIs(res.lists[0].signals["fields"]["link"]["same_now"], True)
        self.assertIs(res.lists[0].signals["fields"]["img"]["same_now"], False)
        self.assertEqual(res.page.verdict, "ok")

    def test_placeholder_images_show(self) -> None:
        """Lazy images left as `data:` placeholders: the share, for link and image fields only."""
        res = read(linked_html(["/1", "/2", "/3"], [GIF, GIF, "/c.png"]), with_link(board_map()), URL)
        fields = res.lists[0].signals["fields"]
        self.assertEqual(fields["img"]["placeholder_now"], 0.6667)
        self.assertEqual(fields["link"]["placeholder_now"], 0.0)
        self.assertIsNone(fields["text_2"]["placeholder_now"], "not an address field")
        self.assertEqual(res.page.verdict, "ok")

    def test_what_the_scan_did_not_record_is_none(self) -> None:
        m = board_map()
        base = m["meta"]["baseline"]["units"]["set_0"]
        del base["record_count"]
        del base["fields"]["text_2"]["value_rate"], base["fields"]["text_2"]["match_rate"], base["fields"]["text_2"][
            "shape"]
        sig = read(board_html(), m, URL).lists[0].signals
        self.assertEqual(sig["records"], {"scan": None, "now": 3})
        self.assertIsNone(sig["fields"]["text_2"]["fill_scan"])
        self.assertIsNone(sig["fields"]["text_2"]["shape_scan"])

    def test_a_field_turned_off_has_no_signal(self) -> None:
        m = board_map()
        m["extract"]["lists"][0]["sets"][0]["fields"][1]["off"] = True
        self.assertNotIn("text_2", read(board_html(), m, URL).lists[0].signals["fields"])

    def test_nothing_read_says_nothing_now(self) -> None:
        res = read(board_html(rows=0), board_map(), URL, check=False)
        sig = res.lists[0].signals
        self.assertEqual(sig["records"]["now"], 0)
        self.assertIsNone(sig["fields"]["text_2"]["fill_now"])
        self.assertIsNone(sig["fields"]["text_2"]["shape_now"])

    def test_signals_ride_on_records_too(self) -> None:
        from olssigo import errors   # noqa: F401 — the detail sample has a single record
        from support import sample_map
        m = sample_map("detail")
        rec = m["extract"]["records"][0]
        res = read("<html><body></body></html>", m, m["page"]["url"], check=False, rendered=True)
        self.assertIn("signals", res.to_dict()["records"][0])
        self.assertEqual(set(res.records[0].signals["fields"]), {f["key"] for f in rec["fields"] if not f.get("off")})


if __name__ == "__main__":
    unittest.main()
