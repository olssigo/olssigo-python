"""First maps from code — `pages.missing(urls)`, `pages.capture_script()`, `pages.build(captured, url=…)` and
`pages.build_status(urls)`: which addresses to make a map for, what is sent for one, what comes back as a value and as
one log line, and what became of the ones sent."""

from __future__ import annotations

import json
import unittest
from typing import Any, Dict, List, Optional
from unittest import mock

import olssigo
from olssigo import BuildReason, BuildStatus, EventKind, MemoryCache, Olssigo, RebuildRules, Rules, Verdict, settings
from olssigo.building import said
from olssigo.wire import urllib_transport
from fake_server import KEY, FakeServer, later, no_sleep, past
from world import URL, captured as rebuild_capture, html_v1, html_v2, map_v1, map_v2, nodes

BOARD = "https://www.board.example/bbs/list.php?code=notice&menu=3"
SECRETS = ("sid_cookie_name", "https://cdn.example/tracker.js", "/robots-text-only", "Notices — Board")


def captured(url: str = BOARD, html: Optional[str] = None, *, status: Optional[int] = 200,
             **page: Any) -> Dict[str, Any]:
    """What `pages.capture_script()` returns — the rebuild capture, and what the page is like."""
    out = rebuild_capture(html or html_v1(), url=url, status=status,
                          raw={"status": 200, "skeleton": [], "oversize": False})
    out.pop("access")
    out.update(charset="UTF-8", settled=True, truncated=False, node_count=len(out["nodes"]), grown=[], page={
        "checked_at": "2026-12-28T00:00:00.000Z", "title": "Notices — Board",
        "robots": {"status": 200, "text": "User-agent: *\nDisallow: /robots-text-only"}, "meta_robots": None,
        "scripts": ["https://cdn.example/tracker.js"], "cookies": ["sid_cookie_name"],
        "raw": {"url": url, "redirected": False, "headers": {}, "markers": []}, **page})
    return out


class WithServer(unittest.TestCase):

    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.server.add_group("grp_city", "City")
        self.server.build_maker = lambda body: map_v1()
        self.sleep = no_sleep(self)

    def pages(self, group: str = "grp_city", **kw: Any) -> olssigo.PageSet:
        pages = Olssigo(KEY, base_url=self.server.url, cache=kw.pop("cache", None)).group(group, **kw)
        self.server.clear()
        return pages

    def build(self, pages: olssigo.PageSet, url: str = BOARD, shot: Optional[Dict[str, Any]] = None, **kw: Any):
        return pages.build(shot or captured(url), url=url, **kw)

    def told(self, pages: olssigo.PageSet, *urls: str) -> List[Any]:
        return [(b.url, b.status.value, b.credits) for b in pages.build_status(urls or [BOARD])]


