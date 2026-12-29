"""`read()` end to end — the result shape, the verdict's exceptions and warnings, bytes, page 2.

Uses the map-format sample `board.json` (a board with a name header, a numbered pager with an address pattern).
"""

from __future__ import annotations

import copy
import json
import time
import unittest

from olssigo.results import reading_of
from support import sample_map, texts

from olssigo import errors
from olssigo.reader import read
from olssigo.measure import text_hash

URL = "https://board.example/list"


def board_html(rows=3, header="Notice", pager=True, extra="") -> str:
    items = "".join(f"<li>{100 + i} <span>2026.11.{i + 1:02d}</span></li>" for i in range(rows))
    nav = ('<div class="pager"><strong>1</strong><a href="?p=2">2</a><a href="?p=3">3</a></div>' if pager else "")
    return (f"<!doctype html><html><head>{extra}</head><body><section><h2>{header}<span class=\"blind\"> board</span>"
            f"</h2><ul>{items}</ul>{nav}</section></body></html>")


def board_map(**page_units):
    m = copy.deepcopy(sample_map("board"))
    base = m["meta"]["baseline"]["units"]["set_0"]
    base["headers"]["0"]["text_hash"] = text_hash("Notice")       # the sample carries a made-up hash
    del base["fields"]["text"]["label_hash"]
    m["page"]["units"]["set_0"].update(page_units)
    return m


class Collect:
    def __init__(self):
        self.got = []

    def __call__(self, w):
        self.got.append(w)

    def kinds(self):
        return [w.kind for w in self.got]


