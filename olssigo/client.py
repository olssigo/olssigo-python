"""`Olssigo` — the client you put in your scraper, and the only part of the SDK that talks to the server.

`maps()` loads the page list and map files into the cache; `read` · `fetch_plan` · `schema` · `map` · `spare_maps` ·
`options` · `capture_script` then work from it without the server. Only `maps()` and the rebuild calls (`rebuild` ·
`rebuild_result` · `adopt` · `revert`) send requests. The HTML you read is never sent.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import hashlib
import inspect
import json
import logging
import os
import pickle
import threading
from datetime import datetime, timedelta
from typing import (Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple, TypeVar,
                    Union, cast)
import urllib.parse

from olssigo import settings
from olssigo.cache import DiskCache
from olssigo.clock import utc_now, utc_text
from olssigo.constants import AutoReplace, LogLevel, Verdict
from olssigo.errors import NoCredits, NoMap, ReadError, RescanRefused, RevertRefused, ServerUnavailable
from olssigo.events import Event
from olssigo.maps import Map, MapLike, _home, _identity, _keep_rebuild, _Maps
from olssigo.options import PageOptions
from olssigo.reader import Document, _node, newer_version, only_units, too_new, unit_keys, without_pagination
from olssigo.rebuilding import _Rebuilds
from olssigo.results import NOT_OK, LastRebuild, Page, Rebuild, no_map, page_of, rebuilt
from olssigo.rescan import Ticket
from olssigo.spares import choose_spare
from olssigo.plan import FetchPlan, Schema
from olssigo.store import _Cache
from olssigo.thresholds import Thresholds, thresholds_of
from olssigo.wire import Transport, _Answer, _Wire, urllib_transport

__all__ = ["Olssigo", "Transport"]

log = logging.getLogger("olssigo")

_UNSET = object()

_F = TypeVar("_F", bound=Callable[..., Any])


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

# log level name → logging level, and its rank (`log_level` keeps the lines at or above it)
_LEVELS = {"info": logging.INFO, "warning": logging.WARNING, "error": logging.ERROR}
_RANK = {"info": 0, "warning": 1, "error": 2}
_handler_lock = threading.Lock()


def _log_level(value: Any) -> LogLevel:
    try:
        return LogLevel(value.value if isinstance(value, LogLevel) else value)
    except ValueError:
        raise ValueError(f"log_level is one of {', '.join(repr(level.value) for level in LogLevel)}, "
                         f"not {value!r}") from None


def _say(level: int, line: str) -> None:
    """Log one line; add a stderr handler only when the app has set up no logging of its own."""
    if not log.hasHandlers():
        with _handler_lock:
            if not log.hasHandlers():
                handler = logging.StreamHandler()
                handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
                log.addHandler(handler)
                if log.level == logging.NOTSET:
                    log.setLevel(logging.INFO)          # log_level already filtered the lines
    log.log(level, line)


def _page_of(page: Any) -> Tuple[Optional[str], Optional[str]]:
    """(Page ID, alias) of a map or a page-list line; (None, None) for a map file."""
    line = page.head if isinstance(page, Map) else page
    if not isinstance(line, Mapping):
        return None, None
    return line.get("page_id"), line.get("alias")
_ASYNC = ("rebuild runs the capture script with a sync Playwright page or a Selenium driver — for an async page or "
          "another browser, run olssigo.capture_script(map) there and pass what it returns to rebuild()")


def _verdicts(words: Any) -> Tuple[Verdict, ...]:
    """Validate `raise_on`: not-ok verdicts as `Verdict` constants or their text."""
    if isinstance(words, str):
        words = (words,)
    given = tuple(words or ())
    wrong = [w for w in given if not isinstance(w, str) or w not in NOT_OK]
    if wrong:
        raise ValueError(f"raise_on takes {', '.join(NOT_OK)} — not {', '.join(map(repr, wrong))}")
    return tuple(Verdict(w) for w in given)


def _auto(value: Any) -> AutoReplace:
    """Validate `auto_replace`: an `AutoReplace` constant, its text, or a bool."""
    if value is True:
        return AutoReplace.ALWAYS
    if value is False:
        return AutoReplace.NEVER
    if isinstance(value, str):
        try:
            return AutoReplace(value)
        except ValueError:
            pass
    raise ValueError(f"auto_replace is one of {', '.join(a.value for a in AutoReplace)} (or False · True), "
                     f"not {value!r}")


def _internal(auto: AutoReplace) -> Any:
    """The form the rebuilding code takes: False, True or "same_keys"."""
    return {AutoReplace.NEVER: False, AutoReplace.ALWAYS: True, AutoReplace.SAME_KEYS: "same_keys"}[auto]


def _flag(value: Any, name: str) -> bool:
    """Validate an on/off setting: True or False only."""
    if not isinstance(value, bool):
        raise TypeError(f"{name} is True or False, not {value!r}")
    return value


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


def _server_side(given: Any, call: str) -> None:
    """A map file (dict) cannot name a page on the server."""
    if isinstance(given, Mapping) and not given.get("page_id") and ("meta" in given or "extract" in given):
        raise ValueError(f"{call}() needs a page the server knows — a line of maps(), a Page ID, an alias, a map id "
                         "or an address, not a map file")


def _raw(the_map: Any) -> Mapping[str, Any]:
    return the_map.raw if isinstance(the_map, Map) else the_map


def _wait(value: Any) -> float:
    seconds = float(value)
    if seconds < 0:
        raise ValueError(f"wait is seconds (0 or more), not {value!r}")
    return seconds


def _rebuild_every(value: Any, name: str = "rebuild_every") -> Optional[float]:
    """Validate `rebuild_every` (or `retry_unrepaired_every` — `name`): a `timedelta` or seconds (0 or more); None
    turns it off."""
    if value is None:
        return None
    if isinstance(value, timedelta):
        seconds = value.total_seconds()
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
    else:
        raise TypeError(f"{name} is a timedelta or seconds (or None for off), not {type(value).__name__}")
    if seconds < 0:
        raise ValueError(f"{name} is 0 or more, not {value!r}")
    return seconds


def _retry_unrepaired_every(value: Any) -> Optional[float]:
    return _rebuild_every(value, "retry_unrepaired_every")


class Olssigo:
    """The Olssigo client: `read` what you fetched, `fetch_plan` · `schema` before you fetch, `rebuild` a map that
    stopped fitting. A page is given the same way everywhere (`map`): a line of `maps()`, a Page ID, an alias, a map id,
    an address, or a map file (dict — for the calls that need no server). All but a map file are found among the maps
    `maps()` loaded.

    Args:
        api_key: Your API key (required; never read from the environment).
        base_url: Another server, e.g. a local stack. Use `https://` — an `http://` one beyond this machine or a
            local network sends the key unencrypted and logs a warning.
        cache: Where maps are kept — `~/.olssigo` by default, a folder (text or `os.PathLike`), `MemoryCache()` for
            nothing on disk, or any object with `get` · `put` · `delete` holding JSON values.
        transport: Your HTTP function, `(method, url, headers, body, timeout) -> (status, headers, body)`.
        timeout: Seconds to wait for one answer from the server.
        log_level: Which events are logged on the `olssigo` logger (default `WARNING`). Every call also returns
            its events (`page.events` · `result.events` · `maps().events`).
        raise_on: Verdicts to raise as exceptions, e.g. `("stale", "gone")`.
        spares: Read with the page's spare maps when the current one no longer fits.
        pagination: Read the map's pagers — False when the map caught a wrong one (no `next_page`, no "pager gone").
        list_headers: Give the list headers in the result — False leaves them out (the verdict and the rows stay).
        thresholds: The verdict's thresholds, `Thresholds(...)` (the shared rule table's by default).
        auto_replace: Adopt a rebuilt map that passed the check — False (you adopt), True, or `"same_keys"`
            (only when every key carries over).
        wait: Seconds `rebuild` waits for the server; 0 submits and returns `pending`.
        rebuild_every: The least time between two rebuilds of one page — a `timedelta` or seconds; a day by default,
            None for off. Counted from the page's `last_rebuild`, which every machine gets with `maps()`; a rebuild
            within it is `skipped` (`interval`) with no request. `rebuild(force=True)` passes it.
        retry_unrepaired_every: How long before `rebuild` tries again units a rebuild could not fix
            (`unrepaired_at`) — a `timedelta` or seconds; thirty days by default, None to try them only with
            `force=True`. A page whose only units that do not read are such units is `skipped` (`already_tried`)
            with no request.
        pages: `PageOptions` for single pages. A call's argument wins, then the page's `PageOptions`, then the
            defaults given here.

    Creating one makes no request. One instance may be shared by many threads, and passed to other processes
    (pickled with what it has loaded).
    """

    def __init__(self, api_key: str, *, base_url: Optional[str] = None,
                 cache: Any = None, transport: Optional[Transport] = None,
                 timeout: Optional[float] = None, log_level: Any = settings.LOG_LEVEL,
                 raise_on: Iterable[str] = settings.RAISE_ON, spares: bool = settings.SPARES,
                 pagination: bool = settings.PAGINATION, list_headers: bool = settings.LIST_HEADERS,
                 thresholds: Optional[Thresholds] = None, auto_replace: Any = settings.AUTO_REPLACE,
                 wait: float = settings.RESCAN_WAIT_SECONDS,
                 rebuild_every: Any = timedelta(seconds=settings.REBUILD_EVERY_SECONDS),
                 retry_unrepaired_every: Any = timedelta(seconds=settings.RETRY_UNREPAIRED_EVERY_SECONDS),
                 pages: Iterable[PageOptions] = ()) -> None:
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
        self.log_level = _log_level(log_level)
        if parts.scheme == "http" and not settings.LOCAL_HOSTS.fullmatch(parts.hostname or ""):
            self._warning("olssigo: base_url uses http:// — your API key is sent unencrypted. Use https://.")
        self.raise_on = _verdicts(raise_on)
        self.spares = _flag(spares, "spares")
        self.pagination = _flag(pagination, "pagination")
        self.list_headers = _flag(list_headers, "list_headers")
        self.thresholds = thresholds_of(thresholds)
        self.auto_replace = _auto(auto_replace)
        self.wait = _wait(wait)
        self.rebuild_every = _rebuild_every(rebuild_every)
        self.retry_unrepaired_every = _retry_unrepaired_every(retry_unrepaired_every)
        self.pages = _page_options(pages)
        self._unmatched: Set[int] = set()          # PageOptions already warned about
        account = hashlib.sha256(f"{url}\n{api_key}".encode("utf-8")).hexdigest()[:20]
        self._wire = _Wire(url, api_key, transport or urllib_transport,
                           timeout=None if timeout is None else float(timeout))
        self._cache = _Cache(cache, account, self._warning)
        # page key → the spare map id that fit last; `read` tries it first
        self._fits: Dict[str, str] = {}
        self._fits_lock = threading.Lock()
        # per thread: the current call's gathered events and its page
        self._calls = threading.local()
        self._maps = _Maps(self)
        self._rebuilds = _Rebuilds(self, self._maps)
        self._given = dict(base_url=url, cache=cache, transport=transport, timeout=timeout, log_level=log_level,
                           raise_on=raise_on, spares=spares, pagination=pagination, list_headers=list_headers,
                           thresholds=thresholds, auto_replace=auto_replace,
                           wait=wait, rebuild_every=rebuild_every, retry_unrepaired_every=retry_unrepaired_every,
                           pages=pages)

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

    def __repr__(self) -> str:
        return f"Olssigo(base_url={self.base_url!r}, cache={self.cache!r})"

    # ── reading ─────────────────────────────────────────────────────────────────────────────────────────────────────
    @_public
    def read(self, html: Union[str, bytes], url: Optional[str] = None, *, status: Optional[int] = None,
             headers: Optional[Mapping[str, str]] = None, final_url: Optional[str] = None, rendered: bool = False,
             page_no: int = 1, map: Any = None, raise_on: Optional[Iterable[str]] = None,
             spares: Optional[bool] = None, pagination: Optional[bool] = None, list_headers: Optional[bool] = None,
             thresholds: Optional[Thresholds] = None, units: Optional[Iterable[Any]] = None) -> Page:
        """Read `html` fetched from `url` with the map for that address (or `map`) and return a `Page`.

        Args:
            html: Text, or the raw bytes (decoded by BOM, the Content-Type charset, `<meta charset>`, the map's
                charset, then UTF-8).
            status, headers: The response, when known — used for `gone` · `unavailable` · `blocked`.
            final_url: Where redirects ended; another page than the map's is `moved`. When no map covers `url`
                but one covers `final_url`, that map reads it.
            rendered: The HTML came from a browser — its size is then compared with the map's rendered page.
            page_no: Page number in a paged list; from 2 on, record counts are not compared with the scan.
            map: Read with this page's map instead of finding one among the loaded maps by `url` — a line of
                `maps()`, a Page ID, an alias, a map id, an address, or a map file (dict; no `PageOptions`). Without
                `url`, the page's address (`PageOptions.url`, else the saved one). `url` or `map` is needed.
            raise_on, spares, pagination, list_headers, thresholds: Override the defaults for this read.
            units: Read only these units — their list keys, or `SchemaUnit`s of `olssigo.schema(map).units` (or
                `UnitResult`s); the page's `PageOptions.units` when not given, else every unit. The others are not
                read: not in the verdict, the reasons, the advice, `page.units` or the rows. The map is not changed.
                A key the map does not read (a unit turned off in the extension is not one) raises `ValueError`.

        No request is sent: the map is found among the maps `maps()` loaded (in this process, else in the cache
        folder). A page not loaded is `no_map` — call `maps()` with its group or Page ID; one whose map file could
        not be downloaded has a `map_not_loaded` event. A `stale` map is retried with the page's spare maps. A page
        whose map is newer than this SDK reads is read with a spare it reads, else `no_map` (a `map_too_new` event
        either way). Page problems are the verdict, not exceptions, unless listed in `raise_on` (the exception's
        `result` is the `Page`).

        Raises:
            UnknownMapVersion (only for a map file you pass, `map=dict`), ValueError, TypeError.
        """
        if url is None and map is None:
            raise TypeError("read() needs the address (url=) or the page (map=), or both")
        raise_on = None if raise_on is None else _verdicts(raise_on)          # validate before any work
        thresholds = thresholds_of(thresholds)
        spares = None if spares is None else _flag(spares, "spares")
        pagination = None if pagination is None else _flag(pagination, "pagination")
        list_headers = None if list_headers is None else _flag(list_headers, "list_headers")
        units = _units(units)
        with self._call() as events:
            if map is None:
                the_map, why, candidates = self._lookup(cast(str, url), None)
                if the_map is None and not candidates and final_url and final_url != url:
                    the_map, _, _ = self._lookup(final_url, None)    # redirected to a page that has a map
            else:
                the_map, why, candidates = self._find(map)
            mine = self._options_of_map(the_map)
            # no address but `map` itself — only when it is one (a Page ID or alias is not)
            url = url or self._address_of(the_map, mine) or \
                (map if isinstance(map, str) and map.lower().startswith(("http://", "https://")) else None)
            raising = _pick(raise_on, mine, "raise_on", self.raise_on)
            use_spares = _pick(spares, mine, "spares", self.spares)
            limits = _pick(thresholds, mine, "thresholds", self.thresholds)
            paged = _pick(pagination, mine, "pagination", self.pagination)
            heads = _pick(list_headers, mine, "list_headers", self.list_headers)
            chosen = _pick(units, mine, "units", None)
            read_units = list(chosen) if chosen is not None else None
            with self._call(the_map):
                if the_map is None:
                    lost = [e for e in events if e.kind == "map_not_loaded"]
                    missing = "several" if len(candidates) > 1 else "not_loaded" if lost else "none"
                    result, page = None, no_map(url, why, page_no, candidates, missing=missing, read_units=read_units)
                else:
                    result = self._read(html, the_map, url or "", use_spares,
                                        dict(status=status, headers=headers, final_url=final_url, page_no=page_no,
                                             rendered=rendered, thresholds=limits.to_dict() if limits else None,
                                             pagination=paged,
                                             list_headers=heads), chosen)
                    if result is None:                 # newer than this SDK reads, and no spare it reads
                        page = no_map(url, too_new(newer_version(_raw(the_map))), page_no, missing="too_new",
                                      read_units=read_units)
                    else:
                        page = page_of(result, status=status, headers=headers, page_key=_identity(the_map)[1],
                                       page_id=_page_id(the_map), rendered=rendered, final_url=final_url,
                                       hints=_advice_hints(the_map, url), read_units=read_units)
            page["events"] = list(events)
        if page.verdict in raising:
            _raise(page, result, status=status, headers=headers, final_url=final_url)
        return page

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
            return reader.read(html, m, url, check=False, on_event=seen.append, elsewhere=others(whole),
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
            readable = []
            for head in the_map.spares if use_spares else []:
                spare = self._maps.spare_map(the_map, head["map_id"], head)
                cut = usable(spare) if spare is not None and newer_version(spare.raw) is None else None
                if spare is not None and cut is not None:
                    spare_result, spare_seen = attempt(cut, spare)
                    readable.append(dict(head, verdict=spare_result["page"]["verdict"],
                                         _read=(spare, spare_result, spare_seen)))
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
                if result["page"]["verdict"] == "ok":
                    return self._spare_used(done, result, seen, the_map, spare, fit_key)
            self._remember_fit(fit_key, None)
        result, seen = attempt(current, the_map)
        if result["page"]["verdict"] != "stale":
            if use_spares:
                self._remember_fit(fit_key, None)
            return done(result, seen, current_id, "current")
        if isinstance(the_map, Map) and use_spares:
            tried = []
            for head in the_map.spares:
                spare = self._maps.spare_map(the_map, head["map_id"], head)
                cut = usable(spare)
                if spare is None or cut is None:
                    tried.append(dict(head, verdict=None))
                    continue
                spare_result, spare_seen = attempt(cut, spare)
                tried.append(dict(head, verdict=spare_result["page"]["verdict"],
                                  _read=(spare, spare_result, spare_seen)))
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
            raise ValueError(f"units: {found[1]!r} is not a unit this map reads — pick from "
                             "olssigo.schema(map).units (a unit turned off in the extension is not there)")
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

    @_public
    def fetch_plan(self, map: Any) -> Optional[FetchPlan]:
        """How to fetch the page — the map's fetch hints: `mode` (`FetchMode.HTTP` · `BROWSER` · `UNKNOWN`), what to
        wait for in a browser, the viewport and languages, the delay between requests, robots.txt, sign-in, proxy, bot
        protection and the pager (`pages()` gives a numbered pager's addresses). None when no loaded map covers it.

        Measured once in the map maker's browser — from your address or region it may differ. The SDK never fetches
        with it. No request is sent.
        """
        from olssigo.plan import fetch_plan_of
        with self._call():
            the_map = self._usable(self._find(map)[0])
            if the_map is None:
                return None
            mine = self._options_of_map(the_map)
            return fetch_plan_of(_raw(the_map), self._address_of(the_map, mine),
                                 pagination=_pick(None, mine, "pagination", self.pagination))

    @_public
    def schema(self, map: Any) -> Optional[Schema]:
        """What reading with the page's map gives, before you read: per unit its key, kind, name, fields, the columns
        of a row of `records()` (in order), the counts at scan time and the pager. None when no loaded map covers it.
        No request is sent."""
        from olssigo.plan import schema_of
        with self._call():
            the_map = self._usable(self._find(map)[0])
            if the_map is None:
                return None
            mine = self._options_of_map(the_map)
            return schema_of(_raw(the_map), list_headers=_pick(None, mine, "list_headers", self.list_headers),
                             pagination=_pick(None, mine, "pagination", self.pagination))

    @_public
    def map(self, map: Any) -> Optional[Dict[str, Any]]:
        """A copy of the page's current map file (JSON), or None when there is no such map. Several maps on an
        address's path is a `ValueError`. No request is sent."""
        with self._call():
            found = self._one(map)
        return json.loads(json.dumps(_raw(found))) if found is not None else None

    @_public
    def spare_maps(self, map: Any) -> List[Dict[str, Any]]:
        """Copies of the page's spare map files (its other extractions), newest first — what `maps()` loaded. Empty
        when there are none. No request is sent."""
        with self._call():
            found = self._one(map)
            if not isinstance(found, Map):
                return []
            spares = [self._maps.spare_map(found, head["map_id"], head) for head in found.spares]
        return [json.loads(json.dumps(s.raw)) for s in spares if s is not None]

    @_public
    def maps(self, *, group: Optional[str] = None, page_ids: Optional[Sequence[str]] = None) -> "MapList":
        """Load the maps of one group or of some pages from the server and return them as a `MapList` of `MapLine`.

        Give one of the two: `group` — a group id from the console (the extension's group menu · Copy group ID), a
        group name, or `"default"` — loads that group and its subgroups; `page_ids` — a list of Page IDs — loads those
        pages. Nothing else is loaded: reads find a map only among what was loaded, and a process may load several
        targets. A name works when one group alone has it (case is not told apart); names can repeat under different
        groups and can be renamed, so code that keeps running is better off with the id, which never changes.

        Each line has `page_id` · `url` · `alias` · `page_key` · `map_id` · `job_id` · `extracted_at` · `group` ·
        `options`. `url` is the page's `PageOptions.url` when given, else its saved address.

        Map files (current and spare) are downloaded only when not cached yet. Calling `maps()` again asks the server
        what changed, once the interval it gives has passed (kept in the cache folder, so other processes sharing it
        wait too) — one request for every target loaded; within it, nothing is sent but the missing map files. A page
        whose current map changed gets a `map_refreshed` event in `.events`. An unknown group, or a name more than one
        group has, is a `ValueError`. With no answer from the server, or when it asks to wait, the maps already loaded
        are used (`cached_maps` · `throttled`).
        """
        target = _target(group, page_ids)
        with self._call() as events:
            lines = self._maps.lines(target)
            out = MapList()
            for line, home in lines:
                mine = self._options_of_line(line) or PageOptions(line.get("page_id") or line.get("page_key") or "?")
                plain = _line_of(line, home)
                if mine.url:
                    plain["url"] = mine.url
                out.append(MapLine.of(plain, mine))
        out.events = list(events)
        return out

    @_public
    def options(self, map: Any) -> PageOptions:
        """A page's `PageOptions`; one with every value `None` when you gave none.

        `map` is a line of `maps()`, a Page ID, an alias, a map id, or an address (several maps on its path is a
        `ValueError`).
        """
        page = map
        if isinstance(page, MapLine):
            return page.options
        with self._call():
            if isinstance(page, str) and page.lower().startswith(("http://", "https://")):
                found, candidates, missing = self._maps.locate(page)
                if found is None and len(candidates) > 1:
                    raise ValueError(f"several maps on this path ({', '.join(candidates)}) — give the page's Page ID "
                                     "or alias")
                if found is None and missing is None:
                    raise ValueError(f"no map for {page}")
                line: Optional[Mapping[str, Any]] = found.head if found is not None else missing
            elif isinstance(page, Mapping) and page.get("page_id"):
                line = page
            elif isinstance(page, str) and page:
                line = self._maps.line_of_page(page) if _is_page_id(page) else None
                if line is None and not _is_page_id(page):
                    lines = self._maps.lines_with_alias(page)
                    if len(lines) > 1:
                        raise ValueError(_several_aliased(page, lines))
                    line = lines[0] if lines else self._maps.by_id(page)
                if line is None:                      # a page not scanned yet
                    return next((p for p in self.pages if p.page == page), None) or PageOptions(page)
            else:
                raise TypeError("options() takes a line of maps(), a Page ID, an alias, a map id or an address")
            return self._options_of_line(line) or PageOptions((line or {}).get("page_id") or "?")

    # ── rebuilding a map ────────────────────────────────────────────────────────────────────────────────────────────
    @_public
    def rebuild(self, browser: Any, *, map: Any = None, url: Optional[str] = None, wait: Optional[float] = None,
                auto_replace: Any = None, force: bool = False, units: Optional[Iterable[Any]] = None) -> Rebuild:
        """Rebuild the map of a page that no longer fits: capture, submit, wait, check, adopt. Returns a `Rebuild`.

        `browser` is a Playwright sync page or a Selenium driver on the page, or what `capture_script(map)` returned
        in another browser. `map` names the page (else it is found among the loaded maps by the address); pass `url`
        only when the browser cannot tell it. Only the captured nodes, address, viewport and scroll are sent — never
        the HTML. A rebuild that is not submitted is `skipped` with a reason, not an exception. `wait` ·
        `auto_replace` override the defaults for this call.

        First, the page's rebuild that is still open (`m.last_rebuild.id` — submitted by any process or machine, and
        not yet adopted, declined, failed or expired) is taken up instead of a new one: one request for its state, no
        credits (`result.resumed`). Still running, it is `pending` again; done, the candidate is checked on the page
        captured now (a browser is captured only then) and adopted per `auto_replace`. So a loop that keeps no ticket
        still gets the rebuild it paid for, while the candidate lives on the server (three days). This comes before
        `rebuild_every` and `units`; only `force=True` skips it.

        A page rebuilt within `rebuild_every` (its `last_rebuild`, from any machine) is `skipped` (`interval`, with
        `retry_at`) before anything is captured or sent; `force=True` submits anyway.

        The captured page is read with the map first, and only the units that do not read it are sent to be fixed —
        the others stay as they are. Nothing is sent when every unit reads it (`not_broken` — even with `force`), when
        it is a block screen (`blocked`), or when every unit that does not read was tried within
        `retry_unrepaired_every` by a rebuild that could not fix it (`already_tried`, with `retry_at`; `force=True`
        submits anyway).

        `units` (list keys, `SchemaUnit`s or `UnitResult`s, as for `read`) chooses the units to rebuild yourself: they
        are sent as they are, even when they read the page or were tried lately — the rest stay as they are. All of
        them rebuilds the whole map. `rebuild_every` still holds, and a block screen is still not sent. A key the map
        does not read raises `ValueError`.
        """
        chosen = _units(units)                                          # validate before any work
        auto_replace = None if auto_replace is None else _auto(auto_replace)
        wait = None if wait is None else _wait(wait)
        if not isinstance(force, bool):
            raise TypeError(f"force is True or False, not {type(force).__name__}")
        _server_side(map, "rebuild")
        with self._call() as events:
            done = self._rebuild(browser, url, map, wait, auto_replace, force, chosen)
        return dataclasses.replace(done, events=tuple(events))

    def _rebuild(self, page: Any, url: Optional[str], map: Any, wait: Optional[float], auto_replace: Any,
                 force: bool, chosen: Optional[Tuple[str, ...]] = None) -> Rebuild:
        where = url or _address(page)
        if not where:
            raise ValueError("the page did not say its address — pass url=")
        the_map, why, candidates = self._lookup(where, None) if map is None else self._find(map)
        if the_map is None:
            self._event("rescan_skipped", None, (why,), data={"reason": "no_map", "candidates": candidates})
            return Rebuild("skipped", reason="no_map")
        if isinstance(the_map, Map) and newer_version(the_map.raw) is not None:
            self._map_too_new(the_map.head or {}, newer_version(the_map.raw))
            with self._call(the_map):
                self._event("rescan_skipped", the_map.id, ("this page's map is newer than this SDK reads — upgrade "
                                                           "olssigo",), data={"reason": "sdk_too_old"})
            return Rebuild("skipped", reason="sdk_too_old", previous_map_id=the_map.id, page_id=_page_id(the_map))
        if chosen is not None:
            have = unit_keys(_raw(the_map))
            missing = [k for k in chosen if k not in have]
            if missing:
                raise ValueError(f"units: {missing[0]!r} is not a unit this map reads — pick from "
                                 "olssigo.schema(map).units (a unit turned off in the extension is not there)")
        mine = self._options_of_map(the_map)
        auto = _pick(auto_replace, mine, "auto_replace", self.auto_replace)
        budget = _pick(wait, mine, "wait", self.wait)
        with self._call(the_map):
            skipped: Dict[str, Any] = dict(previous_map_id=_identity(the_map)[0], page_id=_page_id(the_map))
            if not force and isinstance(the_map, Map):
                # the page's open rebuild (from any machine) first — before the interval, even with units= chosen
                try:
                    taken = self._rebuilds.resume(
                        the_map, where, lambda: page if isinstance(page, Mapping) else self._capture(page, the_map),
                        budget, auto_replace=_internal(auto))
                except RescanRefused as err:
                    return Rebuild("skipped", reason=err.reason, resumed=True, **skipped)
                if taken is not None:
                    return dataclasses.replace(rebuilt(taken), resumed=True)
            every = _pick(None, mine, "rebuild_every", self.rebuild_every)
            retry_at = None if force else self._not_before(the_map, every)
            if retry_at is not None:
                self._event("rescan_skipped", the_map.id if isinstance(the_map, Map) else None,
                            ("this page was submitted for a rebuild within rebuild_every — next from "
                             f"{utc_text(retry_at)}, or pass force=True",),
                            data={"reason": "interval", "retry_at": utc_text(retry_at)})
                return Rebuild("skipped", reason="interval", retry_at=retry_at, **skipped)
            captured = page if isinstance(page, Mapping) else self._capture(page, the_map)
            retry = _pick(None, mine, "retry_unrepaired_every", self.retry_unrepaired_every)
            try:
                hold = None if force or every is None else (lambda: self._not_before(the_map, every))
                ticket = self._rebuilds.rescan(captured, the_map, hold=hold, retry_every=retry, force=force,
                                               chosen=chosen)
            except RescanRefused as err:
                if err.reason == "interval" and every is not None:
                    skipped["retry_at"] = utc_now() + timedelta(seconds=every)
                if err.retry_at is not None:
                    skipped["retry_at"] = err.retry_at
                return Rebuild("skipped", reason=err.reason, **skipped)
            except NoCredits:
                return Rebuild("skipped", reason="no_credits", **skipped)
            except ServerUnavailable:
                return Rebuild("skipped", reason="server", **skipped)
            return rebuilt(self._rebuilds.rescan_result(ticket, budget, auto_replace=_internal(auto)))

    def _not_before(self, the_map: MapLike, every: Optional[float]) -> Optional[datetime]:
        """When the page may be rebuilt again, if that is still ahead: its `last_rebuild` plus `every` seconds. None
        when the interval is off, the map has no page (a map file), the page was never rebuilt, or the time is past.
        A `last_rebuild` ahead of this machine's clock does not hold a rebuild back (the clocks differ)."""
        if every is None or not isinstance(the_map, Map):
            return None
        last = LastRebuild.of(self._maps.last_rebuild((the_map.head or {}).get("page_key")))
        if last is None:
            return None
        now = utc_now()
        until = last.at + timedelta(seconds=every)
        return until if last.at <= now < until else None

    def _capture(self, page: Any, the_map: MapLike) -> Mapping[str, Any]:
        """Run the capture script via Playwright `evaluate` or Selenium `execute_script`."""
        spec = self._rebuilds.rescan_spec(the_map)
        evaluate = getattr(page, "evaluate", None)
        if callable(evaluate):
            if inspect.iscoroutinefunction(evaluate):
                raise TypeError(_ASYNC)
            viewport = spec.viewport
            if viewport and callable(getattr(page, "set_viewport_size", None)) and \
                    getattr(page, "viewport_size", None) != viewport:
                page.set_viewport_size(dict(viewport))            # captured positions and sizes depend on it
            out = evaluate(spec.script)
        elif callable(getattr(page, "execute_script", None)):
            out = page.execute_script("return " + spec.script)    # WebDriver waits for the script's promise
        else:
            raise TypeError("rebuild takes a Playwright sync page, a Selenium driver, or what capture_script(map) "
                            f"returned — not {type(page).__name__}")
        if inspect.isawaitable(out):
            close = getattr(out, "close", None)
            if callable(close):
                close()
            raise TypeError(_ASYNC)
        if not isinstance(out, Mapping):
            raise ValueError("the capture script gave back nothing usable — is the browser on the page?")
        return out

    @_public
    def capture_script(self, map: Any) -> Optional[str]:
        """The capture script for the page's map, or None when no map covers it (or it is newer than this SDK
        reads — `map_too_new`). No request is sent: its node limit
        is the model's when a rebuild in this process already asked the server, else the SDK's own.

        Run it in your own browser on the page (with `fetch_plan(map).viewport` and `.locale`) and pass what it
        returns to `rebuild()`.
        """
        with self._call():
            the_map = self._usable(self._find(map)[0], spares=False)
            return self._rebuilds.rescan_spec(the_map, ask=False).script if the_map is not None else None

    @_public
    def rebuild_result(self, ticket: Any, *, wait: Optional[float] = None, captured: Any = None) -> Rebuild:
        """Ask how a `pending` rebuild went. `ticket` is `result.ticket` (JSON), possibly kept from an earlier run.

        In another process, pass `captured=` (what the capture script returned, or the rendered HTML) so the
        candidate can be checked; without it the candidate is `ready` but unchecked and never adopted by itself. The
        same when this process no longer keeps the screen (past `settings.RESCAN_SCREENS_MAX` rebuilds not finished).
        """
        if isinstance(ticket, Rebuild):
            ticket = ticket.ticket
        the_ticket = ticket if isinstance(ticket, Ticket) else Ticket.from_dict(ticket)
        html = captured if isinstance(captured, (str, bytes)) else None
        shot = captured if isinstance(captured, Mapping) else None
        with self._call() as events:
            line = self._maps.line_of_page(the_ticket.page_id) if the_ticket.page_id else None
            mine = self._options_of_line(line)
            with self._call(line or ({"page_id": the_ticket.page_id} if the_ticket.page_id else None)):
                done = rebuilt(self._rebuilds.rescan_result(
                    the_ticket, _pick(None if wait is None else _wait(wait), mine, "wait", self.wait), html=html,
                    captured=shot, auto_replace=_internal(_pick(None, mine, "auto_replace", self.auto_replace))))
        return dataclasses.replace(done, events=tuple(events))

    @_public
    def adopt(self, result: Rebuild) -> Rebuild:
        """Make a `ready` candidate the page's current map and return it as `replaced`.

        A candidate that changed on the server since its check is checked again, and is `rejected` if it fails.
        """
        outcome = getattr(result, "_outcome", None)
        if outcome is None or result.status not in ("ready", "replaced"):
            raise ValueError(f"nothing to adopt — the rebuild is {getattr(result, 'status', result)!r}")
        with self._call() as events, self._call({"page_id": result.page_id} if result.page_id else None):
            try:
                done = rebuilt(self._rebuilds.adopt(outcome))
            except RescanRefused as err:
                done = Rebuild("skipped", reason=err.reason, previous_map_id=result.previous_map_id,
                               ticket=result.ticket, key_changes=result.key_changes, map_id=result.map_id,
                               page_id=result.page_id)
        return dataclasses.replace(done, events=tuple(events))

    @_public
    def revert(self, map: Any) -> "MapLine":
        """Undo the map the SDK rebuilt for this page; the previous extraction becomes current again.

        Returns that page as a `MapLine` like `maps()` gives (with its `options`), plus the call's `events`. Raises
        `RevertRefused` (`not_sdk_map` for a map made in the browser extension · `rescans_off` · `not_found` ·
        `no_map` · `sdk_too_old`).
        """
        _server_side(map, "revert")
        with self._call() as events:
            the_map, why, _ = self._find(map)
            if the_map is None:
                raise RevertRefused(why, "no_map")
            with self._call(the_map):
                back = self._rebuilds.revert(the_map)
        head = dict(back.head or {})
        # the line `maps()` now holds: this machine may have written a later `last_rebuild` than the server's answer
        head = _keep_rebuild({"last_rebuild": self._maps.last_rebuild(head.get("page_key"))}, head)
        mine = self._options_of_line(head) or PageOptions(head.get("page_id") or head.get("page_key") or "?")
        plain = _line_of(dict(head, map=dict(head.get("map") or {}, map_id=back.id)),
                         _home(self._maps.kit().tree, head.get("group_id")))
        if mine.url:
            plain["url"] = mine.url
        line = MapLine.of(plain, mine)
        line["events"] = list(events)
        return line

    # ── shared by the parts ─────────────────────────────────────────────────────────────────────────────────────────
    def _find(self, given: Any) -> Tuple[Optional[MapLike], str, List[str]]:
        """The map of a page given as `map` — a line of `maps()`, a Page ID, an alias, a map id, an address or a map
        file: (map, why there is none, Page IDs when several fit an address — then none is chosen)."""
        if isinstance(given, str) and given.lower().startswith(("http://", "https://")):
            return self._lookup(given, None)
        if given is None:
            raise TypeError("map is a line of maps(), a Page ID, an alias, a map id, an address or a map file (dict)")
        return self._lookup("", given)

    def _one(self, given: Any) -> Optional[MapLike]:
        """`_find`, with several maps on an address's path a `ValueError`."""
        found, _, candidates = self._find(given)
        if found is None and len(candidates) > 1:
            raise ValueError(f"several maps on this path ({', '.join(candidates)}) — give the page's Page ID or alias")
        return found

    def _address_of(self, the_map: Optional[MapLike], mine: Optional[PageOptions]) -> Optional[str]:
        """Where to fetch the page: its `PageOptions.url`, else its saved address."""
        if mine is not None and mine.url:
            return mine.url
        if isinstance(the_map, Map):
            return the_map.page.url
        if isinstance(the_map, Mapping):
            return (the_map.get("page") or {}).get("url")
        return None

    def _lookup(self, url: str, given: Any) -> Tuple[Optional[MapLike], str, List[str]]:
        """(map to read `url` with, why there is none, Page IDs when several fit — then none is chosen)."""
        if given is None:
            found, candidates, missing = self._maps.locate(url)
            if found is None and len(candidates) > 1:
                return None, f"several maps on this path — pass map= ({', '.join(candidates)})", candidates
            if missing is not None:
                return None, self._not_loaded(missing), []
            return found, f"no map for {url}", []
        if isinstance(given, Map):
            return given, "", []
        if isinstance(given, Mapping):
            if "meta" in given or "extract" in given:
                return given, "", []
            # a maps() line names its page: use the page's current map, which a rebuild may have replaced
            line = self._maps.line_of_page(given.get("page_id")) if given.get("page_id") else None
            if line is not None:
                return self._of_line(line)
            if isinstance(given.get("map_id"), str):
                given = given["map_id"]
        if isinstance(given, str) and given:
            if _is_page_id(given):
                line = self._maps.line_of_page(given)
                return self._of_line(line) if line else (None, f"no page {given}", [])
            line = self._maps.by_id(given)
            if line is not None:
                return self._of_line(line)
            lines = self._maps.lines_with_alias(given)
            if len(lines) > 1:
                raise ValueError(_several_aliased(given, lines))
            if lines:
                return self._of_line(lines[0])
            return None, f"no map with id or alias {given}", []
        raise TypeError("map= is a line of maps(), a Page ID, a map id, an alias, or a map file (dict)")

    def _of_line(self, line: Mapping[str, Any]) -> Tuple[Optional[MapLike], str, List[str]]:
        """The line's current map, or why there is none (its file is not loaded)."""
        found = self._maps.map_of_line(line)
        return (found, "", []) if found is not None else (None, self._not_loaded(line), [])

    def _not_loaded(self, line: Mapping[str, Any]) -> str:
        """The `map_not_loaded` event for a loaded page whose map file is not in the cache — `maps()` asked for it and
        did not get it (`data.cause` `download_failed`); returns the reason."""
        map_id = (line.get("map") or {}).get("map_id")
        cause, why = "download_failed", "this page's map file could not be downloaded — call maps() again"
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

    def _warn_unmatched(self, state: Mapping[str, Any], target: str) -> None:
        """Warn once per `PageOptions` matching no page, when `maps(page_ids=...)` loaded its Page ID and the server
        has no map for it — other pages may sit in a group not loaded. Only a warning, so a scraper never stops."""
        if not self.pages or target != "pages":
            return
        asked = set(((state.get("targets") or {}).get("pages") or {}).get("ids") or ())
        lines = [ln for ln in (state.get("pages") or {}).values() if ln.get("map")]
        for mine in self.pages:
            if id(mine) in self._unmatched or mine.page not in asked or \
                    any(mine.page in (ln.get("page_id"), ln.get("alias")) for ln in lines):
                continue
            self._unmatched.add(id(mine))
            self._warning(f"olssigo: PageOptions({mine.page!r}) matches no page — check the alias or Page ID")

    def _options_of_map(self, the_map: Optional[MapLike]) -> Optional[PageOptions]:
        """The `PageOptions` of a map's page; None for a plain map file."""
        if not self.pages or not isinstance(the_map, Map):
            return None
        return self._options_of_line(the_map.head)

    def _options_of_line(self, line: Optional[Mapping[str, Any]]) -> Optional[PageOptions]:
        """The `PageOptions` given for this page by Page ID or alias; ambiguous matches are a `ValueError`."""
        if not self.pages or not line:
            return None
        page_id, alias = line.get("page_id"), line.get("alias")
        by_id = [p for p in self.pages if page_id and p.page == page_id]
        by_alias = [p for p in self.pages if alias and p.page == alias]
        if by_alias:
            sharing = self._maps.lines_with_alias(alias)
            if len({ln.get("page_id") for ln in sharing}) > 1:
                raise ValueError(_several_aliased(cast(str, alias), sharing) + " — give its PageOptions a Page ID")
        found = by_id + by_alias
        if len(found) > 1:
            raise ValueError(f"two PageOptions for the page {page_id} ({', '.join(repr(p.page) for p in found)})")
        return found[0] if found else None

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
        """Tag the event with this call's page, gather it, and log it when its level is at or above `log_level`."""
        page_id, alias = getattr(self._calls, "page", (None, None))
        if event.page_id is None and page_id is not None:
            event = dataclasses.replace(event, page_id=page_id, alias=event.alias or alias)
        gathered = getattr(self._calls, "events", None)
        if gathered is not None:
            gathered.append(event)
        level = settings.EVENT_LEVELS.get(event.kind, LogLevel.WARNING.value)
        if self._logs(level):
            who = event.alias or event.page_id or (f"map {event.map_id}" if event.map_id else "-")
            where = f" [{event.unit}]" if event.unit else ""
            _say(_LEVELS[level], f"olssigo: {event.kind} {who}{where}: {'; '.join(event.reasons) or '-'}")

    def _logs(self, level: str) -> bool:
        return self.log_level != LogLevel.OFF and _RANK[level] >= _RANK[self.log_level.value]

    def _warning(self, line: str) -> None:
        """Log a line about the SDK itself (not an event), filtered by `log_level`."""
        if self._logs(LogLevel.WARNING.value):
            _say(logging.WARNING, line)

    def _info(self, line: str) -> None:
        if self._logs(LogLevel.INFO.value):
            _say(logging.INFO, line)

    def _cached(self, map_id: Optional[str], reasons: List[str]) -> None:
        self._event("cached_maps", map_id, reasons)

def _raise(page: Page, result: Any, *, status: Optional[int], headers: Optional[Mapping[str, str]],
           final_url: Optional[str]) -> None:
    """Raise the exception for a verdict listed in `raise_on`, carrying the `Page`."""
    from olssigo import reader
    if page.verdict == "no_map":
        raise NoMap(page.reasons[0], page)
    try:
        reader.raise_for(result, status=status, headers=headers, final_url=final_url)
    except ReadError as err:
        err.result = page
        raise


def _address(page: Any) -> Optional[str]:
    """The address of a capture, a Playwright page (`url`) or a Selenium driver (`current_url`)."""
    if isinstance(page, Mapping):
        return page.get("url")
    for name in ("url", "current_url"):
        value = getattr(page, name, None)
        if isinstance(value, str) and value:
            return value
    return None


class MapList(list):
    """What `maps()` returns: a list of `MapLine`, plus `events` from loading."""

    events: List[Event]


class MapLine(Document):
    """A line of `maps()`: JSON like every SDK answer, plus `options`, the page's `PageOptions` (not in the JSON).
    `last_rebuild` is None, or when the SDK last rebuilt the page from any machine (`.at`, a UTC `datetime`) —
    `rebuild_every` counts from it."""

    @classmethod
    def of(cls, plain: Mapping[str, Any], options: PageOptions) -> "MapLine":
        line = cls(_node(dict(plain)))
        line.__dict__["_options"] = options
        return line

    @property
    def options(self) -> PageOptions:
        return self.__dict__["_options"]


def _page_options(pages: Any) -> Tuple[PageOptions, ...]:
    """Validate `pages=`: `PageOptions` only, one per page."""
    if isinstance(pages, PageOptions):
        pages = (pages,)
    given = tuple(pages or ())
    wrong = [p for p in given if not isinstance(p, PageOptions)]
    if wrong:
        raise TypeError(f"pages takes PageOptions(...) — not {type(wrong[0]).__name__}")
    seen: Dict[str, int] = {}
    for p in given:
        seen[p.page] = seen.get(p.page, 0) + 1
    twice = sorted(k for k, n in seen.items() if n > 1)
    if twice:
        raise ValueError(f"two PageOptions for the same page: {', '.join(map(repr, twice))}")
    return given


def _units(units: Any) -> Optional[Tuple[str, ...]]:
    """`units=`: None (every unit), else the list keys to read — given as keys, `SchemaUnit`s or `UnitResult`s."""
    if units is None:
        return None
    from olssigo.plan import SchemaUnit
    from olssigo.results import UnitResult
    if isinstance(units, (str, bytes, Mapping, SchemaUnit, UnitResult)) or not isinstance(units, Iterable):
        raise TypeError("units is a list of list keys (or of olssigo.schema(map).units), "
                        f"not {type(units).__name__}")
    keys: List[str] = []
    for u in units:
        k = u.list_key if isinstance(u, (SchemaUnit, UnitResult)) else u
        if not isinstance(k, str) or not k:
            raise TypeError(f"units holds list keys (text), SchemaUnit or UnitResult — not {u!r}")
        if k not in keys:
            keys.append(k)
    if not keys:
        raise ValueError("units is empty — give the list keys to read (olssigo.schema(map).units), "
                         "or leave it out to read every unit")
    return tuple(keys)


def _pick(given: Any, mine: Optional[PageOptions], name: str, default: Any) -> Any:
    """The call's value, else the page's `PageOptions` value, else the client default (None means "not set")."""
    if given is not None:
        return given
    if mine is not None and getattr(mine, name) is not None:
        return getattr(mine, name)
    return default


def _target(group: Any, page_ids: Any) -> Tuple[str, Any]:
    """What `maps()` loads — ("group", id or name) or ("pages", Page IDs); a `ValueError` before anything is sent."""
    if group is None and page_ids is None:
        raise ValueError("maps() needs group= or page_ids= — a group id or name from the console (or \"default\"), "
                         "or a list of Page IDs")
    if group is not None and page_ids is not None:
        raise ValueError("maps() takes group= or page_ids=, not both")
    if group is not None:
        if not isinstance(group, str) or not group:
            raise ValueError(f"group is a group id or name from the console or \"default\", not {group!r}")
        return ("group", group)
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
    """The map's fetch hints the advice uses — the page's, whichever of its maps read the HTML."""
    from olssigo.plan import fetch_plan_of
    plan = fetch_plan_of(_raw(the_map), url)
    return {"viewport": plan.viewport, "locale": plan.locale, "wait_for": plan.wait_for, "delay": plan.delay,
            "proxy": plan.proxy, "sign_in": plan.sign_in, "antibot": list(plan.antibot)}


def _several_aliased(alias: str, lines: Iterable[Mapping[str, Any]]) -> str:
    ids = sorted({str(ln.get("page_id")) for ln in lines})
    return f"the alias {alias!r} is on several pages ({', '.join(ids)})"


def _line_of(line: Mapping[str, Any], group: Optional[str]) -> Dict[str, Any]:
    head = line.get("map") or {}
    return {"url": line.get("url"), "page_id": line.get("page_id"), "page_key": line.get("page_key"),
            "map_id": head.get("map_id"),
            "job_id": head.get("job_id"), "alias": line.get("alias"), "extracted_at": head.get("extracted_at"),
            "group": group, "last_rebuild": LastRebuild.of(line.get("last_rebuild"))}


def _used(result: Any, map_id: Optional[str], role: str) -> Any:
    """Add `map_used` to a read result, leaving its own fields as they are."""
    from olssigo.reader import Node
    dict.__setitem__(result, "map_used", Node({"map_id": map_id, "role": role}))
    return result