class Missing(WithServer):

    def put(self, url: str, **kw: Any) -> None:
        body = map_v1()
        pager = body["extract"]["lists"][0]["paginations"][0]
        pager["url_pattern"]["template"] = url + ("&" if "?" in url else "?") + "page={v}"
        self.server.put(url, body=body, group=kw.pop("group", "grp_city"), **kw)

    def test_the_same_address(self) -> None:
        self.put(BOARD)
        self.put("https://city.example/%EA%B3%B5%EC%A7%80")
        pages = self.pages()
        here = [BOARD, "https://board.example/bbs/list.php?menu=3&code=notice", BOARD + "&empty=", BOARD + "&page=1",
                BOARD + "&page=7#top", "http://www.board.example/bbs/list.php?code=notice&menu=3",
                "https://city.example/\uacf5\uc9c0", "https://city.example/\uacf5\uc9c0?page=2", "", "  \n"]
        self.assertEqual(pages.missing(here), [])
        self.assertEqual(self.server.seen(), [], "everything has a map: nothing asked")

    def test_another_address(self) -> None:
        self.put(BOARD)
        pages = self.pages()
        gone = ["https://board.example/bbs/list.php?code=free&menu=3", "https://board.example/bbs/list.php?code=notice",
                BOARD + "&cate=2", BOARD + "&page=1&cate=2", "https://board.example/bbs/view.php?code=notice&menu=3",
                "https://board.example/bbs/list.php"]
        self.assertEqual(pages.missing(gone), gone)
        self.assertEqual(self.server.syncs(), 1, "asked once, however many are missing")
        self.assertEqual(len(pages.find(gone[0])), 1, "find() still gives the pages on the path")

    def test_as_given_in_order_and_once(self) -> None:
        pages = self.pages()
        given = [" https://b.example/2 ", "https://a.example/1?x=1&y=2", "", "https://www.a.example/1?y=2&x=1",
                 "not an address", "https://b.example/2#frag", "not an address"]
        self.assertEqual(pages.missing(given), [given[0], given[1], "not an address"])
        self.assertEqual(pages.missing(iter(given)), [given[0], given[1], "not an address"], "any iterable")
        with self.assertRaises(TypeError):
            pages.missing(BOARD)                                    # one address, not a list of them

    def test_a_subgroup_counts(self) -> None:
        self.server.add_group("grp_sub", "Sub", "grp_city")
        self.put(BOARD, group="grp_sub")
        self.assertEqual(self.pages().missing([BOARD]), [])
        self.assertEqual(self.pages("default").missing([BOARD]), [BOARD], "another group has none")

    def test_it_learns_what_another_machine_made(self) -> None:
        pages = self.pages()
        kept = list(pages.events)
        self.put(BOARD)
        self.server.rename(BOARD.split("://")[1], "Notices")
        self.assertEqual(pages.missing([BOARD]), [], "within the sync interval too")
        self.assertEqual([p.url for p in pages], [BOARD], "the set has the new page")
        self.assertEqual(pages.events[:len(kept)], kept)

    def test_events_are_added_not_cleared(self) -> None:
        self.put(BOARD)
        pages = self.pages()
        self.server.edit(BOARD.split("://")[1])
        pages.missing(["https://a.example/new"])
        self.assertEqual([e.kind for e in pages.events], ["map_refreshed"])
        self.server.edit(BOARD.split("://")[1])
        pages.missing(["https://a.example/new"])
        self.assertEqual([e.kind for e in pages.events], ["map_refreshed", "map_refreshed"])

    def test_no_answer_uses_the_loaded_list(self) -> None:
        self.put(BOARD)
        pages = self.pages()
        self.server.fail(503, times=10)
        self.assertEqual(pages.missing([BOARD, "https://a.example/new"]), ["https://a.example/new"])
        self.assertEqual([e.kind for e in pages.events], ["cached_maps"])

    def test_what_is_being_made_is_left_out(self) -> None:
        new = [f"https://a.example/{n}" for n in range(4)]
        pages = self.pages()
        for made, url in ((map_v1(), new[0]), (None, new[1]), ("failed", new[2])):
            self.server.build_maker = lambda body, made=made: made
            self.build(pages, url)
            self.server.make_builds()
        self.server.build_maker = lambda body: map_v1()
        self.build(pages, new[3])
        for who in (pages, self.pages(cache=MemoryCache())):          # this machine, and another
            with self.assertLogs("olssigo", "WARNING") as logs:
                self.assertEqual(who.missing(new), [new[2]], "a failed one is given again at once")
            self.assertEqual([r.getMessage() for r in logs.records], [
                "missing: left out 2 without a map that were sent within a day (1 nothing_found, 1 pending) — "
                "pages.build_status(urls) has each"])
            self.assertEqual([p.url for p in who], [new[0]], "what is made is in the set")
        self.server.builds.clear()                                    # a day later
        with self.assertNoLogs("olssigo", "WARNING"):
            self.assertEqual(pages.missing(new), new[1:])

    def test_two_requests_however_long_the_list(self) -> None:
        many = [f"https://a.example/{n}" for n in range(500)] + ["not an address", "https://a.example/" + "x" * 9000]
        pages = self.pages()
        self.assertEqual(pages.missing(many), many)
        self.assertEqual([r.path for r in self.server.seen()], ["/v1/sdk/builds", "/v1/sdk/sync"])
        for request in self.server.seen():
            self.assertNotIn("a.example", str(request.query), "your addresses are not sent")

    def test_more_sent_than_one_answer_holds(self) -> None:
        self.server.builds_page_size = 2
        many = [f"https://a.example/{n}" for n in range(5)]
        pages = self.pages()
        for url in many:
            self.build(pages, url)
        self.assertEqual(pages.missing(many), [])
        self.assertEqual(self.told(pages, *many), [(url, "pending", None) for url in many])

    def test_no_answer_about_what_was_sent(self) -> None:
        """One sent again is not made again — the server gives the first one's."""
        pages = self.pages()
        self.build(pages)
        self.server.fail(503, path="/v1/sdk/builds", times=5, method="GET")
        self.assertEqual(pages.missing([BOARD]), [BOARD])
        self.assertEqual(self.build(pages).status, BuildStatus.PENDING)
        self.server.make_builds()
        self.assertEqual(self.server.credits_spent, 10)

    def test_pages_by_id_have_no_builds(self) -> None:
        self.put(BOARD)
        (page_id,) = [ln["page_id"] for ln in self.server.pages.values()]
        some = Olssigo(KEY, base_url=self.server.url).pages([page_id])
        self.server.clear()
        self.assertEqual(some.missing([BOARD, URL]), [URL])
        self.assertEqual([r.path for r in self.server.seen()], ["/v1/sdk/sync"])