class Reading(unittest.TestCase):

    def test_the_result_shape(self) -> None:
        warn = Collect()
        res = read(board_html(), board_map(), URL, on_event=warn)
        self.assertEqual(res.format, "olssigo.read/1")
        self.assertEqual(res.page.verdict, "ok", texts(res.lists[0].problems))
        self.assertTrue(res.page.same_page)
        self.assertEqual(warn.kinds(), [])
        lst = res.lists[0]
        self.assertEqual(lst.key, "job_7f3a.list_0")
        self.assertEqual(lst.name, "Notice", "the name header's text, hidden parts left out")
        rows = lst.boxes[0].rows
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0].fields, {"text": "100 2026.11.01", "text_2": "2026.11.01"})
        self.assertEqual(rows[0].actions, [])
        self.assertNotIn("identity", rows[0], "the SDK gives no row identity")
        self.assertEqual(lst.boxes[0].headers, {"0": {"text": "Notice", "href": None}})
        self.assertEqual(lst.pagination["current"], 1)
        self.assertEqual(lst.pagination["next"], {"url": "https://board.example/list?p=2", "selector": None})
        self.assertEqual([p["n"] for p in lst.pagination["pages"]], [2, 3])
        again = json.loads(res.to_json())
        self.assertEqual(again["page"]["map_id"], board_map()["meta"]["id"])
        self.assertNotIn("_flat", again)
        flat = res.flat()
        self.assertEqual(flat[0]["list_key"], "job_7f3a.list_0")
        self.assertEqual(flat[0]["_list"], 1)
        self.assertEqual(flat[0]["_list_name"], "Notice")

    def test_bytes_in_the_page_encoding(self) -> None:
        html = board_html(header="\uacf5\uc9c0").encode("cp949")
        m = board_map()
        m["meta"]["baseline"]["units"]["set_0"]["headers"]["0"]["text_hash"] = text_hash("\uacf5\uc9c0")
        res = read(html, m, URL, headers={"Content-Type": "text/html; charset=euc-kr"})
        self.assertEqual(res.lists[0].name, "\uacf5\uc9c0")

    def test_stale_is_a_verdict(self) -> None:
        html = "<!doctype html><html><body><p>moved</p></body></html>"
        res = read(html, board_map(), URL)
        self.assertEqual(res.page.verdict, "stale")
        self.assertIn("no lists matched", texts(res.lists[0].problems))

    def test_blocked(self) -> None:
        got = reading_of(read("<html><body>Too many requests</body></html>", board_map(), URL, status=429,
                              headers={"Retry-After": "30"}), status=429, headers={"Retry-After": "30"})
        self.assertEqual((got.verdict, got.retry_after), ("blocked", 30.0))
        self.assertIn("http 429", texts(got.problems))

    def test_needs_browser(self) -> None:
        m = board_map(in_raw_html=False)
        self.assertTrue(read(board_html(rows=0), m, URL).page.needs_browser)
        self.assertEqual(reading_of(read(board_html(rows=0), m, URL)).verdict, "needs_browser")
        self.assertTrue(reading_of(read(board_html(rows=0), m, URL)).try_browser)
        self.assertEqual(read(board_html(), m, URL, rendered=True).page.verdict, "ok")
        unknown = board_map(in_raw_html=None)
        self.assertTrue(read("<html><body></body></html>", unknown, URL).page.needs_browser)
        # the scan saw records in the plain HTML, and now the list's box is empty and a script fills it
        was_html = board_map(in_raw_html=True)
        shell = board_html(rows=0, extra='<script src="/app.js"></script>')
        seen = Collect()
        self.assertTrue(read(shell, was_html, URL, on_event=seen).page.needs_browser)
        self.assertEqual(seen.kinds(), [], "no stale alarm before the browser read — and a verdict is no event")
        self.assertEqual(read(shell, was_html, URL, rendered=True).page.verdict, "stale",
                         "a browser read that still finds nothing is stale")
        self.assertEqual(read(board_html(rows=0), was_html, URL).page.needs_browser, False,
                         "an empty box with no script is not a script page")

    def test_a_list_the_scan_did_not_find_in_the_plain_html_and_this_html_holds(self) -> None:
        """`in_raw_html` False: HTML with half of the scan's records or more gets the usual verdict, on any page number;
        less is `needs_browser`, and the rows come all the same."""
        m = board_map(in_raw_html=False)
        m["meta"]["baseline"]["units"]["set_0"]["record_count"] = 20
        for rows, page_no, verdict in ((20, 1, "ok"), (20, 2, "ok"), (10, 1, "ok"), (10, 2, "ok"),
                                       (9, 1, "needs_browser"), (1, 1, "needs_browser"), (0, 1, "needs_browser"),
                                       (3, 9, "needs_browser")):
            with self.subTest(rows=rows, page_no=page_no):
                reading = reading_of(read(board_html(rows=rows), m, URL, page_no=page_no))
                self.assertEqual(reading.verdict, verdict, texts(reading.problems))
                self.assertEqual(len(reading.rows()), rows)
        whole = reading_of(read(board_html(rows=3), m, URL, page_no=9, rendered=True), rendered=True)
        self.assertEqual((whole.verdict, len(whole.rows())), ("ok", 3), "you say that the HTML is the whole page")

    def test_every_list_the_scan_did_not_find_has_to_be_there(self) -> None:
        m = board_map(in_raw_html=False)
        second = copy.deepcopy(m["extract"]["lists"][0])
        second.update(list_id="list_1", key="job_7f3a.list_1", list_selector="article", paginations=[])
        second["sets"][0].update(set_id="set_1", key="job_7f3a.set_1")
        m["extract"]["lists"].append(second)
        bases = m["meta"]["baseline"]["units"]
        bases["set_1"] = {k: v for k, v in bases["set_0"].items() if k != "paginations"}
        m["page"]["units"]["set_1"] = dict(m["page"]["units"]["set_0"])
        other = board_html(pager=False).split("<section>")[1].split("</section>")[0]
        both = board_html().replace("</section>", f"</section><article>{other}</article>")
        self.assertEqual(reading_of(read(board_html(), m, URL)).verdict, "needs_browser", "only one of the two")
        reading = reading_of(read(both, m, URL))
        self.assertEqual((reading.verdict, len(reading.rows())), ("ok", 6), texts(reading.problems))

    def test_unknown_map_version(self) -> None:
        m = board_map()
        m["meta"]["version"] = 99
        with self.assertRaises(errors.UnknownMapVersion):
            read(board_html(), m, URL)

    def test_other_page_and_vendor_seen(self) -> None:
        warn = Collect()
        script = '<script src="https://challenges.cloudflare.com/turnstile/v0/api.js"></script>'
        res = read(board_html(extra=script), board_map(), "https://board.example/other", on_event=warn)
        self.assertFalse(res.page.same_page)
        self.assertEqual(res.page.vendors_seen, ["cloudflare"])
        self.assertEqual(res.page.verdict, "ok", "a vendor seen with the data intact is not a block")
        self.assertEqual(warn.kinds(), ["other_page", "vendor_seen"])

    def test_page_two_does_not_compare_counts(self) -> None:
        res = read(board_html(rows=1), board_map(), URL + "?p=3", page_no=3)
        self.assertEqual(res.page.verdict, "ok", texts(res.lists[0].problems))
        first = read(board_html(rows=1), board_map(), URL)
        self.assertEqual(first.page.verdict, "degraded")
        self.assertIn("records 3 -> 1", texts(first.lists[0].problems))

    def test_degraded_is_no_event(self) -> None:
        warn = Collect()
        res = read(board_html(rows=1), board_map(), URL, on_event=warn)
        self.assertEqual((res.page.verdict, warn.kinds()), ("degraded", []), "the verdict says it — no event")

    def test_links_not_addresses(self) -> None:
        m = board_map()
        m["extract"]["lists"][0]["sets"][0]["fields"].append(
            {"key": "link", "selector": "a.v", "type": "URL", "attr": "href", "is_hidden": False})
        html = board_html().replace("<span>", '<a class="v" href="javascript:view(1)">v</a><span>')
        warn = Collect()
        res = read(html, m, URL, on_event=warn)
        self.assertEqual(res.lists[0].links_not_addresses, ["link"])
        self.assertEqual(res.lists[0].boxes[0].rows[0].fields["link"], "javascript:view(1)", "the value stays as is")
        self.assertIn("link_not_address", warn.kinds())

    def test_logging_without_a_handler(self) -> None:
        m = board_map()
        m["extract"]["lists"][0]["sets"][0]["fields"].append(
            {"key": "link", "selector": "a.v", "type": "URL", "attr": "href", "is_hidden": False})
        html = board_html().replace("<span>", '<a class="v" href="javascript:view(1)">v</a><span>')
        with self.assertLogs("olssigo", level="INFO") as logs:
            read(html, m, URL)
        self.assertIn("link_not_address", logs.output[0])


