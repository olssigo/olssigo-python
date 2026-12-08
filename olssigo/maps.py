"""Maps and the page list — sync the lines, batch-download the chosen groups' map files, and find a page's map in a
snapshot that reads use without the server and without a lock."""

from __future__ import annotations

import copy
from dataclasses import dataclass
import json
import threading
from time import time
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple, Union
import urllib.parse

from olssigo import settings
from olssigo.errors import ServerMismatch, ServerUnavailable
from olssigo.events import Event
from olssigo.page_key import base_of, find as find_page, page_base
from olssigo.reader import newer_version
from olssigo.store import _LAYOUT
from olssigo.wire import _BadCursor, _NotFound, _Throttled

# ── What the client gives back ──────────────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class MapPage:
    """The page a map belongs to — `url` to fetch, and `key`, the page key the server files it under."""
    url: Optional[str]
    key: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return {"url": self.url, "key": self.key}


class Map:
    """One map. `raw` is the map file exactly as the server keeps it (`meta` · `page` · `extract`)."""

    __slots__ = ("raw", "head")

    def __init__(self, raw: Dict[str, Any], head: Optional[Mapping[str, Any]] = None) -> None:
        #: The map file (JSON object) — untouched.
        self.raw = raw
        #: The list line it came with (`page_id` · `page_key` · `url` · `alias` · `map` head · `spares`), or None.
        self.head = dict(head) if head else None

    @property
    def id(self) -> Optional[str]:
        """The map file's id (`meta.id`) — a new scan or an edit gives a new id."""
        return (self.raw.get("meta") or {}).get("id")

    @property
    def page(self) -> MapPage:
        page = self.raw.get("page") or {}
        head = self.head or {}
        return MapPage(url=page.get("url") or head.get("url"), key=head.get("page_key") or page.get("key"))

    @property
    def job_id(self) -> Optional[str]:
        """The extraction this map came from."""
        head = (self.head or {}).get("map") or {}
        return head.get("job_id") or ((self.raw.get("meta") or {}).get("cause") or {}).get("job_id")

    @property
    def alias(self) -> Optional[str]:
        """The name you gave the page in the console (for display — pick maps by id or key)."""
        return (self.head or {}).get("alias")

    @property
    def extracted_at(self) -> Optional[str]:
        return ((self.head or {}).get("map") or {}).get("extracted_at")

    @property
    def spares(self) -> List[Dict[str, Any]]:
        """The page's other live extractions (`job_id` · `map_id` · `extracted_at`, newest first), tried when this map
        stops fitting."""
        return [dict(s) for s in (self.head or {}).get("spares") or [] if isinstance(s, Mapping)]

    @property
    def cause(self) -> Optional[str]:
        """How this file was made: `extract` · `reextract` · `edit` · `revert` · `sdk_rescan` (rebuilt by the SDK)."""
        return ((self.raw.get("meta") or {}).get("cause") or {}).get("kind")

    def to_dict(self) -> Dict[str, Any]:
        """A copy of the map file."""
        return copy.deepcopy(self.raw)

    def to_json(self, **kwargs: Any) -> str:
        kwargs.setdefault("ensure_ascii", False)
        return json.dumps(self.raw, **kwargs)

    def __repr__(self) -> str:
        return f"Map(id={self.id!r}, page={self.page.key!r})"


MapLike = Union[Map, Mapping[str, Any]]


def _new_sync() -> Dict[str, Any]:
    return {"layout": _LAYOUT,
            "cursor": None,          # where the next sync resumes; None until a full list was read
            "next": None,            # where an unfinished sync resumes
            "synced_at": None,       # wall-clock time of the last complete sync
            "sync_after": None,      # wall-clock time before which `maps()` does not sync again
            "pages": {},             # page key → line (page_id · page_key · url · alias · group_id · map head · spares)
            "groups": None,          # the group tree: {revision, groups}
            "files": {},             # map id → wall-clock time its file was written to the cache
            "too_new": {}}           # map id → its version, for files newer than this SDK reads