class Build(WithServer):

    def test_taken(self) -> None:
        """It returns once the server has taken the page: no waiting, no question of how far it is."""
        pages = self.pages()
        result = self.build(pages)
        self.assertEqual(result.to_dict(), {
            "status": "pending", "reason": None, "url": BOARD, "final_url": BOARD, "http_status": 200,
            "title": "Notices — Board", "credits": None, "code": None})
        self.assertEqual((result.status, json.loads(result.to_json())), (BuildStatus.PENDING, result.to_dict()))
        self.assertEqual([r.path for r in self.server.seen()], ["/v1/sdk/builds"])
        self.assertFalse(self.sleep.called)

    def test_the_earlier_one_costs_nothing(self) -> None:
        pages = self.pages()
        self.build(pages)
        self.assertEqual((self.build(pages).status, self.build(pages).credits), (BuildStatus.PENDING, None))
        self.server.build_maker = lambda body: None
        self.server.make_builds()
        again = self.build(pages)
        self.assertEqual((again.status, again.credits, again.title), (BuildStatus.NOTHING_FOUND, 0, "Notices — Board"))
        self.assertEqual(self.build(pages, force=True).status, BuildStatus.PENDING, "made again")
        self.server.build_maker = lambda body: map_v1()
        self.server.make_builds()
        again = self.build(pages)                                     # the set does not know it yet
        self.assertEqual((again.status, again.credits), (BuildStatus.CREATED, 0))
        self.assertEqual([p.url for p in pages.refresh()], [BOARD], "at once, within the sync interval")
        self.assertEqual(self.build(pages).reason, BuildReason.EXISTS)
        self.assertEqual(self.server.credits_spent, 12)

    def test_nothing_is_sent(self) -> None:
        self.server.put(BOARD, body=map_v1(), group="grp_city")
        pages = self.pages()
        new = "https://a.example/list"
        many, blank = captured(new), captured(new)
        many["truncated"] = True
        blank["nodes"] = []
        cases = [(BOARD, captured(), BuildReason.EXISTS), (new, captured(new, status=404), BuildReason.STATUS),
                 (new, captured("https://a.example/login"), BuildReason.OTHER_PAGE),
                 (new, blank, BuildReason.BLANK), (new, many, BuildReason.TOO_MANY_NODES)]
        for url, shot, reason in cases:
            with self.subTest(reason):
                for force in (False, True):
                    result = pages.build(shot, url=url, force=force)
                    self.assertEqual((result.status, result.reason, result.credits), (BuildStatus.SKIPPED, reason, 0))
                    self.assertEqual((result.final_url, result.http_status), (shot["url"], shot["status"]))
        self.assertEqual(pages.build(captured(), url="not an address").reason, BuildReason.OTHER_PAGE)
        self.assertEqual(self.server.seen(), [])

    def test_the_model_limit_already_known(self) -> None:
        pages = self.pages()
        pages._client._rebuilds._model_list()
        shot = captured()
        shot["nodes"] = nodes(5001)
        self.assertEqual(pages.build(shot, url=BOARD).reason, BuildReason.TOO_MANY_NODES)
        self.assertEqual(self.server.build_bodies, [])
        self.assertIn('"max_nodes": 5000', pages.capture_script())

    def test_not_taken(self) -> None:
        doors = "/v1/sdk/builds"
        cases = [((422, "validation_failed"), BuildReason.REFUSED, "validation_failed"),
                 ((409, "query_not_saved"), BuildReason.REFUSED, "query_not_saved"),
                 ((413, "payload_too_large"), BuildReason.REFUSED, "payload_too_large"),
                 ((413, None), BuildReason.REFUSED, None),
                 ((422, "node_limit_exceeded"), BuildReason.TOO_MANY_NODES, None),
                 ((402, "insufficient_credits"), BuildReason.NO_CREDITS, None),
                 ((403, "rescans_off"), BuildReason.SERVER_OFF, None),
                 ((503, "store_busy"), BuildReason.SERVER, None),
                 ((503, "queue_full"), BuildReason.BUSY, None),
                 ((426, "client_too_old"), BuildReason.SDK_TOO_OLD, None)]
        pages = self.pages()
        for (status, code), reason, given in cases:
            with self.subTest(code or status):
                self.server.fail(status, path=doors, code=code)
                result = self.build(pages)
                self.assertEqual((result.status, result.reason, result.code, result.credits),
                                 (BuildStatus.SKIPPED, reason, given, None if reason == BuildReason.SERVER else 0))
        self.assertEqual(self.server.credits_spent, 0)

    def test_taken_but_the_answer_was_lost(self) -> None:
        """The server may have taken the page: what it spent is not known. The next `build()` is given that one."""
        pages, take = self.pages(), self.server._build

        def lost(payload: Dict[str, Any]) -> Any:
            take(payload)
            return 503, {}, {"code": "injected"}
        with mock.patch.object(self.server, "_build", lost):
            result = self.build(pages)
        self.assertEqual((result.status, result.reason, result.credits),
                         (BuildStatus.SKIPPED, BuildReason.SERVER, None))
        self.assertEqual(self.build(pages).status, BuildStatus.PENDING)
        self.server.make_builds()
        self.assertEqual(self.server.credits_spent, 10, "made once")

    def test_an_answer_with_nothing_in_it(self) -> None:
        """Cut off on its way, or a proxy's own: no exception, and what became of the page is not known."""
        for empty in (b"", b"null", b"[]"):
            def door(method: str, url: str, headers: Any, body: Any, timeout: float, empty: bytes = empty) -> Any:
                if "/v1/sdk/builds" in url:
                    return 202, {}, empty
                return urllib_transport(method, url, headers, body, timeout)
            with self.subTest(empty), self.assertLogs("olssigo", "WARNING") as logs:
                pages = Olssigo(KEY, base_url=self.server.url, cache=None, transport=door).group("grp_city")
                result = self.build(pages)
                self.assertEqual((result.reason, result.credits), (BuildReason.SERVER, None))
                self.assertEqual(self.told(pages), [])
                self.assertIn("what was sent within a day is not known", logs.output[-1])

    def test_a_full_line_is_waited_for(self) -> None:
        full = {"path": "/v1/sdk/builds", "headers": {"Retry-After": "30"}, "code": "too_many_open_jobs"}
        self.server.fail(429, times=settings.BUILD_LINE_RETRIES, **full)
        pages = self.pages()
        with self.assertLogs("olssigo", "WARNING") as logs:
            self.assertEqual(self.build(pages).status, BuildStatus.PENDING)
        self.assertEqual(sum("the line is full" in line for line in logs.output), 1, "why it takes long, said once")
        waits = [c.args[0] for c in self.sleep.call_args_list]
        self.assertEqual(len(waits), settings.BUILD_LINE_RETRIES)
        self.assertGreaterEqual(min(waits), 30)
        self.server.fail(429, times=settings.BUILD_LINE_RETRIES + 1, **full)
        result = self.build(pages, "https://a.example/new")
        self.assertEqual((result.status, result.reason, result.credits), (BuildStatus.SKIPPED, BuildReason.BUSY, 0))

    def test_too_many_requests_while_waiting_for_a_place(self) -> None:
        """The two are counted apart: a page that waited long for a place is not given up at the first other 429."""
        door = "/v1/sdk/builds"
        self.server.fail(429, path=door, times=settings.RATE_LIMIT_RETRIES + 1, code="too_many_open_jobs",
                         headers={"Retry-After": "30"})
        self.server.fail(429, path=door, code="rate_limited", headers={"Retry-After": "5"})
        self.server.fail(429, path=door, code="too_many_open_jobs", headers={"Retry-After": "30"})
        self.assertEqual(self.build(self.pages()).status, BuildStatus.PENDING)

    def test_other_too_many_requests_as_before(self) -> None:
        self.server.fail(429, path="/v1/sdk/builds", times=settings.RATE_LIMIT_RETRIES + 1, code="rate_limited",
                         headers={"Retry-After": "5"})
        self.assertEqual(self.build(self.pages()).reason, BuildReason.SERVER)
        self.assertEqual(self.sleep.call_count, settings.RATE_LIMIT_RETRIES)

    def test_what_your_script_has_wrong_is_an_exception(self) -> None:
        pages = self.pages()
        with self.assertRaisesRegex(ValueError, "pages.capture_script"):
            pages.build(rebuild_capture(html_v1(), url=BOARD), url=BOARD)      # page.capture_script(), of a rebuild
        with self.assertRaises(ValueError):
            pages.build(None, url=BOARD)                                      # type: ignore[arg-type]
        for wrong in ("<html></html>", "[]", "null", "{}"):
            with self.assertRaisesRegex(ValueError, "pages.capture_script"):
                pages.build(wrong, url=BOARD)
        with self.assertRaises(TypeError):
            pages.build(["nodes"], url=BOARD)                                 # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            pages.build(captured(), url=None)                                 # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            pages.build(captured(), url=BOARD, force="yes")                   # type: ignore[arg-type]
        self.server.put(URL, body=map_v1())
        (page_id,) = [ln["page_id"] for ln in self.server.pages.values()]
        some = Olssigo(KEY, base_url=self.server.url).pages([page_id])
        with self.assertRaisesRegex(ValueError, "group"):
            some.build(captured(), url=BOARD)
        with self.assertRaisesRegex(ValueError, "group"):
            some.build_status([BOARD])
        with self.assertRaises(TypeError):
            pages.build_status(BOARD)                                         # type: ignore[arg-type]
        self.assertEqual(self.server.build_bodies, [])
        self.server.groups = self.server.groups[:1]                           # deleted since it was loaded
        for call in (lambda: self.build(pages), lambda: pages.build_status([BOARD]), lambda: pages.missing([BOARD])):
            with self.assertRaisesRegex(ValueError, "grp_city"):
                call()
        self.server.key = "olg_other"
        for call in (lambda: self.build(pages), lambda: pages.build_status([BOARD]), lambda: pages.missing([BOARD])):
            with self.assertRaises(olssigo.errors.KeyRejected):
                call()

    def test_run_again_while_it_is_made_and_after(self) -> None:
        """The same script again: it opens and sends nothing — also for an address that gives a new token each time it
        is opened (its page is the address you gave)."""
        told = []
        for run in range(3):
            pages = self.pages(cache=MemoryCache())
            for url in pages.missing([BOARD]):
                self.build(pages, url, captured(f"{url}&token=17353{run}"))
            told.append(self.told(pages))
            self.assertEqual(len(self.server.build_bodies), 1)
            if run == 1:
                self.server.make_builds()
        self.assertEqual(told, [[(BOARD, "pending", None)], [(BOARD, "pending", None)], [(BOARD, "created", 10)]])
        self.assertEqual([p.url for p in pages], [BOARD])
        self.assertEqual(pages[0].read(html_v1(), url=BOARD).verdict, Verdict.OK)


