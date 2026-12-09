"""Rebuilding a map that stopped fitting — submit what the browser captured, wait, check the candidate on the same
screen, adopt (or not); revert a map the SDK made."""

from __future__ import annotations

import json
import logging
import threading
from time import monotonic, sleep
from typing import Any, Dict, List, Mapping, Optional, Tuple
import urllib.parse

from olssigo import settings
from olssigo.errors import NoCredits, OlssigoError, RescanRefused, RevertRefused, ServerMismatch, ServerUnavailable
from olssigo.maps import Map, MapLike, _identity
from olssigo.page_key import on_page
from olssigo.reader import newer_version, too_new
from olssigo.rescan import Outcome, RescanSpec, Ticket, key_changes, keys_kept, rescan_spec
from olssigo.wire import _BadCursor, _Coded, _NotFound

log = logging.getLogger("olssigo")


class _Rebuilds:
    """The rebuilding behind `Olssigo`: submit, poll, check, adopt and revert."""

    def __init__(self, client: Any, maps: Any) -> None:
        self._client = client
        self._wire = client._wire
        self._cache = client._cache
        self._maps = maps
        self._submitted: Dict[Optional[str], float] = {}    # map id → monotonic time it was last submitted
        # ticket id → the captured HTML, kept for the check and the adopt while the rebuild is not finished
        # (`ready` · `pending`), oldest first, at most `settings.RESCAN_SCREENS_MAX`
        self._screens: Dict[str, Any] = {}
        self._rescan_lock = threading.Lock()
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

    def rescan(self, captured: Mapping[str, Any], the_map: MapLike) -> Ticket:
        """Submit a rebuild of `the_map` from a capture (nodes, address, viewport, scroll and the structure of the page
        fetched without cookies — never the HTML or its text).

        Raises `RescanRefused` when the capture is not a 200 of the map's page, or the map was submitted moments ago.
        """
        client = self._client
        map_id, key = _identity(the_map)
        raw = the_map.raw if isinstance(the_map, Map) else the_map
        job_id = the_map.job_id if isinstance(the_map, Map) else ((raw.get("meta") or {}).get("cause")
                                                                  or {}).get("job_id")
        if not isinstance(captured, Mapping) or not isinstance(captured.get("nodes"), list):
            raise ValueError("captured must be what the capture script returned (capture_script(map))")

        def refuse(reason: str, why: str) -> None:
            client._event("rescan_skipped", map_id, (why,), data={"reason": reason})
            raise RescanRefused(why, reason)

        status = captured.get("status")
        if status is not None and status != 200:
            refuse("status", f"the captured page answered {status}, not 200")
        if not on_page(key, captured.get("url")):
            refuse("other_page", f"the captured page ({captured.get('url')}) is not this map's page ({key})")
        limit = self._node_limit(raw, ask=False)          # a model list already received — none is asked for here
        if limit is not None and len(captured["nodes"]) > limit:
            refuse("too_many_nodes", f"the captured page has {len(captured['nodes'])} nodes; the model takes {limit}")
        if captured.get("truncated") is True:     # the capture stopped at the limit — a page that large is not rebuilt
            refuse("too_many_nodes", "the captured page has more nodes than the model takes (the capture stopped at "
                                     "its limit)")
        with self._rescan_lock:
            last = self._submitted.get(map_id)
            if last is not None and monotonic() - last < settings.RESCAN_MIN_SECONDS:
                refuse("interval", f"this map was submitted {monotonic() - last:.0f}s ago")
            self._submitted[map_id] = monotonic()
        wanted_view = ((raw.get("page") or {}).get("identity") or {}).get("viewport")
        got_view = captured.get("viewport")
        if wanted_view and got_view and (wanted_view.get("width"), wanted_view.get("height")) != \
                (got_view.get("width"), got_view.get("height")):
            client._event("viewport_mismatch", map_id, (f"{got_view} is not {wanted_view}",),
                          data={"map": dict(wanted_view), "captured": dict(got_view)})
        try:
            answer = self._wire.post("/v1/sdk/rescans",
                                     _rescan_body(raw, map_id, captured, got_view or wanted_view)) or {}
        except BaseException as err:
            with self._rescan_lock:
                self._submitted.pop(map_id, None)     # not submitted, so the next try is not throttled
            self._not_submitted(err, map_id, refuse)
            raise
        page_id = ((the_map.head or {}).get("page_id") if isinstance(the_map, Map) else None)
        ticket = Ticket(id=answer["id"], map_id=map_id, job_id=job_id, page_key=key, url=captured.get("url"),
                        submitted_at=time_iso(), deduped=bool(answer.get("deduped")), page_id=page_id)
        with self._rescan_lock:
            self._screens.pop(ticket.id, None)        # a deduped ticket: its screen goes to the end
            self._screens[ticket.id] = _screen_of(captured)
            while len(self._screens) > settings.RESCAN_SCREENS_MAX:
                del self._screens[next(iter(self._screens))]
        client._event("rescan_submitted", map_id, (f"rescan {ticket.id}",), data={"ticket": ticket.to_dict()})
        return ticket

    def _not_submitted(self, err: BaseException, map_id: Optional[str], refuse: Any) -> None:
        """Turn a failed submit into `RescanRefused` or a `rescan_skipped` event."""
        if isinstance(err, _Coded) and err.code == "rescans_off":
            refuse("rescans_off", "rebuilding maps with the SDK is off for this account — turn it on in the "
                                  "console's API key page")
        if isinstance(err, _Coded) and err.code == "rescan_limit":
            refuse("limit", "the server's daily limit of rebuilds for this page")
        if isinstance(err, _Coded) and err.code == "same_page":
            refuse("same_page", "the server rebuilt this same screen lately and it was not adopted")
        if isinstance(err, _Coded) and err.code == "node_limit_exceeded":
            refuse("too_many_nodes", "the captured page has more nodes than the model takes")
        if isinstance(err, _Coded) and err.status == 426:
            refuse("sdk_too_old", "the server takes rebuilds of this map only from a newer SDK — upgrade olssigo")
        if isinstance(err, NoCredits):
            self._client._event("rescan_skipped", map_id, (str(err),), data={"reason": "no_credits"})
        elif isinstance(err, ServerUnavailable):
            self._client._event("rescan_skipped", map_id, (str(err),), data={"reason": "server"})
        elif isinstance(err, _NotFound):
            refuse("not_found", "the server has no such map any more")

    def rescan_result(self, ticket: Ticket, wait: Optional[float] = None, *, html: Any = None,
                      captured: Optional[Mapping[str, Any]] = None, auto_replace: Any = False) -> Outcome:
        """Poll a rebuild for up to `wait` seconds, check the candidate on the captured screen, and adopt it per
        `auto_replace`.

        The screen is kept from `rescan` in this process while the rebuild is not finished (at most
        `settings.RESCAN_SCREENS_MAX`, the oldest go first); elsewhere, or once it is gone, pass `captured=` or `html=`.
        Without a screen the candidate is `ready` and unchecked (`rescan_unchecked`), and never adopted by itself.
        """
        return self._finished(self._result(ticket, wait, html=html, captured=captured, auto_replace=auto_replace))

    def _finished(self, outcome: Outcome) -> Outcome:
        """Drop the kept screen of a rebuild that is over — anything but `ready` (waits for an adopt) and `pending`."""
        if outcome.status not in ("ready", "pending"):
            with self._rescan_lock:
                self._screens.pop(outcome.ticket.id, None)
        return outcome

    def _result(self, ticket: Ticket, wait: Optional[float], *, html: Any, captured: Optional[Mapping[str, Any]],
                auto_replace: Any) -> Outcome:
        client = self._client
        state = self._state(ticket, wait)
        if isinstance(state, Outcome):
            return state
        newer = self._too_new(ticket, state)
        if newer is not None:
            return newer
        if captured is not None:
            screen: Optional[Dict[str, Any]] = _screen_of(captured)
        elif html is not None:
            screen = {"html": html}
        else:
            with self._rescan_lock:
                screen = self._screens.get(ticket.id)
        base = self._candidate(ticket, state)
        candidate = base["map"]
        changes = base["key_changes"]
        if screen is None or screen.get("html") is None:
            client._event("rescan_ready", ticket.map_id, ("not checked — no captured screen in this process",),
                          data={"candidate_map_id": candidate.id, "key_changes": changes, "checked": False})
            client._event("rescan_unchecked", ticket.map_id,
                          ("not checked — pass captured= to check it, or adopt it by hand",),
                          data={"candidate_map_id": candidate.id, "checked": False, "measured": measured_of(candidate),
                                "ticket": ticket.to_dict()})
            return Outcome("ready", checked=False, **base)
        checked = self._checked(ticket, base, screen, auto_replace)
        if checked.status != "ready":
            return checked
        if auto_replace in (True, "same_keys"):
            return self._adopt(checked, screen, auto_replace=auto_replace)
        client._event("rescan_ready", ticket.map_id, ("a checked candidate — adopt it with olssigo.adopt(result)",),
                      data={"candidate_map_id": candidate.id, "key_changes": changes, "checked": True})
        return checked

    def _state(self, ticket: Ticket, wait: Optional[float]) -> Any:
        """The server's state for a finished rescan, or a `pending` · `failed` outcome."""
        client = self._client
        budget = settings.RESCAN_WAIT_SECONDS if wait is None else float(wait)
        waited = 0.0
        while True:
            try:
                state = self._wire.get(f"/v1/sdk/rescans/{urllib.parse.quote(ticket.id, safe='')}") or {}
            except _NotFound:
                client._event("rescan_failed", ticket.map_id, ("the server no longer has this rescan",),
                              data={"ticket": ticket.to_dict()})
                return Outcome("failed", ticket, reason="expired")
            if state.get("status") not in ("queued", "running") or waited >= budget:
                break
            sleep(settings.RESCAN_POLL_SECONDS)
            waited += settings.RESCAN_POLL_SECONDS
        status = state.get("status")
        if status in ("queued", "running"):
            return Outcome("pending", ticket)
        if status != "done" or not isinstance(state.get("map"), dict):
            client._event("rescan_failed", ticket.map_id, (f"the server could not rebuild the map ({status})",),
                          data={"ticket": ticket.to_dict()})
            return Outcome("failed", ticket, reason=status)
        return state

    def _too_new(self, ticket: Ticket, state: Mapping[str, Any]) -> Optional[Outcome]:
        """`rejected` (`sdk_too_old`) for a candidate newer than this SDK reads — it cannot be checked or read here;
        left on the server, not declined. None for one this SDK reads."""
        version = newer_version(state["map"])
        if version is None:
            return None
        candidate = _candidate_map(ticket, state)
        self._client._event("rescan_rejected", ticket.map_id, (too_new(version),),
                            data={"reason": "sdk_too_old", "version": version, "max": settings.MAP_VERSION_MAX,
                                  "candidate_map_id": candidate.id})
        return Outcome("rejected", ticket, map=candidate, previous_map_id=ticket.map_id, reason="sdk_too_old")

    def _candidate(self, ticket: Ticket, state: Mapping[str, Any]) -> Dict[str, Any]:
        """The outcome's parts for the candidate in a done state."""
        candidate = _candidate_map(ticket, state)
        previous = self._previous(ticket)
        changes = key_changes(previous, candidate) if previous is not None else None
        hashed = state.get("candidate_hash")
        return dict(ticket=ticket, map=candidate, previous_map_id=ticket.map_id, key_changes=changes,
                    unmatched_names=list(state.get("column_renames") or []),
                    candidate_hash=hashed if isinstance(hashed, str) else None)

    def _checked(self, ticket: Ticket, base: Dict[str, Any], screen: Mapping[str, Any],
                 auto_replace: Any = False) -> Outcome:
        """Check the candidate on the screen → `ready`, or `rejected` (and declined on the server)."""
        client = self._client
        candidate, changes = base["map"], base["key_changes"]
        ok, verdict, rows = self._check(screen["html"], candidate, ticket.url)
        if not ok:
            client._event("rescan_rejected", ticket.map_id,
                          (f"the candidate reads the screen as {verdict} ({rows} rows)",),
                          data={"reason": "check", "verdict": verdict, "rows": rows, "key_changes": changes,
                                "candidate_map_id": candidate.id})
            self._decline(ticket)
            return Outcome("rejected", reason="check", checked=True, **base)
        if auto_replace == "same_keys" and changes is not None and not keys_kept(changes):
            client._event("rescan_rejected", ticket.map_id, ("keys changed — not replaced (auto_replace='same_keys')",),
                          data={"reason": "keys_changed", "key_changes": changes, "candidate_map_id": candidate.id})
            return Outcome("rejected", reason="keys_changed", checked=True, **base)
        return Outcome("ready", checked=True, **base)

    def _decline(self, ticket: Ticket) -> None:
        """Tell the server this candidate will not be used. A failure here changes nothing for the caller."""
        try:
            self._wire.post(f"/v1/sdk/rescans/{urllib.parse.quote(ticket.id, safe='')}/decline")
        except (OlssigoError, _NotFound, _BadCursor, _Coded):
            log.info("olssigo: the server did not take the decline of rescan %s", ticket.id)

    def adopt(self, outcome: Outcome) -> Outcome:
        """Make a `ready` candidate the page's current map → `replaced`, re-checking one that changed on the server."""
        if outcome.status not in ("ready", "replaced") or outcome.map is None:
            raise ValueError(f"nothing to adopt — the outcome is {outcome.status}")
        if outcome.status == "replaced":
            return outcome
        with self._rescan_lock:
            screen = self._screens.get(outcome.ticket.id) if outcome.checked else None
        return self._finished(self._adopt(outcome, screen))

    def _adopt(self, outcome: Outcome, screen: Optional[Mapping[str, Any]] = None, *, again: bool = True,
               auto_replace: Any = False) -> Outcome:
        """POST the adopt; on 409 `candidate_changed`, check the new candidate and try once more."""
        client = self._client
        ticket = outcome.ticket
        body: Dict[str, Any] = {}
        if outcome.candidate_hash:
            body["candidate_hash"] = outcome.candidate_hash
        try:
            line = self._wire.post(f"/v1/sdk/rescans/{urllib.parse.quote(ticket.id, safe='')}/adopt", body) or {}
        except _Coded as err:
            if err.code == "rescans_off":
                raise RescanRefused("Rebuilding maps with the SDK is off for this account — turn it on in the "
                                    "console's API key page.", "rescans_off") from None
            if err.status == 426:
                raise RescanRefused("The server takes this adopt only from a newer SDK — upgrade olssigo.",
                                    "sdk_too_old") from None
            if err.code != "candidate_changed":
                raise
            return self._changed(outcome, screen, again, auto_replace)
        # Re-read the server's file: a candidate rebuilt under the same id must not stay cached with its old body. The
        # adopted map is the checked candidate, so that is what is kept when the file cannot be read back.
        stored = self._maps.fetch(line) if line.get("map") else None
        if stored is None:
            stored = json.loads(json.dumps(outcome.map.raw))
            self._cache.put_body(outcome.map.id, stored)
        if line.get("map"):
            self._maps.remember(line)                 # the next read uses the new map without maps()
        adopted = Map(stored, line if line.get("map") else outcome.map.head)
        client._event("map_replaced", ticket.map_id, (f"{ticket.map_id} -> {adopted.id}",),
                      data={"previous_map_id": ticket.map_id, "map_id": adopted.id, "key_changes": outcome.key_changes,
                            "unmatched_names": outcome.unmatched_names})
        return Outcome("replaced", ticket, map=adopted, previous_map_id=ticket.map_id, key_changes=outcome.key_changes,
                       checked=outcome.checked, unmatched_names=outcome.unmatched_names,
                       candidate_hash=outcome.candidate_hash)

    def _changed(self, outcome: Outcome, screen: Optional[Mapping[str, Any]], again: bool,
                 auto_replace: Any = False) -> Outcome:
        """Handle 409 `candidate_changed`: the previous map was edited between the check and the adopt."""
        client = self._client
        ticket = outcome.ticket

        def rejected(why: str) -> Outcome:
            client._event("rescan_rejected", ticket.map_id, (why,),
                          data={"reason": "candidate_changed", "key_changes": outcome.key_changes,
                                "candidate_map_id": outcome.map.id if outcome.map is not None else None})
            return Outcome("rejected", ticket, map=outcome.map, previous_map_id=ticket.map_id,
                           key_changes=outcome.key_changes, reason="candidate_changed", checked=outcome.checked,
                           unmatched_names=outcome.unmatched_names, candidate_hash=outcome.candidate_hash)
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
            fresh = self._checked(ticket, base, screen, auto_replace)
            if fresh.status != "ready":
                return fresh
        else:
            fresh = Outcome("ready", checked=False, **base)
        return self._adopt(fresh, screen, again=False, auto_replace=auto_replace)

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
            result = reader.read(screen, candidate.raw, url or candidate.page.url or "", rendered=True, check=False,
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
                                    "console's API key page.", "rescans_off") from None
            if err.status == 426:
                raise RevertRefused("The server takes this revert only from a newer SDK — upgrade olssigo.",
                                    "sdk_too_old") from None
            raise
        except _NotFound:
            raise RevertRefused("The server has no such map (another account's, deleted, or never there).",
                                "not_found") from None
        back = self._maps.current(line) if line.get("map") else None
        if line.get("map"):
            self._maps.remember(line)                 # the next read uses the previous map again without maps()
        self._client._event("map_reverted", map_id, (f"{map_id} reverted",),
                            data={"reverted_map_id": map_id, "map_id": back.id if back else None})
        if back is None:
            raise RevertRefused("The page has no map left after reverting.", "no_map")
        return back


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


def _material_of(captured: Mapping[str, Any]) -> Dict[str, Any]:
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
                 viewport: Any) -> Dict[str, Any]:
    """The rebuild request: nodes, the address without its query, viewport, scroll and the material the server measures
    the candidate from — never the HTML."""
    body: Dict[str, Any] = {"map_id": map_id, "url": _path_only(captured.get("url")), "nodes": captured["nodes"],
                            "hidden_nodes": captured.get("hidden_nodes") or [],
                            "viewport": viewport, "scroll": captured.get("scroll") or {"x": 0, "y": 0},
                            "material": _material_of(captured)}
    model = ((raw.get("meta") or {}).get("made_by") or {}).get("model")
    if model:
        body["model"] = model
    return body
