"""Rebuilding a map with `Olssigo.rebuild`: capture, the check on the same screen, replace, tickets across
processes, revert and the account's switch; a rebuild that is not submitted is a `skipped` result, not an exception."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from fake_server import FakeServer, KEY, no_sleep
from gathered import gathered
from olssigo import AutoReplace, Olssigo, RebuildReason, errors, settings
from olssigo.rescan import rescan_spec
from world import URL, captured, html_v1, html_v2, map_v1, map_v2, map_v3


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        self.sleep = no_sleep(self)
        self.events: list = []
        self.human = self.server.put(URL, body=map_v1(), extracted_at="2026-11-01T00:00:00Z")   # made in the extension

    def kit(self, *, loaded: bool = True, **kw) -> Olssigo:
        """One Olssigo with the maps loaded (`maps()` — what a script does first); `loaded=False` leaves it empty."""
        kit = gathered(Olssigo(KEY, base_url=self.server.url, **kw), self.events)
        if loaded:
            kit.maps()
        return kit

    def kinds(self) -> list:
        return [e.kind for e in self.events]

    def event(self, kind: str):
        found = [e for e in self.events if e.kind == kind]
        self.assertTrue(found, f"no {kind} event in {self.kinds()}")
        return found[-1]

    def current(self, kit: Olssigo) -> str:
        """The page's current map id, as the server says now."""
        (line,) = kit.maps()
        return line.map_id

    def builds(self, candidate) -> None:
        self.server.rescan_builder = lambda body, current: candidate


class K11Script(Case):

    def test_K11_the_script_from_the_server(self) -> None:
        """`capture_script` asks the server nothing: the SDK's own node limit, or the model's once a rebuild in this
        process has asked the server."""
        self.server.models = [dict(self.server.models[0], node_limit=4321)]
        kit = self.kit()
        self.server.clear()
        script = kit.capture_script(URL)
        self.assertEqual(self.server.seen(""), [], "capture_script asked the server")
        self.assertIn("__OLSSIGO_MAX_NODES__", script, "the script sets the node limit before collecting")
        self.assertTrue(f'"max_nodes": {settings.CAPTURE_NODE_LIMIT}' in script, "no model list yet — the SDK's own")
        kit._rebuilds.rescan_spec(kit._maps.locate(URL)[0])        # what rebuild() on a live page asks first
        self.assertTrue('"max_nodes": 4321' in kit.capture_script(URL), "the model's node limit, from the server")
        plan = kit.fetch_plan(URL)
        self.assertEqual(plan.viewport, {"width": 1440, "height": 900})
        self.assertEqual(plan.locale, ["ko-KR", "ko", "en-US"])
        self.assertEqual([(r["unit"], r["selector"], r["expected_records"]) for r in plan.evidence["ready"]],
                         [("job_7f3a.list_0", "section li", 3)])

    def test_K11_an_older_server_without_models_falls_back(self) -> None:
        self.server.fail(404, path="/v1/sdk/models", exact=True)      # a server without the write routes
        kit = self.kit()
        kit._rebuilds.rescan_spec(kit._maps.locate(URL)[0])
        self.assertTrue(f'"max_nodes": {settings.CAPTURE_NODE_LIMIT}' in kit.capture_script(URL))

    def test_K11_the_spec_needs_no_server(self) -> None:
        spec = rescan_spec(map_v1())
        self.assertEqual(spec.node_limit, settings.CAPTURE_NODE_LIMIT)
        self.assertEqual(spec.viewport, {"width": 1440, "height": 900})
        self.assertIn(str(settings.CAPTURE_NODE_LIMIT), spec.script)


