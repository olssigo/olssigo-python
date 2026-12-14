"""The inner reader hands every event to the function it is given, or else to the `olssigo` logger;
`Event.to_dict()` is JSON."""

from __future__ import annotations

import json
import unittest

import olssigo
from olssigo.reader import read
from olssigo.events import Event
from world import URL, html_error, html_v1, html_v2, map_v1


class K05OneFunction(unittest.TestCase):

    def test_K05_the_function_gets_read_events(self) -> None:
        got: list = []
        read(html_v1(rows=1), map_v1(), "https://board.example/other", on_event=got.append)
        self.assertIn("other_page", [e.kind for e in got])
        self.assertTrue(all(isinstance(e, Event) for e in got))

    def test_K05_a_verdict_is_no_event(self) -> None:
        got: list = []
        res = read(html_v2(), map_v1(), URL, on_event=got.append)
        self.assertEqual((res.page.verdict, [e.kind for e in got]), ("stale", []), "the verdict says it")
        read(html_error(404), map_v1(), URL, status=404, on_event=got.append)
        self.assertEqual(got, [])

    def test_K05_without_a_function_the_logger_gets_one_line(self) -> None:
        with self.assertLogs("olssigo", level="INFO") as logs:
            read(html_v1(), map_v1(), "https://elsewhere.example/x")
        self.assertEqual(len(logs.output), 1)
        self.assertIn("other_page", logs.output[0])

    def test_K05_the_old_name_is_gone(self) -> None:
        with self.assertRaises(TypeError):
            read(html_v1(), map_v1(), URL, on_warning=print)             # the old name has no alias
        self.assertFalse(hasattr(olssigo, "Warning"))
        self.assertIs(olssigo.Event, Event)


class K06ToDict(unittest.TestCase):

    def test_K06_to_dict_is_json(self) -> None:
        got: list = []
        read(html_v2(), map_v1(), URL, on_event=got.append)
        for e in got:
            d = e.to_dict()
            text = json.dumps(d)
            self.assertEqual(json.loads(text), d)
            self.assertEqual(set(d), {"kind", "page_id", "alias", "map_id", "unit", "reasons", "data"})
            self.assertIsInstance(d["reasons"], list)

    def test_K06_data_rides_along(self) -> None:
        e = Event("rebuild_submitted", "map_1", data={"ticket": {"id": "rsc_1"}})
        self.assertEqual(e.to_dict()["data"], {"ticket": {"id": "rsc_1"}})
        self.assertEqual(e.to_dict()["reasons"], [])
        self.assertIsNone(e.to_dict()["unit"])


if __name__ == "__main__":
    unittest.main()