def _home(tree: List[Mapping[str, Any]], group_id: Optional[str]) -> Optional[str]:
    """The page's group, or the default group when its group is not in the tree."""
    ids = {g.get("id") for g in tree}
    if group_id in ids:
        return group_id
    return next((g.get("id") for g in tree if g.get("is_default")), group_id)


def _scope(tree: List[Mapping[str, Any]], group: str) -> Set[Optional[str]]:
    """The group (`"default"` for the default group) and its subgroups; `ValueError` when there is no such group."""
    wanted = next((g.get("id") for g in tree if (group == "default" and g.get("is_default")) or g.get("id") == group),
                  None)
    if wanted is None:
        raise ValueError(f"no group {group!r} in your drawer — a group id from the console, or \"default\"")
    found: Set[Optional[str]] = {wanted}
    todo = [wanted]
    while todo:
        parent = todo.pop()
        for g in tree:
            if g.get("parent_id") == parent and g.get("id") not in found:
                found.add(g.get("id"))
                todo.append(g.get("id"))
    return found


def _extracted(line: Mapping[str, Any]) -> str:
    return ((line.get("map") or {}).get("extracted_at")) or ""


def _heads(line: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    """The line's current map head, then its spares."""
    return [line["map"]] + [s for s in line.get("spares") or [] if isinstance(s, Mapping)]


def _identity(the_map: MapLike) -> Tuple[Optional[str], Optional[str]]:
    """(map id, page key) of a `Map` or a plain map file."""
    if isinstance(the_map, Map):
        return the_map.id, the_map.page.key
    if isinstance(the_map, Mapping):
        return (the_map.get("meta") or {}).get("id"), (the_map.get("page") or {}).get("key")
    raise TypeError(f"Expected a Map or a map file (dict), got {type(the_map).__name__}")


class _Kit:
    """One snapshot of the page list — its lines and their indexes, made once and never changed. `maps()`, `adopt()`
    and `revert()` make a new one and swap it in whole; a read keeps the one it started with."""

    __slots__ = ("state", "lines", "tree", "by_key", "by_page", "by_alias", "by_id", "by_base", "unpaged", "failed")

    def __init__(self, state: Optional[Mapping[str, Any]], failed: Iterable[str] = ()) -> None:
        #: The sync state it was made from (None: nothing loaded) — never changed after this.
        self.state = state
        #: Map ids `maps()` tried to download in this process and could not — their pages' reads say so.
        self.failed = frozenset(failed)
        pages = (state or {}).get("pages") or {}
        self.tree: List[Mapping[str, Any]] = ((state or {}).get("groups") or {}).get("groups") or []
        #: Lines with a map, newest extraction first.
        self.lines = sorted((ln for ln in pages.values() if ln.get("map")),
                            key=lambda ln: (_extracted(ln), ln.get("page_key", "")), reverse=True)
        #: map id → the map without its pagers (`pagination=False`), made on first use — the only thing that grows.
        self.unpaged: Dict[str, Any] = {}
        self.by_key: Dict[str, Dict[str, Any]] = {}
        self.by_page: Dict[str, Dict[str, Any]] = {}
        self.by_alias: Dict[str, List[Dict[str, Any]]] = {}
        self.by_id: Dict[str, Dict[str, Any]] = {}
        #: page base → the pages on it, as `page_key.find` takes them. The page-key rules only ever pick among the
        #: pages whose key has the address's base (`{host}{path}`), so this bucket holds every page they could pick.
        self.by_base: Dict[str, List[Dict[str, Any]]] = {}
        for ln in self.lines:
            self.by_key[ln["page_key"]] = ln
            if ln.get("page_id"):
                self.by_page.setdefault(ln["page_id"], ln)
            if ln.get("alias"):
                self.by_alias.setdefault(ln["alias"], []).append(ln)
            for one in (ln["map"].get("map_id"), ln["map"].get("job_id")):
                if one:
                    self.by_id.setdefault(one, ln)
            base = base_of(ln.get("page_key"))
            if base is not None:
                self.by_base.setdefault(base, []).append({"key": ln.get("page_key"), "url": ln.get("url"),
                                                          "extracted_at": _extracted(ln) or None, "line": ln})

    def scoped(self, wanted: Optional[Set[Optional[str]]]) -> List[Tuple[Dict[str, Any], Optional[str]]]:
        """(line, group id) per page with a map, newest first; only the groups in `wanted` when given."""
        out = [(ln, _home(self.tree, ln.get("group_id"))) for ln in self.lines]
        return [(ln, home) for ln, home in out if wanted is None or home in wanted]


_NOTHING = _Kit(None)


class _Maps:
    """The maps behind `Olssigo`: the page list and its snapshot, the server calls of `maps()`, and the single
    map-file download the rebuild flow uses."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._wire = client._wire
        self._cache = client._cache
        self._lock = threading.RLock()            # one maps() · adopt · revert at a time — reads never take it
        self._swap_lock = threading.Lock()        # only to put a snapshot in place
        self._kit: Optional[_Kit] = None

    # ── the snapshot reads use ──────────────────────────────────────────────────────────────────────────────────────
    def kit(self) -> _Kit:
        """The snapshot loaded in this process, else the one in the cache folder (no server). Nothing loaded: empty."""
        kit = self._kit
        if kit is not None:
            return kit
        state = self._cache.sync_state()
        if state is None or state.get("synced_at") is None:
            return _NOTHING
        fresh = _Kit(state)
        with self._swap_lock:
            if self._kit is None:
                self._kit = fresh
            return self._kit

    def _swap(self, state: Dict[str, Any], failed: Optional[Iterable[str]] = None) -> _Kit:
        """Put a new snapshot in place; `failed` (map files not downloaded) carries over when not given."""
        kit = _Kit(state, self._kit.failed if failed is None and self._kit is not None else failed or ())
        with self._swap_lock:
            self._kit = kit
        return kit

    def locate(self, url: str) -> Tuple[Optional[Map], List[str], Optional[Dict[str, Any]]]:
        """(current map for this URL, Page IDs left when several fit, the page's line when its map file is not loaded)
        — matched by the page-key rules shared with the browser extension; when several fit, none is chosen."""
        base = page_base(url)
        if base is None:
            return None, [], None
        found = find_page(url, self.kit().by_base.get(base, ()))
        if found.page is None:
            return None, ([p["line"].get("page_id") or p["key"] for p in found.candidates]
                          if found.candidates[1:] else []), None
        line = found.page["line"]
        current = self.map_of_line(line)
        return current, [], (line if current is None else None)

    def by_id(self, map_id: str) -> Optional[Dict[str, Any]]:
        """The line whose current map id (or extraction id) is `map_id`."""
        return self.kit().by_id.get(map_id)

    def line_of_page(self, page_id: Optional[str]) -> Optional[Dict[str, Any]]:
        return self.kit().by_page.get(page_id) if page_id else None

    def lines_with_alias(self, alias: Optional[str]) -> List[Dict[str, Any]]:
        return list(self.kit().by_alias.get(alias, ())) if alias else []

    def map_of_line(self, line: Mapping[str, Any]) -> Optional[Map]:
        """The line's current map from the cache; None when its file is not loaded."""
        body = self._cache.body((line.get("map") or {}).get("map_id") or "")
        return Map(body, line) if body is not None else None

    def spare_map(self, the_map: Map, map_id: str, head: Optional[Mapping[str, Any]] = None) -> Optional[Map]:
        """A spare's map from the cache (`maps()` loads them with the current maps); None when not loaded."""
        head = head or next((h for h in the_map.spares if h.get("map_id") == map_id), None)
        body = self._cache.body(map_id)
        if body is None:
            return None
        line = {"page_id": (the_map.head or {}).get("page_id"), "page_key": the_map.page.key, "url": the_map.page.url,
                "alias": the_map.alias,
                "map": {"job_id": (head or {}).get("job_id"), "map_id": map_id,
                        "extracted_at": (head or {}).get("extracted_at")}}
        return Map(body, line)

    # ── maps(): the server ──────────────────────────────────────────────────────────────────────────────────────────
    def lines(self, group: Optional[str]) -> List[Tuple[Dict[str, Any], Optional[str]]]:
        """Load (`load`) and give (line, group id) per page with a map, newest first; only `group` and its subgroups
        when given."""
        kit, wanted = self.load(group)
        return [(dict(ln), home) for ln, home in kit.scoped(wanted)]

    def load(self, group: Optional[str]) -> Tuple[_Kit, Optional[Set[Optional[str]]]]:
        """Sync the lines when `sync_after` has passed, then batch-download the current and spare map files of `group`
        (all pages when None) that are not cached. The cache folder's state is read first — another process may have
        synced already. With no answer, the lines already loaded are used (`cached_maps`)."""
        with self._lock:
            state = self._cache.sync_state()
            if state is None and self._kit is not None and self._kit.state is not None:
                state = copy.deepcopy(dict(self._kit.state))
            if state is None:
                self._cache.drop_old_lists()
                state = _new_sync()
            before = {k: (ln.get("map") or {}).get("map_id") for k, ln in state["pages"].items()}
            changed = synced = False
            now = time()
            if state.get("next") or state.get("synced_at") is None or now >= (state.get("sync_after") or 0):
                try:
                    self._sync(state)
                    synced = True
                except _Throttled as throttled:
                    state["sync_after"] = now + throttled.seconds
                    changed = True
                    self._client._event("throttled", None, (f"the server asked to wait {throttled.seconds:.0f}s — the "
                                                            "maps already loaded are used",),
                                        data={"retry_after": throttled.seconds})
                except ServerUnavailable as err:
                    if state.get("synced_at") is None:
                        raise
                    self._client._cached(None, [str(err)])
            failed: Set[str] = set()
            try:
                tree = (state.get("groups") or {}).get("groups") or []
                wanted = _scope(tree, group) if group is not None else None
                lines = [ln for ln in state["pages"].values() if ln.get("map")
                         and (wanted is None or _home(tree, ln.get("group_id")) in wanted)]
                changed = self._fetch(state, lines, failed) or changed
                if synced:
                    changed = self._clean(state) or changed
            finally:
                if changed:
                    self._cache.put_sync(state)
                earlier = self._kit.failed if self._kit is not None else frozenset()
                kit = self._swap(state, failed | {m for m in earlier if not self._cache.has_body(m)})
            self._refreshed(before, kit)
            self._too_new(state, lines)
            self._client._warn_unmatched(state)
            return kit, wanted

    def _sync(self, state: Dict[str, Any]) -> None:
        """Follow sync pages to the end; a cursor the server rejects starts over from scratch. A 429 on the first
        request, with lines already loaded, is `_Throttled` (those lines are used); later 429s are waited out."""
        since = state["next"] or state["cursor"]
        patient = state.get("synced_at") is None
        while True:
            try:
                answer = self._wire.get("/v1/sdk/sync", {"since": since}, patient=patient)
            except _BadCursor as err:
                if since is None:                      # a full list was asked for: the server does not take it
                    raise ServerMismatch(err.path, f"it answered 400 {err.code}") from None
                files, too_new = state.get("files") or {}, state.get("too_new") or {}
                state.update(_new_sync(), files=files, too_new=too_new)
                since = None
                continue
            patient = True
            if since is None:
                state["pages"] = {}                    # a full list replaces the table, cleared only once it answered
            for line in answer.get("pages") or []:
                self._apply(state, line)
            if isinstance(answer.get("groups"), dict):
                state["groups"] = {"revision": answer["groups"].get("revision"),
                                   "groups": list(answer["groups"].get("groups") or [])}
            since = answer.get("next_cursor")
            if since:
                state["next"] = since
                self._cache.put_sync(state)
                continue
            after = answer.get("sync_after_seconds")
            if not isinstance(after, (int, float)) or isinstance(after, bool) or after <= 0:
                after = settings.SYNC_INTERVAL_SECONDS
            state.update(cursor=answer.get("resume_cursor") or state["cursor"], next=None, synced_at=time(),
                         sync_after=time() + after)
            if state["cursor"] is None:
                raise ServerUnavailable("The map server ended a sync without a cursor to go on from.")
            self._cache.put_sync(state)
            return

    @staticmethod
    def _apply(state: Dict[str, Any], line: Mapping[str, Any]) -> None:
        key = line.get("page_key")
        if not isinstance(key, str):
            return
        if line.get("map") is None:
            state["pages"].pop(key, None)              # the page or its maps were deleted
            return
        state["pages"][key] = dict(line)

    def _fetch(self, state: Dict[str, Any], lines: List[Dict[str, Any]], failed: Set[str]) -> bool:
        """Batch-download, paced, the current and spare map files of `lines` not cached (`settings.BATCH_MAPS_MAX` a
        request; tried again like a GET — it is a read). A job the server no longer has leaves its line (current) or
        its spares; a file whose id differs from the line's (edited since the list was read) moves the line to it; a
        file newer than this SDK reads is kept and noted (`too_new`). The map ids not downloaded in the end go into
        `failed`. Returns whether the state changed."""
        files = state.setdefault("files", {})
        too_new = state.setdefault("too_new", {})
        changed = False
        wanted: Dict[str, List[Tuple[str, Optional[str]]]] = {}    # job id → [(page key, None or the spare's map id)]
        for line in lines:
            for head in _heads(line):
                map_id, job = head.get("map_id"), head.get("job_id")
                if not isinstance(map_id, str) or not isinstance(job, str):
                    continue
                if self._cache.has_body(map_id):
                    if map_id not in files:
                        files[map_id] = time()         # written by another process sharing the folder
                        changed = True
                    continue
                spare = None if head is line["map"] else map_id
                wanted.setdefault(job, []).append((line["page_key"], spare))
        if not wanted:
            return changed
        if len(wanted) >= settings.MAPS_DOWNLOAD_LOG_MIN:
            self._client._info(f"olssigo: downloading {len(wanted)} map files")
        gone: Set[str] = set()
        queue = list(wanted)
        while queue:
            chunk, queue = queue[:settings.BATCH_MAPS_MAX], queue[settings.BATCH_MAPS_MAX:]
            try:
                answer = self._wire.post("/v1/sdk/maps/batch", {"job_ids": chunk}, paced=True, again=True)
                got, missing, rest = _batch(answer, chunk)
            except _BadCursor as err:
                raise ServerMismatch(err.path, f"it answered 400 {err.code}") from None
            except ServerUnavailable as err:
                self._client._cached(None, [str(err)])
                for job in chunk + queue:
                    failed.update(spare or state["pages"][key]["map"]["map_id"] for key, spare in wanted[job])
                break
            for job, body in got:
                first_key, first_spare = wanted[job][0]
                stored = (body.get("meta") or {}).get("id") or first_spare or \
                    state["pages"][first_key]["map"]["map_id"]
                for key, spare in wanted[job]:
                    self._moved(state["pages"].get(key), spare, stored)
                self._cache.put_body(stored, body)
                files[stored] = time()
                version = newer_version(body)
                if version is not None:
                    too_new[stored] = version
            gone.update(missing)
            queue = rest + queue
            changed = True
        for job in gone:
            for key, spare in wanted[job]:
                line = state["pages"].get(key)
                if line is None:
                    continue
                if spare is None:
                    state["pages"].pop(key, None)      # deleted since the list was read
                else:
                    line["spares"] = [s for s in line.get("spares") or [] if s.get("job_id") != job]
        return changed

    @staticmethod
    def _moved(line: Optional[Dict[str, Any]], spare: Optional[str], map_id: Optional[str]) -> None:
        """Point the line's head at the file received when its id differs (edited since the list was read)."""
        if line is None or not map_id:
            return
        if spare is None:
            if line["map"].get("map_id") != map_id:
                line["map"] = dict(line["map"], map_id=map_id)
            return
        line["spares"] = [dict(s, map_id=map_id) if s.get("map_id") == spare else s for s in line.get("spares") or []]

    def _clean(self, state: Dict[str, Any]) -> bool:
        """Delete the map files no line points at (current or spare) that were written more than
        `settings.CACHE_KEEP_SECONDS` ago — the wait spares a file another process sharing the folder just wrote."""
        files = state.setdefault("files", {})
        used = {h.get("map_id") for ln in state["pages"].values() if ln.get("map") for h in _heads(ln)}
        now = time()
        old = [m for m, at in files.items() if m not in used and now - float(at or 0) > settings.CACHE_KEEP_SECONDS]
        for map_id in old:
            self._cache.drop_body(map_id)
            del files[map_id]
        too_new = state.setdefault("too_new", {})
        for map_id in [m for m in too_new if m not in files]:
            del too_new[map_id]
        return bool(old)

    def _too_new(self, state: Mapping[str, Any], lines: List[Mapping[str, Any]]) -> None:
        """`map_too_new` once per page of this `maps()` with a map file newer than this SDK reads."""
        too_new = state.get("too_new") or {}
        if not too_new:
            return
        for line in lines:
            versions = [too_new[h["map_id"]] for h in _heads(line) if h.get("map_id") in too_new]
            if versions:
                self._client._map_too_new(line, max(versions))

    def _refreshed(self, before: Mapping[str, Optional[str]], kit: _Kit) -> None:
        """`map_refreshed` for each page whose current map is another than before this `maps()`."""
        for line in kit.lines:
            old, new = before.get(line["page_key"]), line["map"].get("map_id")
            if old and new and old != new:
                self._client._emit(Event("map_refreshed", new, (f"{old} -> {new}",),
                                         data={"previous_map_id": old, "map_id": new},
                                         page_id=line.get("page_id"), alias=line.get("alias")))

    # ── the rebuild flow ────────────────────────────────────────────────────────────────────────────────────────────
    def current(self, line: Dict[str, Any]) -> Optional[Map]:
        """The line's current map — from the cache, else downloaded alone (the rebuild flow only); None when gone."""
        return self.map_of_line(line) or (Map(body, line) if (body := self.fetch(line)) is not None else None)

    def fetch(self, line: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Download the line's current map file alone (`GET /v1/sdk/maps/{job_id}`); None when the server has none."""
        head = line["map"]
        try:
            body = self._wire.get(f"/v1/sdk/maps/{urllib.parse.quote(head['job_id'], safe='')}", paced=True)
        except (_NotFound, _BadCursor):
            return None
        if not isinstance(body, dict):
            raise ServerUnavailable("The map server sent a map file that is not a JSON object.")
        map_id = (body.get("meta") or {}).get("id") or head["map_id"]
        self._cache.put_body(map_id, body)
        if map_id != head["map_id"]:
            line["map"] = dict(head, map_id=map_id)    # edited since the list was read — point at the file we have
        return body

    def remember(self, line: Mapping[str, Any]) -> None:
        """Put a page's new line (after adopt or revert) into the list, keeping its group (a map head does not carry
        it), and swap in a new snapshot — the next read uses it without `maps()`."""
        with self._lock:
            state = self._cache.sync_state()
            if state is None and self._kit is not None and self._kit.state is not None:
                state = copy.deepcopy(dict(self._kit.state))
            if state is None or line.get("page_key") not in state["pages"]:
                return
            old = state["pages"][line["page_key"]]
            state["pages"][line["page_key"]] = dict(line, group_id=line.get("group_id") or old.get("group_id"))
            files = state.setdefault("files", {})
            for head in _heads(state["pages"][line["page_key"]]):
                map_id = head.get("map_id")
                if isinstance(map_id, str) and map_id not in files and self._cache.has_body(map_id):
                    files[map_id] = time()
            self._cache.put_sync(state)
            self._swap(state)


def _batch(answer: Any, chunk: List[str]) -> Tuple[List[Tuple[str, Dict[str, Any]]], List[str], List[str]]:
    """((job id, map file) received, missing job ids, the rest for the next request) of a batch answer — the files
    come in the asked order, without the missing and the rest."""
    if not isinstance(answer, dict) or not isinstance(answer.get("maps"), list):
        raise ServerUnavailable("The map server sent a batch answer without maps.")
    missing = [j for j in answer.get("missing") or [] if j in chunk]
    rest = [j for j in answer.get("rest") or [] if j in chunk]
    skipped = set(missing) | set(rest)
    sent = [j for j in chunk if j not in skipped]
    maps = answer["maps"]
    if len(sent) != len(maps) or not all(isinstance(m, dict) for m in maps) or (rest and not maps):
        raise ServerUnavailable("The map server sent a batch answer that does not match the request.")
    return list(zip(sent, maps, strict=True)), missing, rest