class MF04TooManyNodes(Case):
    """MF-04 — a capture over the model's node limit is `skipped` · `too_many_nodes`, never an exception."""

    def test_MF04_known_limit_nothing_sent(self) -> None:
        self.server.models = [dict(self.server.models[0], node_limit=1)]
        kit = self.kit()
        kit._rebuilds.rescan_spec(kit._maps.locate(URL)[0])        # the model list, as rebuild() on a live page asks
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", RebuildReason.TOO_MANY_NODES))
        self.assertEqual(self.server.rescan_bodies, [], "nothing was sent")
        self.assertEqual(self.event("rescan_skipped").data["reason"], "too_many_nodes")

    def test_MF04_a_capture_cut_at_the_limit_is_not_sent(self) -> None:
        """The capture script stops at the limit and says `truncated` — a cut page is never sent."""
        page = dict(captured(html_v2()), truncated=True)
        result = self.kit().rebuild(page)
        self.assertEqual((result.status, result.reason), ("skipped", RebuildReason.TOO_MANY_NODES))
        self.assertEqual(self.server.rescan_bodies, [], "nothing was sent")

    def test_MF04_the_server_says_so(self) -> None:
        self.server.models = [dict(self.server.models[0], node_limit=1)]
        kit = self.kit()                                          # no model list here — the server refuses
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", RebuildReason.TOO_MANY_NODES))
        self.assertEqual(len(self.server.rescan_bodies), 1)
        self.assertEqual(self.event("rescan_skipped").data["reason"], "too_many_nodes")
        self.server.models = [dict(self.server.models[0], node_limit=5000)]
        self.assertEqual(kit.rebuild(captured(html_v2())).status, "pending", "sent — not held back by the interval")


class K12Conditions(Case):

    def test_K12_not_200_is_refused(self) -> None:
        result = self.kit().rebuild(captured(html_v2(), status=404))
        self.assertEqual((result.status, result.reason), ("skipped", "status"))
        self.assertEqual(self.event("rescan_skipped").data["reason"], "status")
        self.assertEqual(self.server.rescan_bodies, [])

    def test_K12_unknown_status_passes(self) -> None:
        result = self.kit().rebuild(captured(html_v2(), status=None))
        self.assertEqual(result.status, "pending")
        self.assertTrue(result.ticket["id"])

    def test_K12_another_page_is_refused(self) -> None:
        result = self.kit().rebuild(captured(html_v2(), url="https://board.example/"), map=self.human["meta"]["id"])
        self.assertEqual((result.status, result.reason), ("skipped", "other_page"))
        self.assertEqual(self.event("rescan_skipped").data["reason"], "other_page")

    def test_K12_page_two_of_the_same_page_passes(self) -> None:
        self.kit().rebuild(captured(html_v2(), url=URL + "?p=1"))
        self.assertEqual(len(self.server.rescan_bodies), 1)

    def test_K12_again_within_the_interval_is_refused(self) -> None:
        kit = self.kit()
        kit.rebuild(captured(html_v2()))
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", "interval"))
        self.assertEqual(self.event("rescan_skipped").data["reason"], "interval")
        self.assertEqual(len(self.server.rescan_bodies), 1)

    def test_K12_the_interval_is_a_setting(self) -> None:
        kit = self.kit()
        with mock.patch.object(settings, "RESCAN_MIN_SECONDS", 0.0):
            kit.rebuild(captured(html_v2()))
            self.server.rescan_dedupe = False
            kit.rebuild(captured(html_v2()))
        self.assertEqual(len(self.server.rescan_bodies), 2)

    def test_K12_another_viewport_is_sent_with_an_event(self) -> None:
        result = self.kit().rebuild(captured(html_v2(), viewport={"width": 390, "height": 844}))
        self.assertTrue(result.ticket["id"])
        e = self.event("viewport_mismatch")
        self.assertEqual(e.data["map"], {"width": 1440, "height": 900})
        self.assertEqual(e.data["captured"], {"width": 390, "height": 844})
        self.assertIn("rescan_submitted", self.kinds())


class K13NoHtmlLeaves(Case):

    def test_K13_the_rendered_html_stays_in_the_sdk(self) -> None:
        marker = "secret-page-text-7f3a"
        self.kit().rebuild(captured(html_v2(header=marker)))
        (body,) = self.server.rescan_bodies
        self.assertNotIn("html", body)
        self.assertNotIn(marker, json.dumps(body))
        self.assertEqual(set(body) - {"model"},
                         {"map_id", "url", "nodes", "hidden_nodes", "viewport", "scroll", "material"})
        self.assertEqual(body["map_id"], self.human["meta"]["id"])


