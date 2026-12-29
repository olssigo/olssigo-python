"""`Olssigo` — the connection to the service, and the only part of the SDK that talks to the server.

`group()` · `pages()` load the page list and map files into the cache and give a `PageSet`; its pages read what you
fetched without the server. Only loading, `pages.missing()`, `pages.build()`, `reading.rebuild()`, `result.adopt()` and
`page.revert()` send requests. The HTML you read is never sent.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import hashlib
import json
import logging
import os
import pickle
import re
import threading
from datetime import datetime, timedelta
from typing import (Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Tuple, TypeVar, Union,
                    cast)
import urllib.parse

from olssigo import settings
from olssigo.building import _Builds, said
from olssigo.cache import DiskCache
from olssigo.clock import parse_utc, utc_now, utc_text
from olssigo.constants import Adopt, BuildStatus, MapRole, RebuildReason, RebuildStatus, Verdict
from olssigo.errors import NoCredits, RevertRefused, ServerUnavailable
from olssigo.events import Event
from olssigo.moved import METHODS, arguments_moved, method_gone
from olssigo.maps import Map, MapLike, _home, _identity, _keep_rebuild, _Maps
from olssigo.page_key import page_params
from olssigo.pages import Page, PageSet, _rules
from olssigo.reader import newer_version, only_units, too_new, unit_keys, without_pagination
from olssigo.rebuilding import Refused, _Rebuilds
from olssigo.rescan import KeepCore
from olssigo.results import (BuildResult, LastRebuild, Reading, RebuildResult, RebuildSkip, no_map, reading_of,
                             reason_of, rebuilt)
from olssigo.rules import Rules, switch_fields
from olssigo.spares import choose_spare
from olssigo.store import _Cache
from olssigo.wire import Transport, _Answer, _Wire, urllib_transport

__all__ = ["Olssigo", "Transport"]

log = logging.getLogger("olssigo")

_UNSET = object()

_F = TypeVar("_F", bound=Callable[..., Any])

#: Verdicts about the whole page — nothing to rebuild from (`RebuildReason.BLOCKED`).
_NOT_FROM = (Verdict.BLOCKED, Verdict.GONE, Verdict.UNAVAILABLE, Verdict.MOVED, Verdict.NEEDS_BROWSER, Verdict.NO_MAP)
#: Why a rebuild was not sent, for the `rebuild_skipped` event.
_SKIP_WHY = {
    RebuildReason.OFF: "rebuilding is off — Rules(rebuild=RebuildRules(...)) turns it on",
    RebuildReason.BLOCKED: "the page reads as a block screen, gone, unavailable, moved or in need of a browser — "
                           "nothing to rebuild from",
    RebuildReason.SDK_TOO_OLD: "this page's map is newer than this SDK reads — upgrade olssigo",
    RebuildReason.NOT_BROKEN: "no unit RebuildRules.when names is broken",
    RebuildReason.INTERVAL: "this page was rebuilt within RebuildRules.every — next from {retry_at}, or pass "
                            "force=True",
    RebuildReason.ALREADY_TRIED: "every broken unit was tried lately by a rebuild that could not fix it — next from "
                                 "{retry_at}, or pass force=True",
}


def _public(call: _F) -> _F:
    """A public call: an answer of the server the SDK's own code left unhandled leaves as an `olssigo.errors` error,
    never as one of the request layer's own."""
    @functools.wraps(call)
    def guarded(*args: Any, **kwargs: Any) -> Any:
        try:
            return call(*args, **kwargs)
        except _Answer as err:
            raise err.public() from None
    return cast(_F, guarded)

#: The user name and password of an address — never in a log line.
_USERINFO = re.compile(r"//[^/?#]*@")
# an event's level (`settings.EVENT_LEVELS`) → logging level
_LEVELS = {"info": logging.INFO, "warning": logging.WARNING, "error": logging.ERROR}


def _page_of(page: Any) -> Tuple[Optional[str], Optional[str]]:
    """(Page ID, name) of a map or a page-list line; (None, None) for a map file."""
    line = page.head if isinstance(page, Map) else page
    if not isinstance(line, Mapping):
        return None, None
    return line.get("page_id"), line.get("alias")


def _store(cache: Any) -> Any:
    """Validate `cache=`: None (the default folder), a folder (text or `os.PathLike`), or a store with `get` · `put` ·
    `delete`."""
    if cache is None:
        return DiskCache(os.path.expanduser(settings.CACHE_DIR))
    if isinstance(cache, (str, os.PathLike)):
        return DiskCache(os.path.expanduser(os.fspath(cache)))
    missing = [m for m in ("get", "put", "delete") if not callable(getattr(cache, m, None))]
    if missing:
        raise TypeError(f"cache is a folder or a store with get(name) · put(name, value) · delete(name) — "
                        f"{type(cache).__name__} has no {missing[0]}")
    return cache


