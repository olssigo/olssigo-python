"""The response is told apart before the verdict table: gone → unavailable → moved; 403 · 429 · 503 stay
`blocked`. Only `stale` is a map problem. A verdict is never an exception, and never an event."""

from __future__ import annotations

import unittest

from olssigo import Area, Verdict
from olssigo.reader import read
from olssigo.results import reading_of
from support import kinds, texts
from world import MAIN, URL, html_challenge, html_error, html_v1, html_v2, map_v1


class Kinds:
    def __init__(self) -> None:
        self.got: list = []

    def __call__(self, e) -> None:
        self.got.append(e)

    def kinds(self) -> list:
        return [e.kind for e in self.got]


def reading(html: str, url: str = URL, **kw):
    seen = Kinds()
    status, headers = kw.get("status"), kw.get("headers")
    got = reading_of(read(html, map_v1(), url, on_event=seen, **kw), status=status, headers=headers)
    return got, seen


class K01Gone(unittest.TestCase):

    def test_K01_404_and_410_are_gone(self) -> None:
        for code in (404, 410):
            with self.subTest(code):
                got, seen = reading(html_error(code), status=code)
                self.assertEqual(got.verdict, Verdict.GONE)
                self.assertEqual(texts(got.problems), [f"http {code}"])
                self.assertEqual((set(kinds(got.problems)), {p.area for p in got.problems}), ({None}, {Area.RESPONSE}))
                self.assertNotIn("stale", seen.kinds(), "a vanished page is not a map problem")
                self.assertNotIn("gone", seen.kinds(), "a verdict is not an event")

    def test_K01_gone_even_when_records_show(self) -> None:
        self.assertEqual(reading(html_v1(), status=404)[0].verdict, Verdict.GONE)

    def test_K01_every_unit_says_it(self) -> None:
        res = read(html_error(404), map_v1(), URL, status=404)
        self.assertEqual({u.verdict for u in res.lists}, {"gone"})


class K02UnavailableOrBlocked(unittest.TestCase):

    def test_K02_500_502_504_are_unavailable(self) -> None:
        for code in (500, 502, 504):
            with self.subTest(code):
                got, _ = reading(html_error(code), status=code)
                self.assertEqual((got.verdict, texts(got.problems)), (Verdict.UNAVAILABLE, [f"http {code}"]))

    def test_K02_503_stays_blocked(self) -> None:
        """503 stays the verdict table's `blocked` — a maintenance page and a bot wall both answer it."""
        got, _ = reading(html_error(503), status=503)
        self.assertEqual(got.verdict, Verdict.BLOCKED)
        self.assertIn("http 503", texts(got.problems))

    def test_K02_503_with_a_challenge_page_is_blocked(self) -> None:
        self.assertEqual(reading(html_challenge(), status=503)[0].verdict, Verdict.BLOCKED)

    def test_K02_retry_after_rides_on_unavailable(self) -> None:
        got, _ = reading(html_error(502), status=502, headers={"Retry-After": "120"})
        self.assertEqual(got.retry_after, 120.0)


class K03Moved(unittest.TestCase):

    def test_K03_final_url_on_another_page_is_moved(self) -> None:
        got, _ = reading(html_v1(), status=200, final_url=MAIN)
        self.assertEqual(got.verdict, Verdict.MOVED)
        self.assertIn("moved to board.example/", texts(got.problems))

    def test_K03_login_redirect_is_moved(self) -> None:
        got, _ = reading(html_v2(), status=200, final_url="https://board.example/member/login.do?next=%2Flist")
        self.assertEqual(got.verdict, Verdict.MOVED)
        self.assertTrue(any(r.startswith("moved to board.example/member/login.do") for r in texts(got.problems)))

    def test_K03_another_address_that_lands_on_the_maps_page_is_not_moved(self) -> None:
        """The site's home was asked and redirected to the map's page — the data is the map's page's."""
        res = read(html_v1(), map_v1(), MAIN, status=200, final_url=URL)
        self.assertEqual(res.page.verdict, "ok")

    def test_K03_another_address_on_purpose_is_not_moved(self) -> None:
        """Not redirected — the map read on another address on purpose is the table's to judge."""
        other = "https://board.example/list?bbsNo=12"
        res = read(html_v1(), map_v1(), other, status=200, final_url=other)
        self.assertNotEqual(res.page.verdict, "moved")

    def test_K03_page_two_of_the_same_page_is_not_moved(self) -> None:
        res = read(html_v1(), map_v1(), URL + "?p=2", status=200, final_url=URL + "?p=2", page_no=2)
        self.assertEqual(res.page.verdict, "ok")

    def test_K03_no_final_url_no_moved(self) -> None:
        self.assertEqual(read(html_v1(), map_v1(), URL, status=200).page.verdict, "ok")


class K04Order(unittest.TestCase):
    """The verdict table's order."""

    def test_K04_the_order(self) -> None:
        for status, final, html, word in ((404, MAIN, html_error(404), Verdict.GONE),
                                          (500, MAIN + "error.html", html_error(500), Verdict.UNAVAILABLE),
                                          (200, MAIN, html_v2(), Verdict.MOVED),
                                          (403, None, html_error(403), Verdict.BLOCKED),
                                          (200, URL, html_v2(), Verdict.STALE)):
            with self.subTest(word):
                self.assertEqual(reading(html, status=status, final_url=final)[0].verdict, word)


if __name__ == "__main__":
    unittest.main()
