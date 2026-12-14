"""What a reading says to try next — `try_browser` · `retry_after` · `should_rebuild` — from the advice rules the
SDK keeps inside (the rule table itself is checked case by case in its own test); the verdict stays as it
is."""

from __future__ import annotations

import json
import unittest

from fake_server import KEY, FakeServer, no_sleep
from gathered import gathered
from olssigo import Verdict
from legacy import Kit as Olssigo
from olssigo.advice import challenge_marks
from olssigo.dom import parse
from test_other_page import big_page, elements, limit_screen, sized_map
from test_read import URL

VIEWPORT = {"width": 1440, "height": 900}


def check_screen() -> str:
    """A made-up human-check screen: a widget script, a form with an input."""
    return ('<!doctype html><html><head><script src="/static/captcha/widget.js"></script></head><body><div class="box">'
            '<h1>Confirm you are a person</h1><form><input name="captcha_answer"><button>Go</button></form></div>'
            '</body></html>')


class Marks(unittest.TestCase):

    def test_a_check_screen_has_marks(self) -> None:
        self.assertTrue(challenge_marks(parse(check_screen())))

    def test_marks_need_an_input(self) -> None:
        page = '<html><body><script src="https://example.test/recaptcha/api.js"></script><p>Hi</p></body></html>'
        self.assertFalse(challenge_marks(parse(page)), "a widget script alone is not a check screen")
        self.assertTrue(challenge_marks(parse(page.replace("<p>Hi</p>", '<input name="q">'))))

    def test_names_are_matched_without_case(self) -> None:
        self.assertTrue(challenge_marks(parse('<div id="Challenge-Form"><input></div>')))
        self.assertFalse(challenge_marks(parse('<div id="form"><input></div>')))


class ThroughTheKit(unittest.TestCase):

    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        no_sleep(self)
        self.events: list = []
        size = elements(big_page())
        self.map = sized_map(raw=size, rendered=size)
        self.map["page"]["network"]["rate"] = {"delay_ms": 3000, "source": "user"}
        self.server.put(URL, body=self.map)
        self.kit = gathered(Olssigo(KEY, base_url=self.server.url, cache=__import__("olssigo").MemoryCache()),
                            self.events)
        self.kit.maps(group="default")
        self.server.clear()

    def test_too_many_requests_says_when(self) -> None:
        page = self.kit.read(limit_screen(), URL, status=429, headers={"Retry-After": "120"})
        self.assertEqual((page.verdict, page.retry_after, page.try_browser), (Verdict.BLOCKED, 120.0, False))
        self.assertIn("http 429", [p.text for p in page.problems])
        self.assertEqual(self.kit.page(URL).hints.delay, 3.0, "the delay you set for this site is in the hints")

    def test_a_503_that_asks_to_wait_carries_retry_after(self) -> None:
        page = self.kit.read(limit_screen(), URL, status=503, headers={"Retry-After": "60"})
        self.assertEqual((page.retry_after, page.try_browser), (60.0, False))
        page = self.kit.read(limit_screen(), URL, status=503)
        self.assertEqual((page.retry_after, page.try_browser), (None, True), "no wait asked — try a browser")

    def test_a_plain_block_screen_says_try_a_browser(self) -> None:
        page = self.kit.read(limit_screen(), URL)
        self.assertEqual((page.verdict, page.try_browser), (Verdict.BLOCKED, True))
        hints = self.kit.page(URL).hints
        self.assertEqual((hints.viewport, hints.locale), (VIEWPORT, self.map["page"]["identity"]["locale"]),
                         "open it with the map's window and languages")

    def test_a_rendered_check_screen_is_blocked_with_no_browser_to_try(self) -> None:
        page = self.kit.read(check_screen(), URL, rendered=True)
        self.assertEqual((page.verdict, page.challenge_marks, page.try_browser), (Verdict.BLOCKED, True, False))

    def test_the_real_page_says_nothing(self) -> None:
        page = self.kit.read(big_page(), URL)
        self.assertEqual((page.verdict, page.try_browser, page.retry_after), (Verdict.OK, False, None))

    def test_a_broken_page_says_rebuild_when_rebuilds_are_on(self) -> None:
        page = self.kit.read(big_page(record_tag="p"), URL)
        self.assertEqual((page.verdict, page.try_browser, page.should_rebuild), (Verdict.STALE, False, True))

    def test_an_address_without_a_map(self) -> None:
        page = self.kit.read("<html><body></body></html>", "https://elsewhere.test/x")
        self.assertEqual((page.verdict, page.try_browser, page.should_rebuild), (Verdict.NO_MAP, False, False))

    def test_the_json_carries_no_advice(self) -> None:
        data = json.loads(self.kit.read(limit_screen(), URL).to_json())
        self.assertNotIn("advice", data)
        self.assertEqual((data["try_browser"], data["challenge_marks"]), (True, False))


if __name__ == "__main__":
    unittest.main()