def _raw(the_map: Any) -> Mapping[str, Any]:
    return the_map.raw if isinstance(the_map, Map) else the_map


def _adopt_word(rules: Rules) -> Any:
    """`RebuildRules.adopt` as the rebuilding code takes it: False, True or `KeepCore` (equal to "if_core_kept")."""
    adopt = rules.rebuild.adopt if rules.rebuild else Adopt.NEVER
    if adopt is Adopt.ALWAYS:
        return True
    if adopt is Adopt.IF_CORE_KEPT:
        spec = rules.core_spec
        return KeepCore(spec.fields if spec else ())
    return False


class Olssigo:
    """The connection to Olssigo: your API key and where maps are cached. Load pages with `group()` or
    `pages()` — each gives a `PageSet` read by the `Rules` you give it.

    Args:
        api_key: Your API key (required; never read from the environment).
        base_url: Another server, e.g. a local stack. Use `https://` — an `http://` one beyond this machine logs a
            warning.
        cache: Where map files are kept — a folder (default `~/.olssigo`), `MemoryCache()` for nothing on disk, or
            your own store with `get` · `put` · `delete`. Processes sharing a folder share the maps.
        transport: Your HTTP client (a function — see `olssigo.wire.Transport`).
        timeout: Seconds per request to the server.

    Safe to share between threads, and to pass to another process (pickled: settings, the cache and the loaded page
    list go; locks and request pacing are made anew there)."""

    @arguments_moved
    def __init__(self, api_key: str, *, base_url: Optional[str] = None, cache: Any = None,
                 transport: Optional[Transport] = None, timeout: Optional[float] = None) -> None:
        if api_key is None or api_key == "":
            raise ValueError("api_key is required — make one in the console's API key page")
        if not isinstance(api_key, str):
            raise TypeError(f"api_key is a string, not {type(api_key).__name__}")
        url = (base_url or settings.API_URL).rstrip("/")
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise ValueError(f"base_url must be an http(s) URL, not {url!r}")
        cache = _store(cache)
        self.base_url = url
        if parts.scheme == "http" and not settings.LOCAL_HOSTS.fullmatch(parts.hostname or ""):
            self._warning("base_url uses http:// — your API key is sent unencrypted. Use https://.")
        account = hashlib.sha256(f"{url}\n{api_key}".encode("utf-8")).hexdigest()[:20]
        self._wire = _Wire(url, api_key, transport or urllib_transport,
                           timeout=None if timeout is None else float(timeout))
        self._cache = _Cache(cache, account, self._warning)
        # page key → the spare map id that fit last; a read tries it first
        self._fits: Dict[str, str] = {}
        self._fits_lock = threading.Lock()
        # per thread: the current call's gathered events and its page
        self._calls = threading.local()
        self._maps = _Maps(self)
        self._rebuilds = _Rebuilds(self, self._maps)
        self._builds = _Builds(self._wire, self._rebuilds, self._warning)
        self._given = dict(base_url=url, cache=cache, transport=transport, timeout=timeout)

    def __getstate__(self) -> Dict[str, Any]:
        """What another process needs: the settings, the cache and the loaded page list — locks, per-thread state and
        request pacing are made anew there."""
        given = dict(self._given, cache=self._cache.store)
        for name in ("transport", "cache"):
            try:
                pickle.dumps(given[name])
            except Exception:  # noqa: BLE001 — any reason it cannot be pickled
                raise TypeError(f"this Olssigo cannot be passed to another process: its {name} "
                                f"({type(given[name]).__name__}) cannot be pickled — make one Olssigo in each "
                                "process, or give one that can be pickled") from None
        kit = self._maps._kit
        return {"api_key": self._wire.api_key, "given": given, "state": kit.state if kit is not None else None}

    def __setstate__(self, state: Dict[str, Any]) -> None:
        self.__init__(state["api_key"], **state["given"])  # type: ignore[misc]
        if state.get("state") is not None:
            self._maps._swap(state["state"])

    @property
    def cache(self) -> Any:
        """Where maps are kept — a `MemoryCache` when the folder could not be written."""
        return self._cache.store

    def __getattr__(self, name: str) -> Any:
        if name in METHODS:
            raise method_gone(name)
        raise AttributeError(f"'Olssigo' object has no attribute {name!r}")

    def __repr__(self) -> str:
        return f"Olssigo(base_url={self.base_url!r})"

    @_public
    def group(self, group: str, *, rules: Optional[Rules] = None) -> PageSet:
        """Load a group's pages (and its subgroups') with their maps, read by `rules`, and return them as a `PageSet`.

        `group` is a group ID from the console (the extension's group menu · Copy group ID), a group name (when one
        group alone has it, case aside — names can repeat and be renamed, so code that keeps running is better off with
        the ID), or `"default"` (the pages not put in a group). An unknown group, or a name several groups have, is a
        `ValueError`. Map files are downloaded only when not cached yet; with no answer from the server the cached ones
        are used (`cached_maps`)."""
        return PageSet(self, _group_target(group), _rules(rules))

    @_public
    def pages(self, page_ids: Sequence[str], *, rules: Optional[Rules] = None) -> PageSet:
        """Load some pages by Page ID (`pg_…`), read by `rules` — for a few; many are better put in a group."""
        return PageSet(self, _pages_target(page_ids), _rules(rules))

    # ── for PageSet · Page · Reading · RebuildResult ────────────────────────────────────────────────────────────────
    @_public
    def _load(self, target: Tuple[str, Any], now: bool = False) -> Tuple[List[Dict[str, Any]], List[Event]]:
        with self._call() as events:
            lines = [_line_of(line, home) for line, home in self._maps.lines(target, now=now)]
        return lines, list(events)

    def _page_params(self, page: Page) -> List[str]:
        """The query names that hold the page number in the page's map — its saved address leaves them out."""
        line = self._maps.line_of_page(page.id) if page.id else None
        the_map = self._maps.map_of_line(line) if line is not None else None
        lists = (the_map.raw.get("extract") or {}).get("lists") or [] if the_map is not None else []
        return [name for lst in lists for pager in lst.get("paginations") or []
                for name in page_params((pager.get("url_pattern") or {}).get("template"))]

    @_public
    def _build_script(self) -> str:
        return self._builds.capture_script()

    @_public
    def _build(self, captured: Mapping[str, Any], url: str, group: str, exists: bool, force: bool) -> BuildResult:
        with self._call() as events:
            result = self._builds.build(captured, url, group, exists=exists, force=force)
            self._event("build", None, (said(result.to_dict()),), data=result.to_dict())
        return dataclasses.replace(result, events=tuple(events))

    @_public
    def _builds_sent(self, group: str) -> Dict[str, Tuple[BuildStatus, Optional[int]]]:
        return self._builds.sent(group)

    def _line(self, page: Page) -> Mapping[str, Any]:
        """The page's line as loaded now — a rebuild may have given it another map."""
        found = self._maps.line_of_page(page.id) if page.id else None
        return found if found is not None else page._line

    def _map_of(self, page: Page) -> Tuple[Optional[MapLike], str]:
        line = self._maps.line_of_page(page.id) if page.id else None
        if line is None:
            return None, f"no page {page.id} is loaded"
        found, why, _ = self._of_line(line)
        return found, why

    def _current_map_id(self, page: Page) -> Optional[str]:
        line = self._maps.line_of_page(page.id) if page.id else None
        return ((line or {}).get("map") or {}).get("map_id") or page._line.get("map_id")

    def _last_rebuild(self, page: Page) -> Optional[LastRebuild]:
        return LastRebuild.of(self._maps.loaded_rebuild(page.page_key)) if page.page_key else None

    @_public
    def _hints(self, page: Page) -> Any:
        from olssigo.plan import fetch_hints_of
        with self._call():
            the_map = self._usable(self._map_of(page)[0])
            return fetch_hints_of(_raw(the_map), page.url, pagination=page.rules.pagination) if the_map else None

    @_public
    def _scan(self, page: Page) -> Any:
        from olssigo.plan import scan_of
        with self._call():
            the_map = self._usable(self._map_of(page)[0])
            if the_map is None:
                return None
            return scan_of(switch_fields(_raw(the_map), page.rules), list_headers=page.rules.list_headers,
                           pagination=page.rules.pagination)

    @_public
    def _map_copy(self, page: Page) -> Optional[Dict[str, Any]]:
        with self._call():
            found = self._map_of(page)[0]
        return json.loads(json.dumps(_raw(found))) if found is not None else None

    @_public
    def _reading(self, page: Page, html: Union[str, bytes], url: str, status: Optional[int],
                 headers: Optional[Mapping[str, str]], final_url: Optional[str], rendered: bool, page_no: int,
                 chosen: Optional[Tuple[str, ...]]) -> Reading:
        rules = page.rules
        with self._call() as events:
            the_map, why = self._map_of(page)
            read_units = list(chosen) if chosen is not None else None
            with self._call(the_map if the_map is not None else page._line):
                if the_map is None:
                    reading = no_map(url, why, page_no, page_id=page.id, page_key=page.page_key,
                                     read_units=read_units)
                else:
                    limits = rules.thresholds
                    result = self._read(html, the_map, url, rules.spares,
                                        dict(status=status, headers=headers, final_url=final_url, page_no=page_no,
                                             rendered=rendered, thresholds=limits.to_dict() if limits else None,
                                             pagination=rules.pagination, list_headers=rules.list_headers,
                                             rules=rules), chosen)
                    if result is None:                 # newer than this SDK reads, and no spare it reads
                        reading = no_map(url, too_new(newer_version(_raw(the_map))), page_no, page_id=page.id,
                                         page_key=page.page_key, read_units=read_units)
                    else:
                        reading = reading_of(result, status=status, headers=headers,
                                             page_key=_identity(the_map)[1], page_id=page.id, rendered=rendered,
                                             final_url=final_url, hints=_advice_hints(the_map, url),
                                             read_units=read_units)
            dict.__setitem__(reading, "_page", page)
            skip = self._skip(page, the_map, reading, fresh=False)
            reading["should_rebuild"], reading["rebuild_skip"] = skip is None, skip
        reading["events"] = list(events)
        return reading

    def _read(self, html: Union[str, bytes], the_map: MapLike, url: str, use_spares: bool,
              kwargs: Dict[str, Any], chosen: Optional[Tuple[str, ...]] = None) -> Any:
        """Read with the current map; on `stale`, try the spares (the last one that fit first). A current map newer
        than this SDK reads is skipped for the spares it reads — None when there are none. `chosen`: only these units
        (list keys) — of the current map, else `ValueError`; a spare without all of them is not used."""
        from olssigo import reader
        key = the_map.page.key if isinstance(the_map, Map) else _identity(the_map)[1]
        current_id = the_map.id if isinstance(the_map, Map) else _identity(the_map)[0]
        fit_key = key if chosen is None or not key else key + "\n" + "\n".join(sorted(chosen))
        paged = bool(kwargs["pagination"])

        def shaped(m: MapLike) -> MapLike:
            """The map as it is read: without its pagers, only the chosen units (`ValueError`: a unit it lacks)."""
            if not paged:
                m = self._unpaged(m)
            return m if chosen is None else self._only(m, chosen, paged)

        def usable(m: Optional[MapLike]) -> Optional[MapLike]:
            """A spare as it is read, or None when it lacks a chosen unit — nothing else is read in its place."""
            if m is None:
                return None
            try:
                return shaped(m)
            except ValueError:
                return None

        def attempt(m: MapLike, whole: MapLike) -> Tuple[Any, List[Event]]:
            """Read with `m` — `whole` cut to the chosen units (or `whole` itself)."""
            seen: List[Event] = []
            return reader.read(html, m, url, on_event=seen.append, elsewhere=others(whole),
                               **kwargs), seen

        def others(whole: MapLike) -> Optional[Callable[[], Mapping[str, Any]]]:
            """The units not chosen, for `needs_browser` only: whether the HTML came whole is a fact of the page."""
            if chosen is None:
                return None
            raw = _raw(whole)
            return lambda: only_units(raw, [k for k in unit_keys(raw) if k not in chosen])["extract"]

        def done(result: Any, seen: List[Event], map_id: Optional[str], role: str) -> Any:
            _used(result, map_id, role)
            for e in seen:
                self._emit(e)
            return result

        if isinstance(the_map, Map) and newer_version(the_map.raw) is not None:
            self._map_too_new(the_map.head or {}, newer_version(the_map.raw))
            readable: List[Dict[str, Any]] = []
            for head in the_map.spares if use_spares else []:
                spare = self._maps.spare_map(the_map, head["map_id"], head)
                cut = usable(spare) if spare is not None and newer_version(spare.raw) is None else None
                if spare is not None and cut is not None:
                    spare_result, spare_seen = attempt(cut, spare)
                    readable.append({**head, "verdict": _fit(spare_result),
                                     "_read": (spare, spare_result, spare_seen)})
            if not readable:
                return None
            picked = choose_spare(readable) or readable[0]["map_id"]
            spare, spare_result, spare_seen = next(t for t in readable if t["map_id"] == picked)["_read"]
            return self._spare_used(done, spare_result, spare_seen, the_map, spare, fit_key)
        current = shaped(the_map)                    # a unit the current map does not read: ValueError, nothing read
        remembered = self._fits.get(fit_key) if fit_key and use_spares else None
        if remembered and remembered != current_id and isinstance(the_map, Map):
            spare = self._maps.spare_map(the_map, remembered)
            cut = usable(spare)
            if spare is not None and cut is not None:
                result, seen = attempt(cut, spare)
                if _fit(result) == "ok":
                    return self._spare_used(done, result, seen, the_map, spare, fit_key)
            self._remember_fit(fit_key, None)
        result, seen = attempt(current, the_map)
        if result["page"]["verdict"] != "stale":
            if use_spares:
                self._remember_fit(fit_key, None)
            return done(result, seen, current_id, "current")
        if isinstance(the_map, Map) and use_spares:
            tried: List[Dict[str, Any]] = []
            for head in the_map.spares:
                spare = self._maps.spare_map(the_map, head["map_id"], head)
                cut = usable(spare)
                if spare is None or cut is None:
                    tried.append({**head, "verdict": None})
                    continue
                spare_result, spare_seen = attempt(cut, spare)
                tried.append({**head, "verdict": _fit(spare_result),
                              "_read": (spare, spare_result, spare_seen)})
            picked = choose_spare(tried)
            if picked is not None:
                pick = next(t for t in tried if t["map_id"] == picked)
                spare, spare_result, spare_seen = pick["_read"]
                return self._spare_used(done, spare_result, spare_seen, the_map, spare, fit_key)
        return done(result, seen, current_id, "current")

    def _unpaged(self, the_map: MapLike) -> MapLike:
        """The map without its pagers — made once per map id in the loaded snapshot (a map file never changes)."""
        if not isinstance(the_map, Map):
            return without_pagination(the_map)
        copies = self._maps.kit().unpaged
        found = copies.get(the_map.id or "")
        if found is None or found.head != the_map.head:
            found = Map(without_pagination(the_map.raw), the_map.head)
            if the_map.id:
                copies[the_map.id] = found
        return found

    def _only(self, the_map: MapLike, keys: Tuple[str, ...], paged: bool) -> MapLike:
        """The map with only the units `keys` — made once per (map id, pagers, keys) in the loaded snapshot, like
        `_unpaged`. `ValueError` when the map does not read one of them."""
        cached = isinstance(the_map, Map) and bool(the_map.id)
        slot = (the_map.id if isinstance(the_map, Map) else None, paged, tuple(sorted(keys)))
        copies = self._maps.kit().cut if cached else {}
        found = copies.get(slot)
        if found is None or found[0] != (the_map.head if isinstance(the_map, Map) else None):
            raw = _raw(the_map)
            have = unit_keys(raw)
            missing = [k for k in keys if k not in have]
            if missing:
                made: Any = missing[0]
            else:
                made = Map(only_units(raw, keys), the_map.head) if isinstance(the_map, Map) else only_units(raw, keys)
            found = (the_map.head if isinstance(the_map, Map) else None, made)
            if cached:
                copies[slot] = found
        if isinstance(found[1], str):
            raise ValueError(f"units: {found[1]!r} is not a unit this map reads — pick from page.scan.units "
                             "(a unit turned off in the extension is not there)")
        return found[1]

    def _spare_used(self, done: Callable[..., Any], result: Any, seen: List[Event], the_map: Map, spare: Map,
                    fit_key: Optional[str] = None) -> Any:
        self._remember_fit(fit_key or the_map.page.key, spare.id)
        self._event("spare_used", the_map.id, (f"read with spare {spare.id}",),
                    data={"spare_map_id": spare.id, "current_map_id": the_map.id})
        return done(result, seen, spare.id, "spare")

    def _remember_fit(self, key: Optional[str], map_id: Optional[str]) -> None:
        if not key:
            return
        with self._fits_lock:
            if map_id is None:
                self._fits.pop(key, None)
            else:
                self._fits[key] = map_id

    def _skip(self, page: Page, the_map: Optional[MapLike], reading: Reading, *, force: bool = False,
              chosen: bool = False, fresh: bool = True) -> Optional[RebuildSkip]:
        """Why a rebuild of this page would send nothing now — None: it would send (or take up the open one). Asks no
        server: the same check `rebuild()` makes before it uses the capture. `fresh=False` (a read's
        `should_rebuild`) goes by the rebuilds this process holds; `rebuild()` reads the cache folder, which other
        processes write too."""
        plan = page.rules.rebuild
        if plan is None:
            return RebuildSkip(RebuildReason.OFF)
        if isinstance(the_map, Map) and newer_version(the_map.raw) is not None:
            return RebuildSkip(RebuildReason.SDK_TOO_OLD)
        if the_map is None or reading.verdict in _NOT_FROM:
            return RebuildSkip(RebuildReason.BLOCKED)
        spare_read = reading.get("map_role") == MapRole.SPARE.value and Verdict.STALE in plan.when
        broken = [u for u in reading.units if u.verdict in plan.when]
        if not (chosen or spare_read or broken):
            return RebuildSkip(RebuildReason.NOT_BROKEN)      # before the cache folder is read — reads stay quick
        rebuilds = self._maps.last_rebuild if fresh else self._maps.loaded_rebuild
        last = rebuilds(page.page_key) if page.page_key else None
        if isinstance(last, Mapping) and isinstance(last.get("id"), str) and last.get("id") and not last.get("closed"):
            answered = parse_utc(last.get("answered_at"))
            if not force and answered is not None and plan.every_seconds is not None and plan.adopt is Adopt.NEVER:
                again_at = answered + timedelta(seconds=plan.every_seconds)
                if utc_now() < again_at:               # taken up again it gives the same candidate to adopt
                    return RebuildSkip(RebuildReason.INTERVAL, again_at)
            return None                                # the open rebuild is taken up — no credits
        if not force:
            until = self._not_before(the_map, plan.every_seconds, fresh=fresh)
            if until is not None:
                return RebuildSkip(RebuildReason.INTERVAL, until)
        if chosen or spare_read:
            return None                                # chosen units go as they are; a spare read it: the page's
                                                       # own map is the stale one
        if force:
            return None
        retry, now = plan.retry_unfixed_seconds, utc_now()
        if any(u.unfixed_since is None or (retry is not None and now >= u.unfixed_since + timedelta(seconds=retry))
               for u in broken):
            return None
        until = None if retry is None else min(cast(datetime, u.unfixed_since) + timedelta(seconds=retry)
                                               for u in broken)
        return RebuildSkip(RebuildReason.ALREADY_TRIED, until)

    @_public
    def _rebuild(self, page: Page, reading: Reading, captured: Mapping[str, Any], chosen: Optional[Tuple[str, ...]],
                 force: bool) -> RebuildResult:
        shot: Dict[str, Any] = {}
        with self._call() as events:
            the_map, _ = self._map_of(page)
            skip = self._skip(page, the_map, reading, force=force, chosen=chosen is not None)
            base: Dict[str, Any] = dict(previous_map_id=_identity(the_map)[0] if the_map is not None else None,
                                        page_id=page.id)
            if skip is not None:
                done = self._skipped(page, the_map, skip, base)
            else:
                done = self._rebuilt(page, cast(MapLike, the_map), reading, captured, chosen, force, shot, base)
        return self._finish(page, done, list(events), shot.get("captured"))

    def _skipped(self, page: Page, the_map: Optional[MapLike], skip: RebuildSkip,
                 base: Dict[str, Any]) -> RebuildResult:
        with self._call(the_map if the_map is not None else page._line):
            retry = utc_text(skip.retry_at) if skip.retry_at else "later"
            self._event("rebuild_skipped", base["previous_map_id"], (_SKIP_WHY[skip.reason].format(retry_at=retry),),
                        data={"reason": skip.reason.value,
                              "retry_at": utc_text(skip.retry_at) if skip.retry_at else None})
        return RebuildResult(RebuildStatus.SKIPPED, reason=skip.reason, retry_at=skip.retry_at, **base)

    def _rebuilt(self, page: Page, the_map: MapLike, reading: Reading, captured: Mapping[str, Any],
                 chosen: Optional[Tuple[str, ...]], force: bool, shot: Dict[str, Any],
                 base: Dict[str, Any]) -> RebuildResult:
        rules = page.rules
        plan = rules.rebuild
        assert plan is not None
        if chosen is not None:
            have = unit_keys(_raw(the_map))
            missing = [k for k in chosen if k not in have]
            if missing:
                raise ValueError(f"units: {missing[0]!r} is not a unit this map reads — pick from page.scan.units "
                                 "(a unit turned off in the extension is not there)")
        auto, budget = _adopt_word(rules), plan.wait_seconds

        def capture() -> Mapping[str, Any]:
            shot["captured"] = captured
            return captured

        with self._call(the_map):
            if not force and isinstance(the_map, Map):
                # the page's open rebuild (from any machine) first — before the interval, even with units chosen
                try:
                    taken = self._rebuilds.resume(the_map, page.url, capture, budget, adopting=auto, rules=rules)
                except Refused as err:
                    return RebuildResult(RebuildStatus.SKIPPED, reason=reason_of(err.reason), resumed=True, **base)
                if taken is not None:
                    return rebuilt(taken, resumed=True)
                skip = self._skip(page, the_map, reading, chosen=chosen is not None)   # it closed: ask again
                if skip is not None:
                    return self._skipped(page, the_map, skip, base)
            captured = capture()
            every = plan.every_seconds
            try:
                hold = None if force or every is None else (lambda: self._not_before(the_map, every))
                ticket = self._rebuilds.rescan(captured, the_map, hold=hold, retry_every=plan.retry_unfixed_seconds,
                                               force=force, chosen=chosen, rules=rules,
                                               when=tuple(v.value for v in plan.when))
            except Refused as err:
                retry_at = err.retry_at
                if err.reason == "interval" and every is not None and retry_at is None:
                    retry_at = utc_now() + timedelta(seconds=every)
                return RebuildResult(RebuildStatus.SKIPPED, reason=reason_of(err.reason), retry_at=retry_at, **base)
            except NoCredits:
                return RebuildResult(RebuildStatus.SKIPPED, reason=RebuildReason.NO_CREDITS, **base)
            except ServerUnavailable:
                return RebuildResult(RebuildStatus.SKIPPED, reason=RebuildReason.SERVER, **base)
            return rebuilt(self._rebuilds.rescan_result(ticket, budget, adopting=auto), charged=not ticket.deduped)

    def _finish(self, page: Page, done: RebuildResult, events: List[Event],
                captured: Optional[Mapping[str, Any]]) -> RebuildResult:
        """The result with its events, and the captured screen read with the map in use now."""
        screen: Mapping[str, Any] = captured if isinstance(captured, Mapping) else {}
        html = screen.get("html")
        reading = None
        if isinstance(html, (str, bytes)):
            reading = self._reading(page, html, screen.get("url") or page.url or "", screen.get("status"), None,
                                    screen.get("url"), True, 1, None)
        return dataclasses.replace(done, reading=reading, events=tuple(events), _page=page, _screen=captured)

    @_public
    def _adopt(self, page: Page, result: RebuildResult) -> RebuildResult:
        with self._call() as events, self._call(page._line):
            try:
                done = rebuilt(self._rebuilds.adopt(result._outcome))
            except Refused as err:
                done = RebuildResult(RebuildStatus.SKIPPED, reason=reason_of(err.reason),
                                     previous_map_id=result.previous_map_id, key_changes=result.key_changes,
                                     map_id=result.map_id, page_id=result.page_id)
        return self._finish(page, done, list(events), result._screen)

    def _not_before(self, the_map: MapLike, every: Optional[float], *, fresh: bool = True) -> Optional[datetime]:
        """When the page may be rebuilt again, if that is still ahead: its `last_rebuild` plus `every` seconds. None
        when the interval is off, the map has no page (a map file), the page was never rebuilt, or the time is past.
        A `last_rebuild` ahead of this machine's clock does not hold a rebuild back (the clocks differ)."""
        if every is None or not isinstance(the_map, Map):
            return None
        rebuilds = self._maps.last_rebuild if fresh else self._maps.loaded_rebuild
        last = LastRebuild.of(rebuilds((the_map.head or {}).get("page_key")))
        if last is None:
            return None
        now = utc_now()
        until = last.at + timedelta(seconds=every)
        return until if last.at <= now < until else None

    @_public
    def _capture_script(self, page: Page) -> Optional[str]:
        with self._call():
            the_map = self._usable(self._map_of(page)[0], spares=False)
            return self._rebuilds.rescan_spec(the_map, ask=False).script if the_map is not None else None

    @_public
    def _revert(self, page: Page) -> Dict[str, Any]:
        with self._call():
            the_map, why = self._map_of(page)
            if the_map is None:
                raise RevertRefused(why, "not_found")
            with self._call(the_map):
                back = self._rebuilds.revert(the_map)
        head = dict(back.head or {})
        # the line now held: this machine may have written a later `last_rebuild` than the server's answer
        head = _keep_rebuild({"last_rebuild": self._maps.last_rebuild(head.get("page_key"))}, head)
        return _line_of(dict(head, map=dict(head.get("map") or {}, map_id=back.id)),
                        _home(self._maps.kit().tree, head.get("group_id")))

    # ── shared by the parts ─────────────────────────────────────────────────────────────────────────────────────────
    def _of_line(self, line: Mapping[str, Any]) -> Tuple[Optional[MapLike], str, List[str]]:
        """The line's current map, or why there is none (its file is not loaded)."""
        found = self._maps.map_of_line(line)
        return (found, "", []) if found is not None else (None, self._not_loaded(line), [])

    def _not_loaded(self, line: Mapping[str, Any]) -> str:
        """The `map_not_loaded` event for a loaded page whose map file is not in the cache — loading asked for it and
        did not get it (`data.cause` `download_failed`); returns the reason."""
        map_id = (line.get("map") or {}).get("map_id")
        cause, why = "download_failed", "this page's map file could not be downloaded — call pages.refresh()"
        self._emit(Event("map_not_loaded", map_id, (why,), data={"group_id": line.get("group_id"), "cause": cause},
                         page_id=line.get("page_id"), alias=line.get("alias")))
        return why

    def _map_too_new(self, line: Mapping[str, Any], version: Optional[int]) -> None:
        """The `map_too_new` event for a page whose map file is newer than this SDK reads."""
        self._emit(Event("map_too_new", (line.get("map") or {}).get("map_id"), (too_new(version),),
                         data={"version": version, "max": settings.MAP_VERSION_MAX}, page_id=line.get("page_id"),
                         alias=line.get("alias")))

    def _usable(self, the_map: Optional[MapLike], *, spares: bool = True) -> Optional[MapLike]:
        """The map to work from: `the_map`, or — when it is newer than this SDK reads (`map_too_new`) — the newest
        spare this SDK reads (`spares`); None when there is none."""
        if not isinstance(the_map, Map) or newer_version(the_map.raw) is None:
            return the_map
        self._map_too_new(the_map.head or {}, newer_version(the_map.raw))
        heads = the_map.spares if spares else []
        found = (self._maps.spare_map(the_map, head["map_id"], head) for head in heads)
        return next((m for m in found if m is not None and newer_version(m.raw) is None), None)

    @contextlib.contextmanager
    def _call(self, page: Any = _UNSET) -> Iterator[List[Event]]:
        """Gather this call's events (the outermost call's list is yielded); tag them with `page` when given."""
        before = (getattr(self._calls, "events", _UNSET), getattr(self._calls, "page", _UNSET))
        if before[0] is _UNSET:
            self._calls.events = []
        if page is not _UNSET:
            self._calls.page = _page_of(page)
        try:
            yield self._calls.events
        finally:
            for name, value in zip(("events", "page"), before, strict=True):
                if value is _UNSET:
                    if hasattr(self._calls, name):
                        delattr(self._calls, name)
                else:
                    setattr(self._calls, name, value)

    def _event(self, kind: str, map_id: Optional[str], reasons: Iterable[str] = (), *, unit: Optional[str] = None,
               data: Optional[Mapping[str, Any]] = None) -> None:
        self._emit(Event(kind, map_id, tuple(reasons), unit, dict(data or {})))

    def _emit(self, event: Event) -> None:
        """Tag the event with this call's page, gather it, and write it to the `olssigo` logger at its level — what
        is shown, and where, is the app's logging setup."""
        page_id, alias = getattr(self._calls, "page", (None, None))
        if event.page_id is None and page_id is not None:
            event = dataclasses.replace(event, page_id=page_id, alias=event.alias or alias)
        gathered = getattr(self._calls, "events", None)
        if gathered is not None:
            gathered.append(event)
        level = _LEVELS[settings.EVENT_LEVELS.get(event.kind, "warning")]
        if log.isEnabledFor(level):
            who = event.alias or event.page_id or (f"map {event.map_id}" if event.map_id else None) or \
                _USERINFO.sub("//", event.data.get("url") or "") or "-"
            where = f" [{event.unit}]" if event.unit else ""
            log.log(level, "%s %s%s: %s", event.kind, who, where, "; ".join(event.reasons) or "-")

    def _warning(self, line: str) -> None:
        """Log a line about the SDK itself (not an event)."""
        log.warning(line)

    def _info(self, line: str) -> None:
        log.info(line)

    def _cached(self, map_id: Optional[str], reasons: List[str]) -> None:
        self._event("cached_maps", map_id, reasons)