class WhatBecameOfThem(WithServer):

    def test_each_status(self) -> None:
        for made, status, credits in ((map_v1(), "created", 10), (None, "nothing_found", 2), ("failed", "failed", 0),
                                      ("queued", "pending", None)):
            with self.subTest(status):
                self.server.build_maker = lambda body, made=made: made
                url, pages = f"https://a.example/{status}", self.pages()
                self.build(pages, url)
                self.server.make_builds()
                (told,) = pages.build_status([url])
                self.assertEqual(told, olssigo.BuildResult(BuildStatus(status), url=url, credits=credits))

    def test_in_your_order_once_and_only_what_was_sent(self) -> None:
        pages = self.pages()
        for url in (BOARD, "https://a.example/2", "https://a.example/3"):
            self.build(pages, url)
        asked = ["https://a.example/3#frag", "", "https://a.example/never", "not an address", "https://a.example/3",
                 "https://board.example/bbs/list.php?menu=3&code=notice"]
        self.assertEqual(self.told(pages, *asked), [(asked[0], "pending", None), (asked[-1], "pending", None)])
        self.server.builds.clear()                                    # a day later
        self.assertEqual(self.told(pages, *asked), [])

    def test_a_created_one_is_asked_for_at_once(self) -> None:
        pages = self.pages()
        self.build(pages)
        self.server.clear()
        self.assertEqual(self.told(pages), [(BOARD, "pending", None)])
        self.assertEqual((len(pages.refresh()), self.server.syncs()), (0, 0))
        self.server.make_builds()
        self.assertEqual((self.told(pages), len(pages)), ([(BOARD, "created", 10)], 0))
        self.assertEqual([p.url for p in pages.refresh()], [BOARD], "within the sync interval")
        self.assertEqual((self.told(pages), self.server.syncs()), ([(BOARD, "created", 10)], 1))
        pages.refresh()
        self.assertEqual(self.server.syncs(), 1, "the next one waits as before")

    def test_a_map_deleted_since(self) -> None:
        """What was sent stays told (its credits were spent); the address is one to make a map for again."""
        pages = self.pages()
        self.build(pages)
        self.server.make_builds()
        self.server.delete(next(iter(self.server.pages)))
        self.assertEqual((self.told(pages), pages.missing([BOARD])), ([(BOARD, "created", 10)], [BOARD]))
        self.assertEqual(self.build(pages).status, BuildStatus.PENDING)
        self.assertEqual(self.told(pages), [(BOARD, "pending", None)])

    def test_the_switch_does_not_hide_them(self) -> None:
        pages = self.pages()
        self.build(pages)
        self.server.rescans_on = False
        self.assertEqual((self.told(pages), pages.missing([BOARD])), ([(BOARD, "pending", None)], []))

    def test_no_answer_does_not_stop_your_script(self) -> None:
        pages = self.pages()
        self.build(pages)
        self.server.fail(503, times=9)
        with self.assertLogs("olssigo", "WARNING") as logs:
            self.assertEqual(self.told(pages), [])
        (line,) = [r.getMessage() for r in logs.records]
        self.assertTrue(line.startswith("what was sent within a day is not known: "), line)


