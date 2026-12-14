"""Pages have keys and addresses are a field: `pages.find(address)` gives the pages it is (none, one, several);
a page reads any address.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from typing import Any, List

from fake_server import FakeServer, KEY, no_sleep
from gathered import gathered
from olssigo import DiskCache
from legacy import Kit as Olssigo
from world import captured, html_v1, html_v2, map_v1, map_v2
from support import texts

BOARD = "https://board.example/bbs/board.php"
NOTICE = BOARD + "?code=notice"
FREE = BOARD + "?code=free"
N_KEY = "board.example/bbs/board.php#notice2x4m7q"
F_KEY = "board.example/bbs/board.php#freebrd5k3qz"


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        no_sleep(self)
        self.events: List[Any] = []

    def kit(self, **kw: Any) -> Olssigo:
        """One Olssigo with the maps loaded (`maps()` — what a script does first)."""
        kit = gathered(Olssigo(kw.pop("api_key", KEY), base_url=self.server.url, **kw), self.events)
        kit.maps(group="default")
        return kit

    def two_boards(self):
        notice = self.server.put(NOTICE, page_key=N_KEY, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        free = self.server.put(FREE, page_key=F_KEY, body=map_v1(), extracted_at="2026-11-20T00:00:00Z")
        return notice, free

    def page_id(self, key: str) -> str:
        return self.server.pages[key]["page_id"]


class PK10FindByAddress(Case):

    def test_the_board_that_fits(self) -> None:
        notice, free = self.two_boards()
        kit = self.kit()
        self.assertEqual(kit.read(html_v1(), NOTICE).map_id, notice["meta"]["id"])
        self.assertEqual(kit.read(html_v1(), FREE + "&page=2").map_id, free["meta"]["id"])

    def test_find_gives_every_page_that_fits(self) -> None:
        """Which page an address is, when two maps share its path, is the script's call — `find` names them all."""
        self.two_boards()
        pages = self.kit().olssigo.group("default")
        self.assertEqual(sorted(p.id for p in pages.find(BOARD + "?code=qna")),
                         sorted([self.page_id(N_KEY), self.page_id(F_KEY)]))
        self.assertEqual([p.page_key for p in pages.find(NOTICE)], [N_KEY])
        self.assertEqual(pages.find("https://nowhere.example/"), ())

    def test_map_line_reads_any_address(self) -> None:
        self.two_boards()
        kit = self.kit()
        (notice,) = [m for m in kit.maps(group="default") if m.page_key == N_KEY]
        for url in ("https://board.example/bbs/view.php?id=7", "https://board.example/search?q=phone",
                    BOARD + "?sid=8f2a", BOARD + "?code=qna"):
            with self.subTest(url):
                page = kit.read(html_v1(), url, map=notice)
                self.assertEqual((page.verdict, page.map_id, page.page_key), ("ok", notice.map_id, N_KEY))

    def test_maps_lines_carry_the_page_id(self) -> None:
        self.two_boards()
        lines = {m.page_key: m for m in self.kit().maps(group="default")}
        self.assertEqual(lines[N_KEY].page_id, self.page_id(N_KEY))
        self.assertEqual(lines[N_KEY].url, NOTICE)

    def test_a_cache_with_old_keys_is_read_again(self) -> None:
        """A cache with page keys made from addresses is dropped and the list read from the server again."""
        made = self.server.put(NOTICE, page_key=N_KEY, body=map_v1())
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, True)
        cache = DiskCache(root)
        self.kit(cache=cache).maps(group="default")
        names = [os.path.relpath(os.path.join(d, f), root)[:-5] for d, _, files in os.walk(root) for f in files
                 if f == "sync.json"]
        self.assertTrue(names)
        for name in names:
            state = cache.get(name)
            line = next(iter(state["pages"].values()))
            state["pages"] = {"board.example/bbs/board.php?code=notice":
                              dict(line, page_key="board.example/bbs/board.php?code=notice")}
            cache.put(name, state)
        self.server.clear()
        page = self.kit(cache=cache).read(html_v1(), NOTICE)                 # maps() within the interval
        self.assertEqual((page.verdict, page.map_id, page.page_key), ("ok", made["meta"]["id"], N_KEY))
        self.assertTrue([r for r in self.server.seen() if r.path == "/v1/sdk/sync"], "read again from the server")


class PK11Moved(Case):

    def test_redirected_to_the_other_board(self) -> None:
        self.server.put(NOTICE, page_key=N_KEY, body=map_v1())
        page = self.kit().read(html_v1(), NOTICE, final_url=FREE, map=None)
        self.assertEqual(page.verdict, "moved")
        self.assertEqual(texts(page.problems)[0], "moved to board.example/bbs/board.php", "no query in the reason")

    def test_redirected_within_the_path_of_a_map_saved_without_query(self) -> None:
        self.server.put(BOARD, page_key=N_KEY, body=map_v1())
        page = self.kit().read(html_v1(), NOTICE, final_url=FREE)
        self.assertEqual(page.verdict, "ok")

    def test_read_on_another_board_on_purpose(self) -> None:
        notice, _ = self.two_boards()
        kit = self.kit()
        (line,) = [m for m in kit.maps(group="default") if m.page_key == N_KEY]
        page = kit.read(html_v1(), FREE, final_url=FREE, map=line)
        self.assertEqual(page.verdict, "ok")


class PK12Rebuild(Case):

    def setUp(self) -> None:
        super().setUp()
        self.server.put(NOTICE, page_key=N_KEY, body=map_v1())
        self.server.rescan_builder = lambda body, current: map_v2()

    def test_another_query_on_the_path_is_taken(self) -> None:
        kit = self.kit()
        (line,) = kit.maps(group="default")
        result = kit.rebuild(captured(html_v2(), url=NOTICE + "&searchCnd=all&token=abc#top"), map=line)
        self.assertNotEqual(result.reason, "other_page")
        (sent,) = [r.payload for r in self.server.seen() if r.method == "POST" and r.path == "/v1/sdk/rescans"]
        self.assertEqual(sent["url"], BOARD, "the server gets the address without its query")

    def test_another_path_is_other_page(self) -> None:
        kit = self.kit()
        (line,) = kit.maps(group="default")
        result = kit.rebuild(captured(html_v2(), url="https://board.example/bbs/view.php?code=notice"), map=line)
        self.assertEqual((result.status, result.reason), ("skipped", "other_page"))


if __name__ == "__main__":
    unittest.main()