def _group_target(group: Any) -> Tuple[str, Any]:
    """What `group()` loads — ("group", id or name); a `ValueError` before anything is sent."""
    if not isinstance(group, str) or not group:
        raise ValueError(f"group is a group id or name from the console or \"default\", not {group!r}")
    return ("group", group)


def _pages_target(page_ids: Any) -> Tuple[str, Any]:
    """What `pages()` loads — ("pages", Page IDs); a `ValueError` before anything is sent."""
    if isinstance(page_ids, (str, bytes, Mapping)) or not isinstance(page_ids, Iterable):
        raise ValueError(f"page_ids is a list of Page IDs (pg_…), not {page_ids!r}")
    ids = list(page_ids)
    if not ids:
        raise ValueError(f"page_ids is a list of Page IDs (pg_…), not {page_ids!r}")
    for one in ids:
        if not isinstance(one, str) or not _is_page_id(one):
            raise ValueError(f"page_ids is a list of Page IDs (pg_…), not {one!r}")
    return ("pages", tuple(dict.fromkeys(ids)))


def _is_page_id(text: str) -> bool:
    """Match the whole Page ID shape, since an alias may start with `pg_` too."""
    return bool(settings.PAGE_ID.fullmatch(text))


def _page_id(the_map: Optional[MapLike]) -> Optional[str]:
    return (the_map.head or {}).get("page_id") if isinstance(the_map, Map) else None