class K14AutoReplace(Case):

    def test_K14_a_candidate_that_passes_is_adopted(self) -> None:
        self.builds(map_v2())
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(self.event("rescan_submitted").data["ticket"], result.ticket)
        self.assertEqual(result.status, "replaced")
        self.assertEqual(len(self.server.adopted()), 1)
        e = self.event("map_replaced")
        self.assertEqual(e.data["previous_map_id"], self.human["meta"]["id"])
        changes = e.data["key_changes"]
        self.assertEqual(changes["lists"], {"kept": ["job_7f3a.list_0"], "added": [], "removed": []})
        self.assertEqual(changes["fields"]["job_7f3a.list_0"], {"kept": ["text", "text_2"], "added": [], "removed": []})
        self.assertEqual(result.key_changes, changes)
        self.assertEqual(result.map_id, self.current(kit), "the adopted map is the page's current map now")
        self.assertEqual(kit._maps.locate(URL)[0].cause, "sdk_rescan")

    def test_K14_waiting_polls_until_done(self) -> None:
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "pending")
        calls = {"n": 0}

        def later(seconds):
            calls["n"] += 1
            if calls["n"] == 2:
                self.server.finish_rescan(result.ticket["id"], map_v2())
        self.sleep.side_effect = later
        self.assertEqual(kit.rebuild_result(result.ticket, wait=60).status, "replaced")


class K15Check(Case):

    def test_K15_a_candidate_that_does_not_read_the_screen_is_rejected(self) -> None:
        self.builds(map_v1())                                  # the model gave back the old layout's map
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("rejected", "check"))
        self.assertEqual(self.event("rescan_rejected").data["reason"], "check")
        self.assertEqual(self.server.adopted(), [])
        self.assertEqual(self.current(kit), self.human["meta"]["id"])

    def test_K15_an_empty_screen_is_rejected(self) -> None:
        self.builds(map_v2())
        result = self.kit(auto_replace=True).rebuild(captured(html_v2(rows=0)))
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.server.adopted(), [])

    def test_K15_rejected_even_when_auto_replace_is_off(self) -> None:
        self.builds(map_v1())
        result = self.kit(auto_replace=False).rebuild(captured(html_v2()))
        self.assertEqual(result.status, "rejected")
        self.assertNotIn("rescan_ready", self.kinds())


class K16SameKeys(Case):

    def test_K16_changed_keys_are_rejected(self) -> None:
        self.builds(map_v3())
        result = self.kit(auto_replace="same_keys").rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("rejected", "keys_changed"))
        e = self.event("rescan_rejected")
        self.assertEqual(e.data["reason"], "keys_changed")
        self.assertEqual(e.data["key_changes"]["lists"]["removed"], ["job_7f3a.list_0"])
        self.assertEqual(self.server.adopted(), [])

    def test_K16_kept_keys_are_adopted(self) -> None:
        self.builds(map_v2())
        self.assertEqual(self.kit(auto_replace="same_keys").rebuild(captured(html_v2())).status, "replaced")


class K17Ready(Case):

    def test_K17_off_means_ready_then_adopt_by_hand(self) -> None:
        self.builds(map_v2())
        kit = self.kit()
        self.assertEqual(settings.AUTO_REPLACE, AutoReplace.NEVER)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "ready")
        self.assertTrue(result.checked)
        self.assertIn("rescan_ready", self.kinds())
        self.assertEqual(self.server.adopted(), [])
        self.assertEqual(self.current(kit), self.human["meta"]["id"], "the current map is untouched")
        done = kit.adopt(result)
        self.assertEqual(done.status, "replaced")
        self.assertEqual(len(self.server.adopted()), 1)
        self.assertIn("map_replaced", self.kinds())
        self.assertEqual(self.current(kit), done.map_id)

    def test_K17_only_a_ready_rebuild_is_adopted(self) -> None:
        self.builds(map_v1())
        kit = self.kit()
        with self.assertRaises(ValueError):
            kit.adopt(kit.rebuild(captured(html_v2())))


class K18Ticket(Case):

    def test_K18_a_ticket_outlives_the_process(self) -> None:
        result = self.kit(auto_replace=True).rebuild(captured(html_v2()))
        self.assertEqual(result.status, "pending")
        saved = json.dumps(result.ticket)
        self.assertNotIn("Notice", saved, "the ticket carries no page text")
        self.server.finish_rescan(result.ticket["id"], map_v2())
        second = self.kit(auto_replace=True)                   # another process — its own memory cache
        self.assertEqual(second.rebuild_result(json.loads(saved), captured=html_v2()).status, "replaced")

    def test_K18_without_the_html_a_new_process_does_not_adopt(self) -> None:
        result = self.kit(auto_replace=True).rebuild(captured(html_v2()))
        self.server.finish_rescan(result.ticket["id"], map_v2())
        later = self.kit(auto_replace=True).rebuild_result(result.ticket)
        self.assertEqual((later.status, later.checked), ("ready", False),
                         "nothing to check the candidate on — the user decides")
        self.assertEqual(self.server.adopted(), [])