class WhatIsSent(WithServer):

    def test_the_body(self) -> None:
        shot = captured(BOARD + "&token=1")
        self.pages().build(shot, url=BOARD)
        (body,) = self.server.build_bodies
        self.assertEqual(set(body), {"url", "group", "force", "nodes", "hidden_nodes", "viewport", "scroll",
                                     "material"})
        self.assertEqual((body["url"], body["group"], body["force"]), (BOARD, "grp_city", False))
        self.assertEqual(set(body["material"]), {"raw", "rel_next", "grown", "rendered_elements", "page", "made"})
        self.assertEqual(body["material"]["made"], {"collected_at": "2026-12-28T00:00:00.000Z", "settled": True,
                                                    "truncated": False, "node_count": len(shot["nodes"])})
        self.assertEqual(body["material"]["page"]["fetch"]["final_url"], BOARD + "&token=1")
        said_in = json.dumps(body, ensure_ascii=False)
        for secret in SECRETS + ("<html", "<li"):
            self.assertNotIn(secret, said_in)

    def test_the_text_the_script_returns(self) -> None:
        """The script gives text; read already or not, the same is sent."""
        shot, pages = captured(), self.pages()
        pages.build(json.dumps(shot), url=BOARD)
        pages.build(shot, url="https://a.example/other", force=True)          # another page: nothing sent
        self.server.builds.clear()
        pages.build(shot, url=BOARD)
        self.assertEqual(len(self.server.build_bodies), 2)
        self.assertEqual(*self.server.build_bodies)

    def test_the_address_as_a_browser_reads_it(self) -> None:
        opened = "https://city.example/%EA%B3%B5%EC%A7%80?q=%EA%B0%80"
        given = " https://me:pw@city.example/\uacf5\uc9c0?q=\uac00#top"
        result = self.pages().build(captured(opened), url=given)
        self.assertEqual((result.status, result.url), (BuildStatus.PENDING, given))
        self.assertEqual(self.server.build_bodies[0]["url"], opened)

    def test_not_measured_is_not_sent(self) -> None:
        shot = captured()
        del shot["grown"]
        self.pages().build(shot, url=BOARD)
        self.assertNotIn("grown", self.server.build_bodies[0]["material"])

    def test_robots_and_bot_protection_do_not_stop_it(self) -> None:
        shot = captured(robots={"status": 200, "text": "User-agent: *\nDisallow: /"},
                        scripts=["https://board.example/akam/13/x"])
        self.assertEqual(self.pages().build(shot, url=BOARD).status, BuildStatus.PENDING)
        page = self.server.build_bodies[0]["material"]["page"]
        self.assertEqual(page["permission"]["robots"]["state"], "disallowed")
        self.assertEqual(page["network"]["antibot"], {"detected": True, "vendors": ["akamai"]})


