"""Rebuilding a map that stopped fitting — submit what the browser captured, wait, check the candidate on the same
screen, adopt (or not); revert a map the SDK made."""

from __future__ import annotations

import dataclasses
import json
import logging
import threading
from datetime import datetime, timedelta
from time import sleep
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple
import urllib.parse

from olssigo import settings
from olssigo.clock import parse_utc, utc_now, utc_text
from olssigo.errors import NoCredits, OlssigoError, RevertRefused, ServerMismatch, ServerUnavailable
from olssigo.maps import Map, MapLike, _identity
from olssigo.page_key import on_page
from olssigo.reader import newer_version, too_new
from olssigo.rescan import KeepCore, lost_keys, Outcome, RescanSpec, Ticket, key_changes, keys_kept, rescan_spec
from olssigo.wire import _BadCursor, _Coded, _NotFound


class Refused(OlssigoError):
    """A rebuild was not submitted — internal: `reading.rebuild()` returns it as `skipped` with `reason` (an
    `olssigo.RebuildReason`) and `retry_at` (UTC `datetime`, when it may be tried again, if known)."""

    def __init__(self, message: str, reason: str, retry_at: Any = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.retry_at = retry_at

log = logging.getLogger("olssigo")


class _Rebuilds:
    """The rebuilding behind `Olssigo`: submit, poll, check, adopt and revert."""

    def __init__(self, client: Any, maps: Any) -> None:
        self._client = client
        self._wire = client._wire
        self._cache = client._cache
        self._maps = maps
        # ticket id → the captured HTML, kept for the check and the adopt while the rebuild is not finished
        # (`ready` · `pending`), oldest first, at most `settings.REBUILD_SCREENS_MAX`
        self._screens: Dict[str, Any] = {}
        self._rescan_lock = threading.Lock()
        # page keys whose submit is on its way in this process — another thread's rebuild of the page within
        # `RebuildRules.every` is skipped (`interval`) instead of sent as well; its `last_rebuild` is written once
        # accepted
        self._in_flight: Dict[str, int] = {}
        self._models: Optional[List[Dict[str, Any]]] = None

    def rescan_spec(self, the_map: MapLike, *, ask: bool = True) -> RescanSpec:
        """`rescan_spec(map)` with the node limit of the map's model, as the server reports it. With `ask=False`
        only a model list already received is used (no request); without one, the SDK's own limit."""
        raw = the_map.raw if isinstance(the_map, Map) else the_map
        limit = None
        try:
            limit = self._node_limit(raw, ask=ask)
        except (ServerUnavailable, ServerMismatch, _NotFound):
            pass                                      # use the SDK's own limit; the server still enforces its own
        return rescan_spec(raw, node_limit=limit)

    def _node_limit(self, raw: Mapping[str, Any], *, ask: bool) -> Optional[int]:
        """The node limit of the map's model (else the default model), from the server's model list — asked for when
        `ask`, else only a list already received. None when not known."""
        models = self._model_list() if ask or self._models is not None else []
        wanted = ((raw.get("meta") or {}).get("made_by") or {}).get("model")
        chosen = next((m for m in models if m.get("id") == wanted), None) or \
            next((m for m in models if m.get("default")), None)
        limit = (chosen or {}).get("node_limit")
        return limit if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0 else None

    def _model_list(self) -> List[Dict[str, Any]]:
        if self._models is None:
            answer = self._wire.get("/v1/sdk/models") or {}
            self._models = [m for m in answer.get("models") or [] if isinstance(m, dict)]
        return self._models

    def rescan(self, captured: Mapping[str, Any], the_map: MapLike, *,
               hold: Optional[Callable[[], Optional[datetime]]] = None, retry_every: Optional[float] = None,
               force: bool = False, chosen: Optional[Tuple[str, ...]] = None, rules: Any = None,
               when: Tuple[str, ...] = ("stale",)) -> Ticket:
        """Submit a rebuild of `the_map` from a capture (nodes, address, viewport, scroll, the structure of the page
        fetched without cookies, and the keys of the units that do not read it — never the HTML or its text).

        The captured page is read with the map first; only the units that read it `stale` are sent to be fixed.
        Raises `Refused` when the capture is not a 200 of the map's page, is a block screen (`blocked`), every
        unit reads it (`not_broken` — `force` does not pass this), every unit that does not read it was tried within
        `retry_every` (`already_tried`, unless `force`), or (`hold`: when `RebuildRules.every` is on and not forced,
        gives the time the page may be rebuilt again, if still ahead) another thread of this process is submitting the
        same page now or has just submitted it (`interval`). An accepted submit (a new rebuild, or the server's answer
        that one of this page is already under way) is written into the page's `last_rebuild` at once —
        `RebuildRules.every` counts from it in every process sharing the cache folder. `chosen`: the units the
        caller picked — sent as they are (no `not_broken`, no `already_tried`; a block screen is still refused).
        `rules` read the captured page as the caller reads it (core, fields on and off); `when`: the unit verdicts that
        are sent (`stale`, and `degraded` when asked).
        """
        client = self._client
        map_id, key = _identity(the_map)
        raw = the_map.raw if isinstance(the_map, Map) else the_map
        job_id = the_map.job_id if isinstance(the_map, Map) else ((raw.get("meta") or {}).get("cause")
                                                                  or {}).get("job_id")
        if not isinstance(captured, Mapping) or not isinstance(captured.get("nodes"), list):
            raise ValueError("captured must be what page.capture_script() returned in your browser")

        def refuse(reason: str, why: str) -> None:
            client._event("rebuild_skipped", map_id, (why,), data={"reason": reason})
            raise Refused(why, reason)

        page_of(captured, key, refuse)
        size_of(captured, self._node_limit(raw, ask=False), refuse)   # by a model list already received, if any
        units = self._unread(captured, raw, key, map_id, retry_every, force, refuse, chosen, rules, when)
        page_key = (the_map.head or {}).get("page_key") if isinstance(the_map, Map) else None
        with self._rescan_lock:
            if hold is not None and page_key in self._in_flight:
                refuse("interval", "this page is being submitted by another thread of this process")
            until = hold() if hold is not None else None     # another thread submitted it while this one read it
            if until is not None:
                why = (f"this page was rebuilt within RebuildRules.every — next from {utc_text(until)}, "
                       "or pass force=True")
                client._event("rebuild_skipped", map_id, (why,),
                              data={"reason": "interval", "retry_at": utc_text(until)})
                raise Refused(why, "interval", retry_at=until)
            if page_key:
                self._in_flight[page_key] = self._in_flight.get(page_key, 0) + 1
        try:
            return self._submit(captured, the_map, raw, map_id, key, job_id, refuse, units)
        finally:
            if page_key:
                with self._rescan_lock:
                    left = self._in_flight.pop(page_key, 1) - 1
                    if left:
                        self._in_flight[page_key] = left

    @staticmethod
    def _screen_read(captured: Mapping[str, Any], raw: Mapping[str, Any], key: Optional[str],
                     refuse: Any, rules: Any = None) -> Tuple[str, List[Dict[str, Any]]]:
        """Read the captured page with the map: (verdict, units). Refuses (`Refused`) a block screen or a
        whole-page verdict — such a screen neither goes to the server nor checks a candidate."""
        from olssigo import reader
        html = captured.get("html")
        if not isinstance(html, (str, bytes)):
            raise ValueError("captured must be what page.capture_script() returned in your browser — it has no "
                             "page (html)")
        try:
            result = reader.read(html, raw, captured.get("url") or key or "", rendered=True, rules=rules,
                                 on_event=lambda e: None)
        except (OlssigoError, ValueError, TypeError) as err:
            raise ValueError(f"the captured page could not be read with this map: {err}") from None
        verdict = result["page"]["verdict"]
        items = list(result["lists"]) + list(result["records"])
        if verdict == "blocked":
            why = next((str(p) for item in items for p in item["problems"]), "blocked")
            refuse("blocked", f"the captured page is a block screen ({why}) — rebuilding it would map that screen")
        if verdict in ("gone", "unavailable", "moved"):
            refuse("status" if verdict != "moved" else "other_page", f"the captured page reads as {verdict}")
        return verdict, items

    def _unread(self, captured: Mapping[str, Any], raw: Mapping[str, Any], key: Optional[str], map_id: Optional[str],
                retry_every: Optional[float], force: bool, refuse: Any,
                chosen: Optional[Tuple[str, ...]] = None, rules: Any = None,
                when: Tuple[str, ...] = ("stale",)) -> List[str]:
        """The keys of the units the captured page reads with a verdict in `when` (`stale` by default), in the map's
        order — what a rebuild fixes. Refuses (`Refused`) a block screen or a whole-page verdict, a page every unit
        reads, and a page whose units that do not read were all tried within `retry_every` (unless `force`)."""
        from olssigo import reader
        _, items = self._screen_read(captured, raw, key, refuse, rules)
        if chosen is not None:                       # the caller picked them: sent as they are, in the map's order
            return [k for k in reader.unit_keys(raw) if k in chosen]
        readable = set(reader.unit_keys(raw))
        stale = [item for item in items if item["verdict"] in when and item["key"] in readable]
        if not stale:
            refuse("not_broken", "no unit to rebuild reads the captured page broken — nothing to rebuild")
        marks = [parse_utc(item.get("unrepaired_at")) for item in stale]
        if not force and all(m is not None for m in marks):
            until = None if retry_every is None else \
                min(m + timedelta(seconds=retry_every) for m in marks if m is not None)
            if until is None or utc_now() < until:
                why = ("every broken unit was tried lately by a rebuild that could not fix it — "
                       + (f"next from {utc_text(until)}, or pass force=True" if until is not None else
                          "RebuildRules.retry_unfixed_every is off, pass force=True"))
                self._client._event("rebuild_skipped", map_id, (why,),
                                    data={"reason": "already_tried", "retry_at": utc_text(until) if until else None,
                                          "units": [item["key"] for item in stale]})
                raise Refused(why, "already_tried", retry_at=until)
        return [item["key"] for item in stale]

    def _submit(self, captured: Mapping[str, Any], the_map: MapLike, raw: Mapping[str, Any], map_id: Optional[str],
                key: Optional[str], job_id: Optional[str], refuse: Any, units: List[str]) -> Ticket:
        client = self._client
        wanted_view = ((raw.get("page") or {}).get("identity") or {}).get("viewport")
        got_view = captured.get("viewport")
        if wanted_view and got_view and (wanted_view.get("width"), wanted_view.get("height")) != \
                (got_view.get("width"), got_view.get("height")):
            client._event("viewport_mismatch", map_id, (f"{got_view} is not {wanted_view}",),
                          data={"map": dict(wanted_view), "captured": dict(got_view)})
        try:
            answer = self._wire.post("/v1/sdk/rescans",
                                     _rescan_body(raw, map_id, captured, got_view or wanted_view, units)) or {}
        except BaseException as err:          # not submitted: `last_rebuild` stays, so the next try is not held back
            self._not_submitted(err, map_id, refuse)
            raise
        page_id = ((the_map.head or {}).get("page_id") if isinstance(the_map, Map) else None)
        if isinstance(the_map, Map):
            self._maps.mark_rebuilt((the_map.head or {}).get("page_key"), utc_text(utc_now()), answer.get("id"))
        ticket = Ticket(id=answer["id"], map_id=map_id, job_id=job_id, page_key=key, url=captured.get("url"),
                        submitted_at=time_iso(), deduped=bool(answer.get("deduped")), page_id=page_id)
        self._keep_screen(ticket.id, _screen_of(captured))
        client._event("rebuild_submitted", map_id, (f"rebuild {ticket.id}",), data={"ticket": ticket.to_dict()})
        return ticket

    def _keep_screen(self, rescan_id: str, screen: Dict[str, Any]) -> None:
        """Keep the captured screen of a rebuild not finished, for its check (`settings.REBUILD_SCREENS_MAX`)."""
        with self._rescan_lock:
            self._screens.pop(rescan_id, None)         # a deduped or resumed one: its screen goes to the end
            self._screens[rescan_id] = screen
            while len(self._screens) > settings.REBUILD_SCREENS_MAX:
                del self._screens[next(iter(self._screens))]

    def _not_submitted(self, err: BaseException, map_id: Optional[str], refuse: Any) -> None:
        """Turn a failed submit into `Refused` or a `rebuild_skipped` event."""
        if isinstance(err, _Coded) and err.code == "rescans_off":
            refuse("server_off", "rebuilding maps with the SDK is off for this account — turn it on in the "
                                  "console's API key page")
        if isinstance(err, _Coded) and err.code == "same_page":
            refuse("same_page", "the server rebuilt this same screen lately and it was not adopted")
        if isinstance(err, _Coded) and err.code == "node_limit_exceeded":
            refuse("too_many_nodes", "the captured page has more nodes than the model takes")
        if isinstance(err, _Coded) and err.code == "unknown_units":
            refuse("map_changed", "the server's map of this page changed since it was loaded (a unit turned off or "
                                  "rescanned in the extension) — call pages.refresh()")
        if isinstance(err, _Coded) and err.code in ("too_many_open_jobs", "queue_full"):
            refuse("busy", "no place came free in your account's line — a later rebuild() sends it")
        if isinstance(err, _Coded) and err.status == 426:
            refuse("sdk_too_old", "the server takes rebuilds of this map only from a newer SDK — upgrade olssigo")
        if isinstance(err, NoCredits):
            self._client._event("rebuild_skipped", map_id, (str(err),), data={"reason": "no_credits"})
        elif isinstance(err, ServerUnavailable):
            self._client._event("rebuild_skipped", map_id, (str(err),), data={"reason": "server"})
        elif isinstance(err, _NotFound):
            refuse("not_found", "the server has no such map any more")

    def rescan_result(self, ticket: Ticket, wait: Optional[float] = None, *, html: Any = None,
                      captured: Optional[Mapping[str, Any]] = None, adopting: Any = False) -> Outcome:
        """Poll a rebuild for up to `wait` seconds, check the candidate on the captured screen, and adopt it per
        `adopting`.

        The screen is kept from `rescan` in this process while the rebuild is not finished (at most
        `settings.REBUILD_SCREENS_MAX`, the oldest go first); elsewhere, or once it is gone, pass `captured=` or
        `html=`. Without a screen the candidate is `ready` and unchecked (`rebuild_unchecked`), and never adopted by
        itself.
        """
        return self._finished(self._result(ticket, wait, html=html, captured=captured, adopting=adopting))

    def _finished(self, outcome: Outcome) -> Outcome:
        """Drop the kept screen of a rebuild that is over — anything but `ready` (waits for an adopt) and `pending` —
        and close the page's rebuild when nothing is left to resume: `adopted`, `failed` (the job failed, or the
        server no longer has it) and `rejected` by the check or for a lost core key (declined). A `ready` candidate
        stays open with the time it was first answered — taken up again only `RebuildRules.every` later. One
        `rejected` for `candidate_changed` · `sdk_too_old` stays open: another moment or SDK may answer otherwise."""
        if outcome.status not in ("ready", "pending"):
            with self._rescan_lock:
                self._screens.pop(outcome.ticket.id, None)
        if outcome.status in ("adopted", "failed") or (outcome.status == "rejected"
                                                       and outcome.reason in ("check", "core_lost")):
            self.close(outcome.ticket)
        elif outcome.status == "ready" and outcome.ticket.page_key:
            self._maps.answer_rebuild(outcome.ticket.page_key, outcome.ticket.id, utc_text(utc_now()))
        return outcome

    def close(self, ticket: Ticket) -> None:
        """Mark the ticket's rebuild closed in its page's line — no `rebuild` resumes it again."""
        if ticket.page_key:
            self._maps.close_rebuild(ticket.page_key, ticket.id)

    def _result(self, ticket: Ticket, wait: Optional[float], *, html: Any, captured: Optional[Mapping[str, Any]],
                adopting: Any) -> Outcome:
        state = self._state(ticket, wait)
        if isinstance(state, Outcome):
            return state
        if captured is not None:
            screen: Optional[Dict[str, Any]] = _screen_of(captured)
        elif html is not None:
            screen = {"html": html}
        else:
            with self._rescan_lock:
                screen = self._screens.get(ticket.id)
        return self._judge(ticket, state, screen, adopting)

    def resume(self, the_map: Map, url: Optional[str], capture: Callable[[], Mapping[str, Any]],
               wait: Optional[float], *, adopting: Any = False, rules: Any = None) -> Optional[Outcome]:
        """Take up the page's open rebuild (`last_rebuild.id`, not closed in this cache folder) instead of a new one:
        one request for its state (none when there is no open rebuild). None when there is nothing to take up — it
        expired (404), was declined, or was built on a map that is no longer the page's current map; those are
        closed and the caller goes on to a new rebuild. Otherwise the outcome: `pending` (still running — asked
        again next time), `failed` (once, then closed), or the candidate checked on the page captured now
        (`capture()` runs only then) and adopted per `adopting`. A capture that is not a 200 of the page, a block
        screen or a whole-page verdict raises `Refused` and leaves the rebuild open."""
        client = self._client
        map_id, key = _identity(the_map)
        page_key = (the_map.head or {}).get("page_key") or key
        last = self._maps.last_rebuild(page_key)
        if not isinstance(last, Mapping):
            return None
        rid = last.get("id")
        if not isinstance(rid, str) or not rid or last.get("closed"):
            return None
        ticket = Ticket(id=rid, map_id=map_id, job_id=the_map.job_id, page_key=page_key, url=url,
                        submitted_at=str(last.get("at") or ""), page_id=(the_map.head or {}).get("page_id"))
        gone = Outcome("failed", ticket, reason="expired")
        state = self._state(ticket, wait, gone=gone)
        if state is gone:
            self.close(ticket)
            return None
        if not isinstance(state, Outcome) and (state.get("declined") or state.get("previous_map_id") != map_id):
            self.close(ticket)            # declined, or the page's map changed since (adopted, rescanned, edited)
            return None
        status = state.status if isinstance(state, Outcome) else "done"
        client._event("rebuild_resumed", map_id, (f"took up rebuild {rid} of {ticket.submitted_at} ({status}) — "
                                                 "nothing submitted, no credits",),
                      data={"ticket": ticket.to_dict(), "status": status})
        if isinstance(state, Outcome):
            return self._finished(state)
        captured = capture()

        def refuse(reason: str, why: str) -> None:
            client._event("rebuild_skipped", map_id, (why + " — the open rebuild is kept for the next call",),
                          data={"reason": reason, "ticket": ticket.to_dict()})
            raise Refused(why, reason)
        page_of(captured, key, refuse)
        self._screen_read(captured, the_map.raw, key, refuse, rules)
        screen = _screen_of(captured)
        self._keep_screen(ticket.id, screen)          # `adopt()` of a `ready` one checks again on it when needed
        return self._finished(self._judge(ticket, state, screen, adopting))

    def _judge(self, ticket: Ticket, state: Mapping[str, Any], screen: Optional[Mapping[str, Any]],
               adopting: Any) -> Outcome:
        """Check a done rebuild's candidate on `screen` and adopt it per `adopting` (unchecked `ready` without
        one)."""
        client = self._client
        newer = self._too_new(ticket, state)
        if newer is not None:
            return newer
        base = self._candidate(ticket, state)
        candidate = base["map"]
        changes = base["key_changes"]
        if screen is None or screen.get("html") is None:
            client._event("rebuild_ready", ticket.map_id, ("not checked — no captured screen in this process",),
                          data={"candidate_map_id": candidate.id, "key_changes": changes, "checked": False})
            client._event("rebuild_unchecked", ticket.map_id,
                          ("not checked — pass captured= to check it, or adopt it by hand",),
                          data={"candidate_map_id": candidate.id, "checked": False, "measured": measured_of(candidate),
                                "ticket": ticket.to_dict()})
            return Outcome("ready", checked=False, **base)
        checked = self._checked(ticket, base, screen, adopting)
        if checked.status != "ready":
            return checked
        if adopting in (True, "if_core_kept"):
            return self._adopt(checked, screen, adopting=adopting)
        client._event("rebuild_ready", ticket.map_id, ("a checked candidate — adopt it with result.adopt()",),
                      data={"candidate_map_id": candidate.id, "key_changes": changes, "checked": True})
        return checked

    def _state(self, ticket: Ticket, wait: Optional[float], without: Tuple[str, ...] = (), *,
               gone: Optional[Outcome] = None) -> Any:
        """The server's state for a finished rescan, or a `pending` · `failed` outcome. `without`: the units whose fix
        the check left out — the candidate is built with them as they were (`unrepaired`). `gone`: what a 404 gives
        instead of `failed` (`expired`) and its event."""
        client = self._client
        budget = settings.REBUILD_WAIT_SECONDS if wait is None else float(wait)
        waited = 0.0
        path = f"/v1/sdk/rescans/{urllib.parse.quote(ticket.id, safe='')}"
        if without:
            path += "?without=" + urllib.parse.quote(",".join(without), safe=",")
        while True:
            try:
                state = self._wire.get(path) or {}
            except _NotFound:
                if gone is not None:
                    return gone
                client._event("rebuild_failed", ticket.map_id, ("the server no longer has this rescan",),
                              data={"ticket": ticket.to_dict()})
                return Outcome("failed", ticket, reason="expired")
            if state.get("status") not in ("queued", "running") or waited >= budget:
                break
            sleep(settings.REBUILD_POLL_SECONDS)
            waited += settings.REBUILD_POLL_SECONDS
        status = state.get("status")
        if status in ("queued", "running"):
            return Outcome("pending", ticket)
        if status != "done" or not isinstance(state.get("map"), dict):
            client._event("rebuild_failed", ticket.map_id, (f"the server could not rebuild the map ({status})",),
                          data={"ticket": ticket.to_dict()})
            return Outcome("failed", ticket, reason=status if status in ("failed", "expired") else "failed")
        return state

    def _too_new(self, ticket: Ticket, state: Mapping[str, Any]) -> Optional[Outcome]:
        """`rejected` (`sdk_too_old`) for a candidate newer than this SDK reads — it cannot be checked or read here;
        left on the server, not declined. None for one this SDK reads."""
        version = newer_version(state["map"])
        if version is None:
            return None
        candidate = _candidate_map(ticket, state)
        self._client._event("rebuild_rejected", ticket.map_id, (too_new(version),),
                            data={"reason": "sdk_too_old", "version": version, "max": settings.MAP_VERSION_MAX,
                                  "candidate_map_id": candidate.id})
        return Outcome("rejected", ticket, map=candidate, previous_map_id=ticket.map_id, reason="sdk_too_old")

    def _candidate(self, ticket: Ticket, state: Mapping[str, Any]) -> Dict[str, Any]:
        """The outcome's parts for the candidate in a done state."""
        candidate = _candidate_map(ticket, state)
        previous = self._previous(ticket)
        changes = key_changes(previous, candidate) if previous is not None else None
        hashed = state.get("candidate_hash")
        marks = state.get("units")
        units = {str(k): str(v) for k, v in marks.items()} if isinstance(marks, Mapping) else None
        if units is not None:
            units.update((str(k), "added") for k in state.get("added") or [])
        return dict(ticket=ticket, map=candidate, previous_map_id=ticket.map_id, key_changes=changes,
                    unmatched_names=list(state.get("column_renames") or []),
                    candidate_hash=hashed if isinstance(hashed, str) else None,
                    units=units)

    def _checked(self, ticket: Ticket, base: Dict[str, Any], screen: Mapping[str, Any],
                 adopting: Any = False) -> Outcome:
        """Check the candidate on the screen → `ready`, or `rejected` (and declined on the server)."""
        client = self._client
        candidate, changes = base["map"], base["key_changes"]
        if base.get("units") is not None:
            return self._checked_repair(ticket, base, screen, adopting)
        ok, verdict, rows = self._check(screen["html"], candidate, ticket.url)
        if not ok:
            client._event("rebuild_rejected", ticket.map_id,
                          (f"the candidate reads the screen as {verdict} ({rows} rows)",),
                          data={"reason": "check", "verdict": verdict, "rows": rows, "key_changes": changes,
                                "candidate_map_id": candidate.id})
            self._decline(ticket)
            return Outcome("rejected", reason="check", checked=True, **base)
        if adopting == "if_core_kept" and changes is not None and not keys_kept(changes, _core(adopting)):
            client._event("rebuild_rejected", ticket.map_id, ("a core key does not carry over — not adopted",),
                          data={"reason": "core_lost", "key_changes": changes, "candidate_map_id": candidate.id})
            self._decline(ticket)
            return Outcome("rejected", reason="core_lost", checked=True, **base)
        return Outcome("ready", checked=True, **base)

    def _checked_repair(self, ticket: Ticket, base: Dict[str, Any], screen: Mapping[str, Any], adopting: Any,
                        asked: Tuple[str, ...] = ()) -> Outcome:
        """Check a candidate that fixed only the units that did not read (`base["units"]`), on the captured screen.

        Every `kept` unit must read the screen as the previous map read it — else the candidate is `rejected`
        (`check`) and declined. A `repaired` unit that still does not read it (`ok` or `degraded` with a record), or
        whose fix drops a field key with `adopting="if_core_kept"`, is left out, and so is an `added` one that does not
        read the screen (it drops nothing: the unit it replaces stays): the candidate is asked for once more without
        those (no new model run, no credit), and checked again. Units left `unrepaired` are not
        checked — their mark is the point. A candidate that fixed nothing passes too."""
        client = self._client
        candidate, marks = base["map"], dict(base["units"] or {})
        previous = self._previous(ticket)

        def rejected(why: str, data: Dict[str, Any]) -> Outcome:
            client._event("rebuild_rejected", ticket.map_id, (why,),
                          data={"reason": "check", "candidate_map_id": candidate.id, **data})
            self._decline(ticket)
            return Outcome("rejected", reason="check", checked=True, **base)
        if previous is None:
            return rejected("the previous map could not be read to check the units that read the page", {})
        before = self._unit_reads(screen["html"], previous, ticket.url)
        after = self._unit_reads(screen["html"], candidate.raw, ticket.url)
        changed = [k for k, mark in marks.items() if mark == "kept" and before.get(k, ("missing", 0))[0] !=
                   after.get(k, ("missing", 0))[0]]
        if changed:
            return rejected(f"the candidate reads units it should have kept differently ({', '.join(changed)})",
                            {"units": changed})
        left: Dict[str, str] = {}
        changes = base["key_changes"] or {}
        for k, mark in marks.items():
            if mark not in ("repaired", "added"):
                continue
            verdict, rows = after.get(k, ("missing", 0))
            if verdict not in ("ok", "degraded") or rows < 1:
                left[k] = "not_read"
            elif mark == "repaired" and adopting == "if_core_kept" and \
                    lost_keys((changes.get("fields") or {}).get(k) or {}, _core(adopting)):
                left[k] = "core_lost"
        if left and asked:
            return rejected("the candidate asked without the left-out fixes still has fixes that do not read the "
                            "page", {"units": sorted(left)})
        if left:
            state = self._state(ticket, 0, without=tuple(left))
            if isinstance(state, Outcome):
                return state
            newer = self._too_new(ticket, state)
            if newer is not None:
                return newer
            again = self._checked_repair(ticket, self._candidate(ticket, state), screen, adopting,
                                         asked=tuple(left))
            if again.status != "ready":
                return again
            client._event("rebuild_left_out", ticket.map_id,
                          tuple(f"{k}: " + ("the fix drops a core field key" if why == "core_lost" else
                                            "the added list does not read the page" if marks[k] == "added" else
                                            "the fix still does not read the page")
                                for k, why in left.items()),
                          data={"left_out": dict(left), "candidate_map_id": again.map.id if again.map else None})
            return dataclasses.replace(again, left_out={**left, **again.left_out})
        return Outcome("ready", checked=True, left_out={}, **{k: v for k, v in base.items() if k != "left_out"})

    @staticmethod
    def _unit_reads(screen: Any, the_map: Mapping[str, Any], url: Optional[str]) -> Dict[str, Tuple[str, int]]:
        """Each unit's verdict and row count when `the_map` reads the screen; empty when it cannot be read."""
        from olssigo import reader
        try:
            result = reader.read(screen, the_map, url or ((the_map.get("page") or {}).get("url")) or "",
                                 rendered=True, on_event=lambda e: None)
        except (OlssigoError, ValueError, TypeError):
            return {}
        out = {ln["key"]: (ln["verdict"], sum(len(b["rows"]) for b in ln["boxes"])) for ln in result["lists"]}
        out.update({r["key"]: (r["verdict"], 1 if r.get("row") else 0) for r in result["records"]})
        return out

    def _decline(self, ticket: Ticket) -> None:
        """Tell the server this candidate will not be used. A failure here changes nothing for the caller."""
        try:
            self._wire.post(f"/v1/sdk/rescans/{urllib.parse.quote(ticket.id, safe='')}/decline")
        except (OlssigoError, _NotFound, _BadCursor, _Coded):
            log.info("the server did not take the decline of rescan %s", ticket.id)

    def adopt(self, outcome: Outcome) -> Outcome:
        """Make a `ready` candidate the page's current map → `adopted`, re-checking one that changed on the server."""
        if outcome.status not in ("ready", "adopted") or outcome.map is None:
            raise ValueError(f"nothing to adopt — the outcome is {outcome.status}")
        if outcome.status == "adopted":
            return outcome
        with self._rescan_lock:
            screen = self._screens.get(outcome.ticket.id) if outcome.checked else None
        return self._finished(self._adopt(outcome, screen))

    def _adopt(self, outcome: Outcome, screen: Optional[Mapping[str, Any]] = None, *, again: bool = True,
               adopting: Any = False) -> Outcome:
        """POST the adopt; on 409 `candidate_changed`, check the new candidate and try once more."""
        client = self._client
        ticket = outcome.ticket
        body: Dict[str, Any] = {}
        if outcome.candidate_hash:
            body["candidate_hash"] = outcome.candidate_hash
        if outcome.left_out:
            body["without"] = list(outcome.left_out)          # the candidate that was checked — built without them
        try:
            line = self._wire.post(f"/v1/sdk/rescans/{urllib.parse.quote(ticket.id, safe='')}/adopt", body) or {}
        except _NotFound:
            client._event("rebuild_failed", ticket.map_id, ("the server no longer has this rescan — not adopted",),
                          data={"ticket": ticket.to_dict()})
            return Outcome("failed", ticket, reason="expired")
        except _Coded as err:
            if err.code == "rescans_off":
                raise Refused("Rebuilding maps with the SDK is off for this account — turn it on in the "
                                    "console's API key page.", "server_off") from None
            if err.status == 426:
                raise Refused("The server takes this adopt only from a newer SDK — upgrade olssigo.",
                                    "sdk_too_old") from None
            if err.code != "candidate_changed":
                raise
            return self._changed(outcome, screen, again, adopting)
        # Re-read the server's file: a candidate rebuilt under the same id must not stay cached with its old body. The
        # adopted map is the checked candidate, so that is what is kept when the file cannot be read back.
        stored = self._maps.fetch(line) if line.get("map") else None
        if stored is None:
            stored = json.loads(json.dumps(outcome.map.raw))
            self._cache.put_body(outcome.map.id, stored)
        if line.get("map"):
            self._maps.remember(line)                 # the next read uses the new map without loading again
        adopted = Map(stored, line if line.get("map") else outcome.map.head)
        client._event("map_adopted", ticket.map_id, (f"{ticket.map_id} -> {adopted.id}",),
                      data={"previous_map_id": ticket.map_id, "map_id": adopted.id, "key_changes": outcome.key_changes,
                            "unmatched_names": outcome.unmatched_names})
        return Outcome("adopted", ticket, map=adopted, previous_map_id=ticket.map_id, key_changes=outcome.key_changes,
                       checked=outcome.checked, unmatched_names=outcome.unmatched_names,
                       candidate_hash=outcome.candidate_hash, units=outcome.units, left_out=dict(outcome.left_out))

    def _changed(self, outcome: Outcome, screen: Optional[Mapping[str, Any]], again: bool,
                 adopting: Any = False) -> Outcome:
        """Handle 409 `candidate_changed`: the previous map was edited between the check and the adopt."""
        client = self._client
        ticket = outcome.ticket

        def rejected(why: str) -> Outcome:
            client._event("rebuild_rejected", ticket.map_id, (why,),
                          data={"reason": "candidate_changed", "key_changes": outcome.key_changes,
                                "candidate_map_id": outcome.map.id if outcome.map is not None else None})
            return Outcome("rejected", ticket, map=outcome.map, previous_map_id=ticket.map_id,
                           key_changes=outcome.key_changes, reason="candidate_changed", checked=outcome.checked,
                           unmatched_names=outcome.unmatched_names, candidate_hash=outcome.candidate_hash,
                           units=outcome.units, left_out=dict(outcome.left_out))
        if not again:
            return rejected("the candidate changed on the server again — not adopted")
        state = self._state(ticket, 0)
        if isinstance(state, Outcome):
            return state
        newer = self._too_new(ticket, state)
        if newer is not None:
            return newer
        base = self._candidate(ticket, state)
        if screen is not None and screen.get("html") is not None:
            fresh = self._checked(ticket, base, screen, adopting)
            if fresh.status != "ready":
                return fresh
        else:
            fresh = Outcome("ready", checked=False, **base)
        return self._adopt(fresh, screen, again=False, adopting=adopting)

    def _previous(self, ticket: Ticket) -> Optional[Dict[str, Any]]:
        body = self._cache.body(ticket.map_id) if ticket.map_id else None
        if body is None and ticket.job_id:
            try:
                body = self._wire.get(f"/v1/sdk/maps/{urllib.parse.quote(ticket.job_id, safe='')}")
            except (_NotFound, _BadCursor):
                return None
        return body if isinstance(body, dict) else None

    @staticmethod
    def _check(screen: Any, candidate: Map, url: Optional[str]) -> Tuple[bool, str, int]:
        """Read the screen with the candidate; it passes only with `ok` and at least one record."""
        from olssigo import reader
        try:
            result = reader.read(screen, candidate.raw, url or candidate.page.url or "", rendered=True,
                                 on_event=lambda e: None)
        except (OlssigoError, ValueError, TypeError):
            return False, "unreadable", 0
        rows = sum(len(b["rows"]) for ln in result["lists"] for b in ln["boxes"]) + \
            sum(1 for r in result["records"] if r.get("row"))
        verdict = result["page"]["verdict"]
        return verdict == "ok" and rows > 0, verdict, rows

    def revert(self, the_map: MapLike) -> Map:
        """Undo a map the SDK rebuilt and return the page's previous map; other maps raise `RevertRefused`."""
        map_id, _ = _identity(the_map)
        job_id = the_map.job_id if isinstance(the_map, Map) else None
        if not job_id:
            raise ValueError("this map has no extraction id to revert")
        try:
            line = self._wire.post(f"/v1/sdk/maps/{urllib.parse.quote(job_id, safe='')}/revert") or {}
        except _Coded as err:
            if err.code == "not_sdk_map":
                raise RevertRefused("Only maps the SDK rebuilt can be reverted — handle this one in the extension.",
                                    "not_sdk_map") from None
            if err.code == "rescans_off":
                raise RevertRefused("Rebuilding maps with the SDK is off for this account — turn it on in the "
                                    "console's API key page.", "server_off") from None
            if err.status == 426:
                raise RevertRefused("The server takes this revert only from a newer SDK — upgrade olssigo.",
                                    "sdk_too_old") from None
            raise
        except _NotFound:
            raise RevertRefused("The server has no such map (another account's, deleted, or never there).",
                                "not_found") from None
        back = self._maps.current(line) if line.get("map") else None
        if line.get("map"):
            self._maps.remember(line)                 # the next read uses the previous map again without loading again
        page_key = line.get("page_key") or ((the_map.head or {}).get("page_key") if isinstance(the_map, Map) else None)
        rid = (self._maps.last_rebuild(page_key) or {}).get("id")
        if rid:                                       # the page's last rebuild is not taken up again after a revert
            self._maps.close_rebuild(page_key, rid)
        self._client._event("map_reverted", map_id, (f"{map_id} reverted",),
                            data={"reverted_map_id": map_id, "map_id": back.id if back else None})
        if back is None:
            raise RevertRefused("The page has no map left after reverting.", "no_map")
        return back


def page_of(captured: Mapping[str, Any], key: Optional[str], refuse: Callable[[str, str], None]) -> None:
    """Refuse a capture that is not a 200 of the page `key` names (a page key or its base)."""
    status = captured.get("status")
    if status is not None and status != 200:
        refuse("status", f"the captured page answered {status}, not 200")
    if not on_page(key, captured.get("url")):
        refuse("other_page", f"the captured page ({captured.get('url')}) is not this map's page ({key})")


def size_of(captured: Mapping[str, Any], limit: Optional[int], refuse: Callable[[str, str], None]) -> None:
    """Refuse a capture with more nodes than the model takes (`limit`, when known), or one that stopped at its own."""
    if limit is not None and len(captured["nodes"]) > limit:
        refuse("too_many_nodes", f"the captured page has {len(captured['nodes'])} nodes; the model takes {limit}")
    if captured.get("truncated") is True:             # the capture stopped at the limit — a page that large is not sent
        refuse("too_many_nodes", "the captured page has more nodes than the model takes (the capture stopped at "
                                 "its limit)")


def _candidate_map(ticket: Ticket, state: Mapping[str, Any]) -> Map:
    """The candidate map of a done state, as a page's map."""
    return Map(state["map"], {"page_id": ticket.page_id, "page_key": ticket.page_key, "url": ticket.url,
                              "map": {"job_id": None, "map_id": (state["map"].get("meta") or {}).get("id")}})


def time_iso() -> str:
    return __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _screen_of(captured: Mapping[str, Any]) -> Dict[str, Any]:
    """The part of a capture kept to check a candidate: the rendered page (it never leaves the SDK)."""
    return {"html": captured.get("html")}


def measured_of(the_map: Map) -> str:
    """How much of a candidate the server measured (`meta.measured`): `full`, `partial` or `none`."""
    measured = (the_map.raw.get("meta") or {}).get("measured")
    return measured if measured in ("full", "partial") else "none"


def _rendered_elements(captured: Mapping[str, Any]) -> Optional[int]:
    """How many elements the captured screen had (its body and everything under it), or None when unknown or when
    the capture was taken far down the page, where a scrolled list has grown past the page's own size."""
    count = captured.get("element_count")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        return None
    scroll, view = captured.get("scroll"), captured.get("viewport")
    y = scroll.get("y") if isinstance(scroll, Mapping) else None
    height = view.get("height") if isinstance(view, Mapping) else None
    if (isinstance(y, (int, float)) and not isinstance(y, bool) and isinstance(height, (int, float))
            and not isinstance(height, bool) and height > 0 and y > height * settings.SCROLLED_FAR_SCREENS):
        return None
    return count


def material_of(captured: Mapping[str, Any]) -> Dict[str, Any]:
    """What the server measures the candidate from — the structure of the page fetched without cookies (tags,
    classes, positions, value shape steps; no text, no addresses), its status, the node numbers of next-page
    links and the size of the captured screen (its element count). Without a structure (not fetched, too large) it
    goes without one and the server leaves those values unknown."""
    given = captured.get("raw")
    raw: Mapping[str, Any] = given if isinstance(given, Mapping) else {}
    material: Dict[str, Any] = {"rel_next": [n for n in captured.get("rel_next") or []
                                             if isinstance(n, int) and not isinstance(n, bool) and n >= 0],
                                "rendered_elements": _rendered_elements(captured)}
    if isinstance(raw.get("skeleton"), list):
        material["raw"] = {"skeleton": raw["skeleton"]}
    status = raw.get("status")
    if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
        material["page"] = {"fetch": {"status": status}}
    return material


def _path_only(url: Any) -> Any:
    """The address without query, fragment and userinfo, so a rebuild never sends them."""
    if not isinstance(url, str):
        return url
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", ""))


def _rescan_body(raw: Mapping[str, Any], map_id: Optional[str], captured: Mapping[str, Any],
                 viewport: Any, units: List[str]) -> Dict[str, Any]:
    """The rebuild request: nodes, the address without its query, viewport, scroll, the material the server measures
    the candidate from, the keys of the units to fix (keys only — no verdict, reason, value or count) and that a new
    unit in the place of one it cannot fix is welcome — never the HTML."""
    body: Dict[str, Any] = {"map_id": map_id, "url": _path_only(captured.get("url")), "nodes": captured["nodes"],
                            "hidden_nodes": captured.get("hidden_nodes") or [],
                            "viewport": viewport, "scroll": captured.get("scroll") or {"x": 0, "y": 0},
                            "material": material_of(captured), "units": list(units),
                            "accept_added": True}
    model = ((raw.get("meta") or {}).get("made_by") or {}).get("model")
    if model:
        body["model"] = model
    return body


def _core(adopting: Any) -> frozenset:
    """The core field keys `Adopt.IF_CORE_KEPT` keeps — none: every key."""
    return adopting.core if isinstance(adopting, KeepCore) else frozenset()
