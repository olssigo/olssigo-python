"""A rebuilt map is measured by the server from the material the SDK sends with the rebuild — the structure of the
page fetched without cookies, its status, the next-page links and the captured screen's element count; never the
HTML or its text. The SDK measures nothing:
the adopt carries only the candidate's hash, and the adopted map is the server's candidate as it is.
"""

from __future__ import annotations

import json
import unittest

from fake_server import FakeServer, KEY, no_sleep
from gathered import gathered
from olssigo import Olssigo
from world import URL, bare, captured, copy_of, html_v2, map_v1, map_v2

#: A structure as the capture script reads it — tags, classes, positions, no text.
SKELETON = [[0, "html", "", -1], [1, "body", "", 0], [2, "ul", "notice-list", 1], [3, "li", "item", 2]]


def raw(status=200, skeleton=SKELETON, oversize=False) -> dict:
    return {"status": status, "skeleton": skeleton, "oversize": oversize}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        no_sleep(self)
        self.events: list = []
        self.human = self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")
        self.candidate = copy_of(map_v2())               # measured on the server from the material
        self.server.rescan_builder = lambda body, current: self.candidate

    def kit(self, *, loaded: bool = True, **kw) -> Olssigo:
        kit = gathered(Olssigo(KEY, base_url=self.server.url, **kw), self.events)
        if loaded:
            kit.maps(group="default")
        return kit

    def kinds(self) -> list:
        return [e.kind for e in self.events]

    def stored(self, kit: Olssigo) -> dict:
        return kit._maps.locate(URL)[0].raw

    def submitted(self, capture: dict) -> dict:
        self.server.rescan_builder = None
        result = self.kit(auto_replace=True).rebuild(capture)
        self.assertEqual(result.status, "pending")
        self.server.finish_rescan(result.ticket["id"], self.candidate)
        return json.loads(json.dumps(result.ticket))

    def adopt_body(self) -> dict:
        bodies = self.server.adopt_payloads()
        self.assertTrue(bodies, "nothing was adopted")
        return bodies[-1] if isinstance(bodies[-1], dict) else {}