class TheBuiltMap(WithServer):

    def test_bot_protection_seen_at_the_build_is_not_news(self) -> None:
        """A map built from a page with a bot-protection script: when its list goes, the page is `stale` and rebuilt."""
        script = '<script src="https://board.example/akam/13/x"></script></body>'

        def make(body: Dict[str, Any]) -> Dict[str, Any]:
            made = map_v1()
            made["page"]["network"] = body["material"]["page"]["network"]
            return made
        self.server.build_maker = make
        self.server.rescan_builder = lambda body, current: map_v2()
        pages = self.pages(rules=Rules(rebuild=RebuildRules()))
        self.build(pages, shot=captured(html=html_v1().replace("</body>", script),
                                        scripts=["https://board.example/akam/13/x"]))
        self.server.make_builds()
        pages.build_status([BOARD])
        (page,) = pages.refresh()
        changed = html_v2().replace("</body>", script)
        reading = page.read(changed, url=BOARD, rendered=True)
        self.assertEqual((reading.verdict, reading.should_rebuild), (Verdict.STALE, True))
        reading.rebuild(rebuild_capture(changed, url=BOARD))
        self.assertEqual(len(self.server.rescan_bodies), 1)


class TheLog(WithServer):

    def results(self) -> List[olssigo.BuildResult]:
        """One of every status and every reason."""
        out, pages = [], self.pages(cache=MemoryCache())
        for made in (map_v1(), None):
            self.server.build_maker = lambda body, made=made: made
            url = f"https://a.example/{len(out)}"
            out.append(self.build(pages, url))
            self.server.make_builds()
            out.append(self.build(pages, url))
        new = "https://b.example/list"
        many, blank = captured(new), captured(new)
        many["truncated"] = True
        blank["nodes"] = []
        self.server.put(BOARD, body=map_v1(), group="grp_city")
        pages.missing([BOARD])
        out += [self.build(pages), pages.build(captured(new, status=403), url=new),
                pages.build(captured("https://b.example/login"), url=new), pages.build(blank, url=new),
                pages.build(many, url=new)]
        for status, code in ((422, "validation_failed"), (402, None), (403, "rescans_off"), (503, None), (426, None),
                             (503, "queue_full")):
            self.server.fail(status, path="/v1/sdk/builds", code=code)
            out.append(self.build(pages, new))
        return out

    def test_the_log_says_what_the_result_says(self) -> None:
        with self.assertLogs("olssigo", "WARNING") as logs:
            results = self.results()
        self.assertEqual({r.status for r in results}, set(BuildStatus) - {BuildStatus.FAILED},
                         "sent again, a failed one is made again: build_status() alone tells it")
        self.assertEqual({r.reason for r in results} - {None}, set(BuildReason))
        lines = [r.getMessage() for r in logs.records if r.getMessage().startswith("build ")]
        self.assertEqual(lines, [f"build {r.url}: {said(r.to_dict())}" for r in results],
                         "written from the result alone, for each")
        for result in results:
            (event,) = result.events
            self.assertEqual((event.kind, event.data), (EventKind.BUILD, result.to_dict()))
            self.assertEqual(event.reasons, (said(json.loads(result.to_json())),))

    def test_the_lines(self) -> None:
        base = {"reason": None, "url": BOARD, "final_url": "https://a.example/login", "http_status": 404, "title": "T",
                "code": None}
        for given, line in (
                ({"status": "pending", "credits": None},
                 'pending ("T") — taken, being made. pages.build_status() tells how far, a later load brings it in'),
                ({"status": "created", "credits": 0}, 'created earlier, 0 credits ("T")'),
                ({"status": "nothing_found", "credits": 0},
                 'nothing_found earlier, 0 credits ("T") — sent again within a day, it gives this answer'),
                ({"status": "failed", "credits": 0}, 'failed earlier, 0 credits ("T")'),
                ({"status": "skipped", "credits": 0, "reason": "other_page"},
                 "skipped (other_page), 0 credits — opened https://a.example/login"),
                ({"status": "skipped", "credits": 0, "reason": "status"},
                 "skipped (status), 0 credits — the page answered 404"),
                ({"status": "skipped", "credits": None, "reason": "server"},
                 "skipped (server), credits unknown — the server did not answer, it may have taken the page"),
                ({"status": "skipped", "credits": 0, "reason": "busy"},
                 "skipped (busy), 0 credits — no place came free in your account's line, a later run sends it")):
            with self.subTest(line):
                self.assertEqual(said({**base, **given}), line)

    def test_a_password_in_the_address_is_not_logged(self) -> None:
        with self.assertLogs("olssigo", "WARNING") as logs:
            result = self.build(self.pages(), "https://me:secret@a.example/list?at=x@y", captured("https://a.example/list?at=x@y"))
        self.assertEqual(result.url, "https://me:secret@a.example/list?at=x@y", "the result is yours as you gave it")
        self.assertTrue(logs.records[0].getMessage().startswith("build https://a.example/list?at=x@y: pending"))
        self.assertNotIn("secret", "".join(logs.output))

    def test_a_deleted_map_then_made_again(self) -> None:
        self.server.put(BOARD, body=map_v1(), group="grp_city", alias="Notices")
        pages = self.pages()
        self.server.delete(BOARD.split("://")[1])
        later(self, past())
        self.assertEqual(pages.refresh().missing([BOARD]), [BOARD])
        self.assertEqual([(e.kind, e.alias) for e in pages.events], [("page_removed", "Notices")])
        self.assertEqual(self.build(pages).status, BuildStatus.PENDING)


class TheScript(WithServer):

    def options(self, script: str) -> Dict[str, Any]:
        head = script.index("const __o = ") + len("const __o = ")
        return json.JSONDecoder().raw_decode(script[head:])[0]

    def test_a_rebuild_does_none_of_it(self) -> None:
        self.server.put(URL, body=map_v1(), group="grp_city")
        pages = self.pages()
        rebuild, build = self.options(pages[0].capture_script()), self.options(pages.capture_script())
        self.assertNotIn("page", rebuild)
        self.assertEqual({k: v for k, v in build.items() if k != "page"}, rebuild, "the same collecting")
        self.assertIn("x-robots-tag", build["page"]["headers"])
        self.assertEqual(self.server.seen(), [], "no request")

    def test_it_needs_no_page(self) -> None:
        self.assertEqual(self.options(self.pages().capture_script())["max_nodes"], settings.CAPTURE_NODE_LIMIT)


class LaterRuns(WithServer):

    def test_it_comes_with_the_next_load(self) -> None:
        pages = self.pages()
        self.build(pages)
        self.server.make_builds()
        later(self, past())
        self.assertEqual([p.url for p in pages.refresh()], [BOARD])


if __name__ == "__main__":
    unittest.main()
