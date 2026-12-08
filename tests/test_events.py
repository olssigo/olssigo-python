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

    def test_K05_verdict_events_come_with_check_false_too(self) -> None:
        got: list = []
        read(html_v2(), map_v1(), URL, check=False, on_event=got.append)
        stale = [e for e in got if e.kind == "stale"]
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0].map_id, map_v1()["meta"]["id"])
        self.assertEqual(stale[0].unit, "job_7f3a.list_0")
        self.assertIn("no records matched", stale[0].reasons)
        self.assertFalse(hasattr(stale[0], "result"), "the event rides on the result — it does not carry it")

    def test_K05_without_a_function_the_logger_gets_one_line(self) -> None:
        with self.assertLogs("olssigo", level="INFO") as logs:
            read(html_error(404), map_v1(), URL, status=404, check=False)
        self.assertTrue(any("gone" in line for line in logs.output))

    def test_K05_the_old_name_is_gone(self) -> None:
        with self.assertRaises(TypeError):
            read(html_v1(), map_v1(), URL, on_warning=print)             # the old name has no alias
        self.assertFalse(hasattr(olssigo, "Warning"))
        self.assertIs(olssigo.Event, Event)


class K06ToDict(unittest.TestCase):

    def test_K06_to_dict_is_json(self) -> None:
        got: list = []
        read(html_v2(), map_v1(), URL, check=False, on_event=got.append)
        for e in got:
            d = e.to_dict()
            text = json.dumps(d)
            self.assertEqual(json.loads(text), d)
            self.assertEqual(set(d), {"kind", "page_id", "alias", "map_id", "unit", "reasons", "data"})
            self.assertIsInstance(d["reasons"], list)

    def test_K06_data_rides_along(self) -> None:
        e = Event("rescan_submitted", "map_1", data={"ticket": {"id": "rsc_1"}})
        self.assertEqual(e.to_dict()["data"], {"ticket": {"id": "rsc_1"}})
        self.assertEqual(e.to_dict()["reasons"], [])
        self.assertIsNone(e.to_dict()["unit"])


if __name__ == "__main__":
    unittest.main()