class K29TheMaterialLeaves(Case):

    def test_K29_the_rebuild_carries_the_material_not_the_page(self) -> None:
        marker = "secret-header-7f3a"
        page = html_v2(header=marker)
        self.kit(auto_replace=True).rebuild(captured(page, raw=raw(), rel_next=[3, 7]))
        body = self.server.rescan_bodies[-1]
        self.assertEqual(body["material"], {"raw": {"skeleton": SKELETON}, "rel_next": [3, 7],
                                            "rendered_elements": None, "page": {"fetch": {"status": 200}}})
        sent = json.dumps(body)
        self.assertNotIn(marker, sent, "page text left the SDK")
        self.assertNotIn("<", sent, "HTML left the SDK")
        self.assertNotIn("html", body)

    def test_K29_without_a_structure_the_material_goes_without_one(self) -> None:
        for given in (None, raw(status=None, skeleton=None), raw(skeleton=None, oversize=True)):
            with self.subTest(raw=given):
                self.kit(auto_replace=True).rebuild(captured(html_v2(), raw=given))
                material = self.server.rescan_bodies[-1]["material"]
                self.assertNotIn("raw", material)
                self.assertEqual(material["rel_next"], [])

    def test_K29_a_status_out_of_range_is_left_out(self) -> None:
        self.kit(auto_replace=True).rebuild(captured(html_v2(), raw=raw(status=0), rel_next=[-1, True, 2]))
        material = self.server.rescan_bodies[-1]["material"]
        self.assertNotIn("page", material)
        self.assertEqual(material["rel_next"], [2])

    def test_K29_the_material_carries_the_rendered_page_size(self) -> None:
        """The captured screen's element count goes as `rendered_elements` — the server writes it in the map, and the
        verdict uses it to tell whether a later page is the same page. Unknown, or a screen taken far down an infinite
        list (more than SCROLLED_FAR_SCREENS window heights), sends null."""
        from olssigo import settings
        height = 900
        far = height * settings.SCROLLED_FAR_SCREENS
        cases = [({"element_count": 3405}, 3405), ({"element_count": 0}, 0), ({}, None),
                 ({"element_count": 3405, "scroll": {"x": 0, "y": height}}, 3405),
                 ({"element_count": 3405, "scroll": {"x": 0, "y": far}}, 3405),
                 ({"element_count": 9000, "scroll": {"x": 0, "y": far + 1}}, None)]
        for bad in (-1, True, 1.5, "19"):
            cases.append(({"element_count": bad}, None))
        for given, want in cases:
            with self.subTest(given=given):
                # not adopted: the page stays broken for the next round (an adopted map would read it — `not_broken`)
                self.kit().rebuild(captured(html_v2(), raw=raw(), **given), force=True)
                self.assertEqual(self.server.rescan_bodies[-1]["material"]["rendered_elements"], want)

    def test_K29_the_page_size_stays_in_the_material(self) -> None:
        """The rebuild request outside the material is what it was: the count is neither a top-level field nor in the
        nodes."""
        self.kit(auto_replace=True).rebuild(captured(html_v2(), raw=raw(), element_count=3405))
        body = self.server.rescan_bodies[-1]
        self.assertEqual(set(body) - {"model"},
                         {"map_id", "url", "nodes", "hidden_nodes", "viewport", "scroll", "material", "units"})
        outside = json.dumps({k: v for k, v in body.items() if k != "material"})
        self.assertNotIn("rendered_elements", outside)
        self.assertNotIn("element_count", outside)

    def test_K29_the_adopt_carries_only_the_hash(self) -> None:
        kit = self.kit(auto_replace=True)
        self.assertEqual(kit.rebuild(captured(html_v2(), raw=raw())).status, "replaced")
        body = self.adopt_body()
        self.assertEqual(set(body), {"candidate_hash"})
        self.assertNotIn("measurements", body)

    def test_K29_the_adopted_map_is_the_servers_candidate(self) -> None:
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2(), raw=raw()))
        self.assertEqual((result.status, result.measured), ("replaced", map_v2()["meta"]["measured"]))
        adopted = self.stored(kit)
        self.assertEqual(adopted["meta"]["baseline"], self.candidate["meta"]["baseline"])
        self.assertEqual(adopted["page"]["units"], self.candidate["page"]["units"])
        self.assertEqual(adopted["meta"]["measured"], self.candidate["meta"]["measured"])

    def test_K29_a_candidate_the_server_did_not_measure_is_none(self) -> None:
        self.candidate = bare(map_v2())
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.measured), ("replaced", "none"))
        self.assertEqual(self.stored(kit)["meta"]["measured"], "none")


class K30NoCapturedPage(Case):

    def test_K30_the_captured_page_given_again_checks_it(self) -> None:
        capture = captured(html_v2(), raw=raw())
        ticket = self.submitted(capture)
        result = self.kit(auto_replace=True).rebuild_result(ticket, captured=capture)
        self.assertEqual(result.status, "replaced")
        self.assertTrue(result.checked, "the captured page is the screen to check on")
        self.assertEqual(set(self.adopt_body()), {"candidate_hash"})
        self.assertNotIn("rescan_unchecked", self.kinds())

    def test_K30_without_the_captured_page_it_stays_ready_unchecked(self) -> None:
        """Without the captured page nothing is checked: `ready` with `rescan_unchecked`; adopted by hand as it is."""
        ticket = self.submitted(captured(html_v2(), raw=raw()))
        second = self.kit(auto_replace=True)
        result = second.rebuild_result(ticket)
        self.assertEqual(result.status, "ready")
        self.assertFalse(result.checked)
        e = [x for x in self.events if x.kind == "rescan_unchecked"]
        self.assertTrue(e, self.kinds())
        self.assertEqual((e[-1].data["measured"], e[-1].data["checked"]),
                         (self.candidate["meta"]["measured"], False))
        self.assertEqual(self.server.adopt_payloads(), [], "unchecked candidates are not adopted by themselves")
        adopted = second.adopt(result)
        self.assertEqual(adopted.status, "replaced")
        self.assertEqual(set(self.adopt_body()), {"candidate_hash"})
        self.assertEqual(self.stored(second)["meta"]["measured"], self.candidate["meta"]["measured"])

    def test_K30_the_rendered_html_alone_checks_it(self) -> None:
        ticket = self.submitted(captured(html_v2()))
        result = self.kit(auto_replace=True).rebuild_result(ticket, captured=html_v2())
        self.assertEqual(result.status, "replaced")
        self.assertTrue(result.checked)
        self.assertNotIn("rescan_unchecked", self.kinds())


if __name__ == "__main__":
    unittest.main()
