"""The response is told apart before the verdict table: gone → unavailable → moved; 403 · 429 · 503 stay
`blocked`. Only `stale` is a map problem."""

from __future__ import annotations

import unittest

from olssigo import errors
from olssigo.reader import read
from world import MAIN, URL, html_challenge, html_error, html_v1, html_v2, map_v1


class Kinds:
    def __init__(self) -> None:
        self.got: list = []

    def __call__(self, e) -> None:
        self.got.append(e)

    def kinds(self) -> list:
        return [e.kind for e in self.got]


class K01Gone(unittest.TestCase):

    def test_K01_404_and_410_are_gone(self) -> None:
        for code in (404, 410):
            with self.subTest(code):
                seen = Kinds()
                with self.assertRaises(errors.PageGone) as caught:
                    read(html_error(code), map_v1(), URL, status=code, on_event=seen)
                err = caught.exception
                self.assertEqual(err.result.page.verdict, "gone")
                self.assertEqual(err.reason, f"http {code}")
                self.assertIn("gone", seen.kinds())
                self.assertNotIn("stale", seen.kinds(), "a vanished page is not a map problem")

    def test_K01_gone_even_when_records_show(self) -> None:
        with self.assertRaises(errors.PageGone):
            read(html_v1(), map_v1(), URL, status=404)

    def test_K01_gone_is_not_map_stale(self) -> None:
        self.assertFalse(issubclass(errors.PageGone, errors.MapStale))
        res = read(html_error(404), map_v1(), URL, status=404, check=False)
        self.assertEqual(res.page.verdict, "gone")
        self.assertEqual({u.verdict for u in res.lists}, {"gone"})


class K02UnavailableOrBlocked(unittest.TestCase):

    def test_K02_500_502_504_are_unavailable(self) -> None:
        for code in (500, 502, 504):
            with self.subTest(code):
                seen = Kinds()
                with self.assertRaises(errors.PageUnavailable) as caught:
                    read(html_error(code), map_v1(), URL, status=code, on_event=seen)
                self.assertEqual(caught.exception.result.page.verdict, "unavailable")
                self.assertEqual(caught.exception.reason, f"http {code}")
                self.assertIn("unavailable", seen.kinds())

    def test_K02_503_stays_blocked(self) -> None:
        """503 stays the verdict table's `blocked` — a maintenance page and a bot wall both answer it."""
        with self.assertRaises(errors.PageBlocked) as caught:
            read(html_error(503), map_v1(), URL, status=503)
        self.assertEqual(caught.exception.result.page.verdict, "blocked")
        self.assertEqual(caught.exception.reason, "http 503")

    def test_K02_503_with_a_challenge_page_is_blocked(self) -> None:
        seen = Kinds()
        with self.assertRaises(errors.PageBlocked) as caught:
            read(html_challenge(), map_v1(), URL, status=503, on_event=seen)
        self.assertEqual(caught.exception.result.page.verdict, "blocked")
        self.assertIn("blocked", seen.kinds())

    def test_K02_retry_after_rides_on_unavailable(self) -> None:
        with self.assertRaises(errors.PageUnavailable) as caught:
            read(html_error(502), map_v1(), URL, status=502, headers={"Retry-After": "120"})
        self.assertEqual(caught.exception.retry_after, 120.0)


class K03Moved(unittest.TestCase):

    def test_K03_final_url_on_another_page_is_moved(self) -> None:
        seen = Kinds()
        with self.assertRaises(errors.PageMoved) as caught:
            read(html_v1(), map_v1(), URL, status=200, final_url=MAIN, on_event=seen)
        err = caught.exception
        self.assertEqual(err.final_url, MAIN)
        self.assertEqual(err.result.page.verdict, "moved")
        self.assertIn("moved to board.example/", err.result.lists[0].reasons)
        self.assertIn("moved", seen.kinds())

    def test_K03_login_redirect_is_moved(self) -> None:
        with self.assertRaises(errors.PageMoved) as caught:
            read(html_v2(), map_v1(), URL, status=200, final_url="https://board.example/member/login.do?next=%2Flist")
        self.assertTrue(any(r.startswith("moved to board.example/member/login.do")
                            for r in caught.exception.result.lists[0].reasons))

    def test_K03_another_address_that_lands_on_the_maps_page_is_not_moved(self) -> None:
        """The site's home was asked and redirected to the map's page — the data is the map's page's."""
        seen = Kinds()
        res = read(html_v1(), map_v1(), MAIN, status=200, final_url=URL, on_event=seen)
        self.assertEqual(res.page.verdict, "ok")
        self.assertNotIn("moved", seen.kinds())

    def test_K03_another_address_on_purpose_is_not_moved(self) -> None:
        """Not redirected — the map read on another address on purpose is the table's to judge."""
        other = "https://board.example/list?bbsNo=12"
        res = read(html_v1(), map_v1(), other, status=200, final_url=other, check=False)
        self.assertNotEqual(res.page.verdict, "moved")

    def test_K03_page_two_of_the_same_page_is_not_moved(self) -> None:
        res = read(html_v1(), map_v1(), URL + "?p=2", status=200, final_url=URL + "?p=2", page_no=2)
        self.assertEqual(res.page.verdict, "ok")

    def test_K03_no_final_url_no_moved(self) -> None:
        self.assertEqual(read(html_v1(), map_v1(), URL, status=200).page.verdict, "ok")


class K04Order(unittest.TestCase):
    """The verdict table's order, through `read`."""

    def test_K04_gone_wins_over_moved(self) -> None:
        with self.assertRaises(errors.PageGone):
            read(html_error(404), map_v1(), URL, status=404, final_url=MAIN)

    def test_K04_unavailable_wins_over_moved(self) -> None:
        with self.assertRaises(errors.PageUnavailable):
            read(html_error(500), map_v1(), URL, status=500, final_url=MAIN + "error.html")

    def test_K04_moved_wins_over_stale(self) -> None:
        with self.assertRaises(errors.PageMoved):
            read(html_v2(), map_v1(), URL, status=200, final_url=MAIN)

    def test_K04_stale_only_at_200_same_page(self) -> None:
        seen = Kinds()
        with self.assertRaises(errors.MapStale):
            read(html_v2(), map_v1(), URL, status=200, final_url=URL, on_event=seen)
        self.assertIn("stale", seen.kinds())

    def test_K04_check_false_gives_the_words_without_raising(self) -> None:
        for status, final, word in ((404, None, "gone"), (500, None, "unavailable"), (200, MAIN, "moved"),
                                    (403, None, "blocked"), (200, URL, "stale")):
            with self.subTest(word):
                html = html_v2() if word == "stale" else html_error(status)
                self.assertEqual(read(html, map_v1(), URL, status=status, final_url=final, check=False).page.verdict,
                                 word)


if __name__ == "__main__":
    unittest.main()