class K19ServerSays(Case):

    def test_K19_the_daily_limit(self) -> None:
        self.server.rescan_limit = 0                           # 429 rescan_limit
        result = self.kit().rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", "limit"))
        self.assertEqual(self.event("rescan_skipped").data["reason"], "limit")

    def test_K19_no_credits(self) -> None:
        self.server.credits = 0
        result = self.kit().rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", "no_credits"))
        self.assertEqual(self.event("rescan_skipped").data["reason"], "no_credits")

    def test_K19_a_failed_rescan(self) -> None:
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        self.server.finish_rescan(result.ticket["id"], failed=True)
        self.assertEqual(kit.rebuild_result(result.ticket).status, "failed")
        self.assertIn("rescan_failed", self.kinds())

    def test_K19_server_down_on_submit(self) -> None:
        kit = self.kit()
        kit.read(html_v1(), URL)                               # the map is cached
        self.server.stop()
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", "server"))
        self.assertEqual(self.event("rescan_skipped").data["reason"], "server")

    def test_K19_the_server_dedupes(self) -> None:
        with mock.patch.object(settings, "RESCAN_MIN_SECONDS", 0.0):
            first = self.kit().rebuild(captured(html_v2()))
            second = self.kit().rebuild(captured(html_v2()))
        self.assertEqual(first.ticket["id"], second.ticket["id"])
        self.assertEqual(self.server.credits_spent, 1)


class K20Revert(Case):

    def test_K20_revert_an_sdk_map(self) -> None:
        self.builds(map_v2())
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        back = kit.revert(URL)
        self.assertEqual(back.map_id, self.human["meta"]["id"])
        self.assertEqual(back.url, URL)
        self.assertEqual(self.current(kit), self.human["meta"]["id"])
        e = self.event("map_reverted")
        self.assertEqual(e.data["reverted_map_id"], result.map_id)

    def test_K20_a_human_map_is_refused(self) -> None:
        kit = self.kit()
        with self.assertRaises(errors.RevertRefused) as caught:
            kit.revert(URL)
        self.assertEqual(caught.exception.reason, "not_sdk_map")
        self.assertEqual(self.current(kit), self.human["meta"]["id"])

    def test_K20_an_address_without_a_map(self) -> None:
        with self.assertRaises(errors.RevertRefused) as caught:
            self.kit().revert("https://elsewhere.example/")
        self.assertEqual(caught.exception.reason, "no_map")


class K32SwitchOff(Case):
    """With "Allow the SDK to rebuild maps" off, every write route answers 403 `rescans_off` and spends no credit."""

    def test_K32_a_rebuild_is_refused_with_its_reason(self) -> None:
        self.server.rescans_on = False
        result = self.kit(auto_replace=True).rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", "rescans_off"))
        self.assertEqual(self.event("rescan_skipped").data["reason"], "rescans_off")
        self.assertEqual(self.server.credits_spent, 0)
        self.assertEqual(self.server.rescans, {})

    def test_K32_the_next_submit_may_try_again(self) -> None:
        """Turning it on in the console is enough — the refusal did not count as a submit for the interval."""
        self.server.rescans_on = False
        self.builds(map_v2())
        kit = self.kit()
        self.assertEqual(kit.rebuild(captured(html_v2())).reason, "rescans_off")
        self.server.rescans_on = True
        self.assertEqual(kit.rebuild(captured(html_v2())).status, "ready")

    def test_K32_adopt_and_revert_are_refused_too(self) -> None:
        self.builds(map_v2())
        kit = self.kit()
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "ready")
        self.server.rescans_on = False                       # turned off in the console meanwhile
        refused = kit.adopt(result)
        self.assertEqual((refused.status, refused.reason), ("skipped", "rescans_off"))
        self.assertEqual(self.current(kit), self.human["meta"]["id"], "the current map is untouched")
        with self.assertRaises(errors.RevertRefused) as reverted:
            kit.revert(URL)
        self.assertEqual(reverted.exception.reason, "rescans_off")


def edited(m: dict, name: str = "Edited by hand") -> dict:
    """The candidate after the previous map was renamed in the extension between the check and the adopt."""
    m = json.loads(json.dumps(m))
    s = m["extract"]["lists"][0]["sets"][0]
    s["name"], s["renamed"] = name, True
    return m