def _advice_hints(the_map: MapLike, url: Optional[str]) -> Dict[str, Any]:
    """The map's fetch hints `try_browser` · the problem texts use — the page's, whichever of its maps read the HTML."""
    from olssigo.plan import fetch_hints_of
    hinted = fetch_hints_of(_raw(the_map), url)
    return {"viewport": hinted.viewport, "locale": hinted.locale, "wait_for": hinted.wait_for, "delay": hinted.delay,
            "proxy": hinted.proxy, "sign_in": hinted.sign_in, "antibot": list(hinted.antibot)}


def _line_of(line: Mapping[str, Any], group: Optional[str]) -> Dict[str, Any]:
    head = line.get("map") or {}
    return {"url": line.get("url"), "page_id": line.get("page_id"), "page_key": line.get("page_key"),
            "map_id": head.get("map_id"),
            "job_id": head.get("job_id"), "alias": line.get("alias"), "extracted_at": head.get("extracted_at"),
            "group": group, "last_rebuild": LastRebuild.of(line.get("last_rebuild"))}


def _fit(result: Mapping[str, Any]) -> str:
    """How well a map fits the page, for choosing among the page's maps — a unit no rebuild could fix does not count
    against it (the reading's verdict still says it is missing)."""
    return cast(str, result["_fit"])


def _used(result: Any, map_id: Optional[str], role: str) -> Any:
    """Add `map_used` to a read result, leaving its own fields as they are."""
    from olssigo.reader import Node
    dict.__setitem__(result, "map_used", Node({"map_id": map_id, "role": role}))
    return result