class Speed(unittest.TestCase):
    """The speed goal — 1 MB · three lists · 200 rows each read under 100 ms on one core. A warning, not a failure."""

    def test_one_megabyte(self) -> None:
        cell = ("<li class=\"item\"><a class=\"t\" href=\"/p/{i}\">Item {i} <span class=\"sr\">(opens)</span></a>"
                "<span class=\"price\">{i}.00</span><time>2026-11-{d:02d}</time><p class=\"desc\">{pad}</p></li>")
        pad = "lorem ipsum dolor sit amet " * 6
        sections = "".join(
            f"<section class=\"s{n}\"><ul>" + "".join(cell.format(i=i, d=i % 28 + 1, pad=pad) for i in range(200))
            + "</ul></section>" for n in range(3))
        filler = "<div class=\"ad\">" + ("x" * 1000) + "</div>"
        html = f"<html><body>{sections}{filler * (1_000_000 // 1100 - len(sections) // 1100)}</body></html>"
        fields = [{"key": "title", "selector": "a.t", "type": "TEXT", "attr": "text", "is_hidden": False,
                   "hidden_parts": ["span.sr"]},
                  {"key": "link", "selector": "a.t", "type": "URL", "attr": "href", "is_hidden": False},
                  {"key": "price", "selector": "span.price", "type": "TEXT", "attr": "text", "is_hidden": False},
                  {"key": "date", "selector": "time", "type": "DATE", "attr": "text", "is_hidden": False}]
        the_map = {"meta": {"format": "olssigo-map", "version": 4, "id": "map_speed", "baseline": {"units": {}}},
                   "page": {"key": "shop.test/list", "url": "https://shop.test/list", "units": {}},
                   "extract": {"lists": [{"list_id": f"list_{n}", "key": f"k.list_{n}",
                                          "list_selector": f"section.s{n}",
                                          "instance_key": None, "block": True, "headers": [], "paginations": [],
                                          "sets": [{"set_id": f"set_{n}", "key": f"k.set_{n}",
                                                    "record_selector": "li.item",
                                                    "fields": fields, "headings": [], "actions": []}]}
                                         for n in range(3)], "records": []}}
        read(html, the_map, "https://shop.test/list")            # warm the selector cache
        start = time.perf_counter()
        res = read(html, the_map, "https://shop.test/list")
        took = (time.perf_counter() - start) * 1000
        self.assertEqual(sum(len(b.rows) for ln in res.lists for b in ln.boxes), 600)
        if took > 100:
            import warnings
            warnings.warn(f"read took {took:.0f} ms for {len(html) / 1e6:.2f} MB (target 100 ms)", stacklevel=2)
        print(f"\n  speed: {len(html) / 1e6:.2f} MB · 3 lists · 600 rows → {took:.0f} ms")


if __name__ == "__main__":
    unittest.main()