class K31CheckedCandidate(Case):
    """The adopt carries the checked candidate's hash; a changed candidate is checked again once, then rejected."""

    def test_K31_the_adopt_carries_the_checked_hash(self) -> None:
        self.builds(map_v2())
        self.assertEqual(self.kit(auto_replace=True).rebuild(captured(html_v2())).status, "replaced")
        (body,) = self.server.adopt_payloads()
        self.assertEqual(body.get("candidate_hash"), self.server.served_hashes[-1])

    def test_K31_changed_once_is_checked_again_and_adopted(self) -> None:
        self.builds(map_v2())
        self.server.candidate_changes = [edited(map_v2())]
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "replaced")
        first, second = self.server.adopt_payloads()
        self.assertNotEqual(first["candidate_hash"], second["candidate_hash"])
        self.assertEqual(second["candidate_hash"], self.server.served_hashes[-1],
                         "the hash of the candidate fetched again")
        self.assertEqual(self.server.adoptions(), [result.ticket["id"]])
        self.assertEqual(kit.read(html_v2(), URL).lists[0]["name"], "Edited by hand",
                         "the adopted map is the new candidate, not the one checked first")
        self.assertEqual(self.current(kit), result.map_id)
        self.assertNotIn("rescan_rejected", self.kinds())

    def test_K31_changed_into_one_that_fails_the_check_is_not_adopted(self) -> None:
        self.builds(map_v2())
        self.server.candidate_changes = [map_v1()]             # the new candidate does not read the screen
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.event("rescan_rejected").data["reason"], "check", "checked again — not adopted unchecked")
        self.assertEqual(self.server.adoptions(), [])
        self.assertEqual(self.current(kit), self.human["meta"]["id"])

    def test_K31_changed_twice_is_rejected(self) -> None:
        self.builds(map_v2())
        self.server.candidate_changes = [edited(map_v2()), edited(map_v2(), "Edited again")]
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("rejected", "candidate_changed"))
        self.assertEqual(self.event("rescan_rejected").data["reason"], "candidate_changed")
        self.assertEqual(len(self.server.adopt_payloads()), 2, "one more try, not more")
        self.assertEqual(self.server.adoptions(), [])
        self.assertNotIn("map_replaced", self.kinds())
        self.assertEqual(self.current(kit), self.human["meta"]["id"])


class B4Decline(Case):
    """A candidate the SDK's check rejected — and only that — is declined on the server."""

    def test_B4_a_rejected_candidate_is_declined(self) -> None:
        self.builds(map_v1())
        result = self.kit(auto_replace=True).rebuild(captured(html_v2()))
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.server.declined(), [f"/v1/sdk/rescans/{result.ticket['id']}/decline"])
        self.assertEqual(self.server.adoptions(), [])

    def test_B4_declined_also_when_auto_replace_is_off(self) -> None:
        self.builds(map_v1())
        result = self.kit(auto_replace=False).rebuild(captured(html_v2()))
        self.assertEqual(result.status, "rejected")
        self.assertEqual(self.server.declined(), [f"/v1/sdk/rescans/{result.ticket['id']}/decline"])

    def test_B4_a_ready_candidate_is_not_declined(self) -> None:
        self.builds(map_v2())
        kit = self.kit(auto_replace=False)
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual(result.status, "ready")
        self.assertEqual(self.server.declined(), [], "the user may still adopt it")
        kit.adopt(result)
        self.assertEqual(self.server.declined(), [])

    def test_B4_a_failed_rescan_is_not_declined(self) -> None:
        kit = self.kit(auto_replace=True)
        result = kit.rebuild(captured(html_v2()))
        self.server.finish_rescan(result.ticket["id"], failed=True)
        self.assertEqual(kit.rebuild_result(result.ticket).status, "failed")
        self.assertEqual(self.server.declined(), [], "the server knows a failure itself")


class B4SamePage(Case):

    def test_B4_the_same_screen_is_refused_without_credits(self) -> None:
        self.server.same_page = True                           # 429 same_page
        kit = self.kit()
        result = kit.rebuild(captured(html_v2()))
        self.assertEqual((result.status, result.reason), ("skipped", "same_page"))
        self.assertEqual(self.event("rescan_skipped").data["reason"], "same_page")
        self.assertEqual(self.server.credits_spent, 0)
        self.assertEqual(len(self.server.rescan_bodies), 1, "asked once — not retried like a rate limit")
        self.server.same_page = False
        self.assertEqual(kit.rebuild(captured(html_v2())).status, "pending", "not held back by the interval")


if __name__ == "__main__":
    unittest.main()
