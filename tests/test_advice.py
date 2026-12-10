"""`page.advice` through `Olssigo.read`: what to try next, cheapest first, with the evidence (`why`) and the values
(`data`) — the verdict stays as it is. The rule table itself is checked case by case in its own test."""

from __future__ import annotations

import json
import unittest

from fake_server import KEY, FakeServer, no_sleep
from gathered import gathered
from olssigo import Advice, AdviceKind, Olssigo, Verdict, errors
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

    def kinds(self, page) -> list:
        return [a.kind for a in page.advice]

    def test_too_many_requests_waits_then_slows_down(self) -> None:
        page = self.kit.read(limit_screen(), URL, status=429, headers={"Retry-After": "120"})
        self.assertEqual(page.verdict, Verdict.BLOCKED, "the verdict stays")
        self.assertEqual(self.kinds(page), [AdviceKind.WAIT, AdviceKind.SLOW_DOWN])
        wait, slow = page.advice
        self.assertEqual(wait.data, {"retry_after": 120.0})
        self.assertEqual(slow.data, {"delay": 3.0})
        self.assertIn("http 429", wait.why)
        self.assertEqual(wait.text, "The site asked to wait. Try again after retry_after seconds.")

    def test_a_503_that_asks_to_wait_carries_retry_after(self) -> None:
        page = self.kit.read(limit_screen(), URL, status=503, headers={"Retry-After": "60"})
        self.assertEqual((page.retry_after, self.kinds(page)), (60.0, [AdviceKind.WAIT, AdviceKind.SLOW_DOWN]))
        with self.assertRaises(errors.PageBlocked) as caught:
            self.kit.read(limit_screen(), URL, status=503, headers={"Retry-After": "60"}, raise_on=(Verdict.BLOCKED,))
        self.assertEqual(caught.exception.retry_after, 60.0)
        page = self.kit.read(limit_screen(), URL, status=503)
        self.assertEqual((page.retry_after, self.kinds(page)), (None, [AdviceKind.RENDER, AdviceKind.CHANGE_NETWORK]))

    def test_a_plain_block_screen_says_render_first(self) -> None:
        page = self.kit.read(limit_screen(), URL)
        self.assertEqual(page.verdict, Verdict.BLOCKED)
        self.assertEqual(self.kinds(page), [AdviceKind.RENDER, AdviceKind.CHANGE_NETWORK])
        render = page.advice[0]
        self.assertEqual(render.data["viewport"], VIEWPORT, "the map's window size")
        self.assertEqual(render.data["locale"], self.map["page"]["identity"]["locale"])
        self.assertIn("read without a browser", render.why)
        self.assertTrue(any(r.startswith("page elements") for r in render.why))
        self.assertEqual(page.advice[1].data, {"proxy": None}, "no proxy set for this page")

    def test_a_rendered_check_screen_says_challenge(self) -> None:
        page = self.kit.read(check_screen(), URL, rendered=True)
        self.assertEqual(page.verdict, Verdict.BLOCKED)
        self.assertTrue(page.challenge_marks)
        self.assertEqual(self.kinds(page), [AdviceKind.CHALLENGE, AdviceKind.SLOW_DOWN])
        self.assertIn("human-check marks on the page", page.advice[0].why)

    def test_the_real_page_has_no_advice(self) -> None:
        page = self.kit.read(big_page(), URL)
        self.assertEqual((page.verdict, page.advice), (Verdict.OK, []))

    def test_a_broken_page_says_rescan(self) -> None:
        page = self.kit.read(big_page(record_tag="p"), URL)
        self.assertEqual(self.kinds(page), [AdviceKind.RESCAN])

    def test_an_address_without_a_map_says_scan(self) -> None:
        page = self.kit.read("<html><body></body></html>", "https://elsewhere.test/x")
        self.assertEqual(page.verdict, Verdict.NO_MAP)
        self.assertEqual(self.kinds(page), [AdviceKind.SCAN])

    def test_the_json_carries_the_advice(self) -> None:
        page = self.kit.read(limit_screen(), URL)
        data = json.loads(page.to_json())
        self.assertEqual([a["kind"] for a in data["advice"]], ["render", "change_network"])
        self.assertEqual(set(data["advice"][0]), {"kind", "text", "why", "data"})
        self.assertIs(data["challenge_marks"], False)
        self.assertIsInstance(page.advice[0], Advice)


if __name__ == "__main__":
    unittest.main()
