"""`check_robots(url)`: a site's robots.txt against one address — before your code opens the page. Never an exception
for a site that does not answer, one request a site a day, and never the API key."""

from __future__ import annotations

import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Tuple
from unittest import mock

import olssigo
from olssigo import RobotsState, check_robots, robots, settings
from fake_server import KEY, FakeServer


class Site:
    """A site with a robots.txt: `answers` path → (status, headers, body)."""

    def __init__(self, case: unittest.TestCase, body: str = "", status: int = 200) -> None:
        site = self
        self.answers: Dict[str, Tuple[int, Dict[str, str], bytes]] = {"/robots.txt": (status, {}, body.encode("utf-8"))}
        self.seen: List[Tuple[str, Dict[str, str]]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                site.seen.append((self.path, dict(self.headers.items())))
                code, headers, raw = site.answers.get(self.path, (404, {}, b""))
                self.send_response(code)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except OSError:                        # the reader stopped at its limit
                    pass

            def log_message(self, *args: Any) -> None:
                pass
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        case.addCleanup(self.stop)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class CheckRobots(unittest.TestCase):

    def setUp(self) -> None:
        robots._SITES.clear()

    def test_what_it_says(self) -> None:
        site = Site(self, "User-agent: *\nDisallow: /board/\nCrawl-delay: 2\n")
        closed = check_robots(site.url + "/board/list?x=1")
        self.assertEqual((closed.state, closed.rule, closed.crawl_delay),
                         (RobotsState.DISALLOWED, "Disallow: /board/", 2))
        opened = check_robots(site.url + "/news")
        self.assertEqual((opened.state, opened.rule), (RobotsState.ALLOWED, None))

    def test_one_request_a_site_a_day(self) -> None:
        site = Site(self, "User-agent: *\nDisallow: /a")
        for path in ("/a", "/b", "/c?x=1"):
            check_robots(site.url + path)
        self.assertEqual([path for path, _ in site.seen], ["/robots.txt"])
        import time
        with mock.patch.object(robots, "time", return_value=time.time() + settings.ROBOTS_KEEP_SECONDS + 1):
            check_robots(site.url + "/a")
        self.assertEqual(len(site.seen), 2, "a day later it is asked again")

    def test_together_one_request(self) -> None:
        site = Site(self, "User-agent: *\nDisallow: /a")
        threads = [threading.Thread(target=check_robots, args=(site.url + "/a",)) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(site.seen), 1)

    def test_unknown_is_no_exception_and_is_not_kept(self) -> None:
        site = Site(self, status=503)
        for status in (503, 429, 500):
            site.answers["/robots.txt"] = (status, {}, b"User-agent: *\nDisallow: /")
            self.assertEqual(check_robots(site.url + "/a").state, RobotsState.UNKNOWN, status)
        site.answers["/robots.txt"] = (404, {}, b"")
        self.assertEqual(check_robots(site.url + "/a").state, RobotsState.ALLOWED, "asked again; no robots.txt")
        self.assertEqual(len(site.seen), 4)
        site.stop()
        robots._SITES.clear()
        for url in (site.url + "/a", "https://nothing.invalid/x", "not an address", "ftp://a.example/x", ""):
            with self.subTest(url):
                self.assertEqual(check_robots(url).state, RobotsState.UNKNOWN)

    def test_redirects_up_to_five(self) -> None:
        site = Site(self)
        rules = (200, {}, b"User-agent: *\nDisallow: /")
        for hops, want in ((5, RobotsState.DISALLOWED), (6, RobotsState.UNKNOWN)):
            with self.subTest(hops):
                robots._SITES.clear()
                names = ["/robots.txt"] + [f"/{hops}/{i}" for i in range(hops)]
                for here, there in zip(names, names[1:], strict=False):
                    site.answers[here] = (302, {"Location": there}, b"")
                site.answers[names[-1]] = rules
                self.assertEqual(check_robots(site.url + "/a").state, want)

    def test_a_redirect_only_to_the_web(self) -> None:
        site = Site(self)
        site.answers["/robots.txt"] = (302, {"Location": "ftp://127.0.0.1/robots.txt"}, b"")
        self.assertEqual(check_robots(site.url + "/a").state, RobotsState.UNKNOWN)

    def test_the_first_500_kib(self) -> None:
        head = "User-agent: *\nDisallow: /a\n"
        site = Site(self, head + "#" * (settings.ROBOTS_MAX_BYTES - len(head) - 1) + "\nDisallow: /b\n")
        self.assertEqual(check_robots(site.url + "/a").state, RobotsState.DISALLOWED)
        self.assertEqual(check_robots(site.url + "/b").state, RobotsState.ALLOWED)

    def test_no_key_and_the_sdks_name(self) -> None:
        server = FakeServer().start()
        self.addCleanup(server.stop)
        olssigo.Olssigo(KEY, base_url=server.url).group("default")
        site = Site(self)
        check_robots(site.url + "/a")
        ((_, headers),) = site.seen
        self.assertEqual(headers["User-Agent"], f"olssigo-sdk/{olssigo.__version__}")
        self.assertNotIn("Authorization", headers)
        self.assertNotIn(KEY, repr(headers))
        self.assertEqual([n for n in headers if n.lower().startswith("x-")], [])


if __name__ == "__main__":
    unittest.main()
