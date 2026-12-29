"""Maps and the page list — load the lines of a target (a group, or Page IDs), keep them up to date with one change
cursor, batch-download the target's map files, and find a page's map in a snapshot that reads use without the server
and without a lock."""

from __future__ import annotations

import copy
from dataclasses import dataclass
import json
import threading
from time import time
import unicodedata
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Set, Tuple, Union
import urllib.parse

from olssigo import settings
from olssigo.clock import parse_utc
from olssigo.errors import ServerMismatch, ServerUnavailable
from olssigo.events import Event
from olssigo.page_key import base_of, find as find_page, page_base
from olssigo.reader import newer_version
from olssigo.store import _LAYOUT
from olssigo.wire import _BadCursor, _later, _NotFound, _spread, _Throttled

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
            "rev": 0,                # writes of this state — a write finding another's merges with it (`_merge`)
            "cursor": None,          # where the next change sync resumes; None until a target's list was read
            "cursor_at": None,       # wall-clock time that cursor was asked for — of two, the older is kept
            "next": None,            # where an unfinished change sync resumes
            "synced_at": None,       # wall-clock time of the last complete list or change sync
            "sync_after": None,      # wall-clock time before which loading does not ask for changes again
            # what was loaded: "group:<id or default>" → {group, scope, next, done} · "pages" → {ids, done}
            "targets": {},
            "pages": {},             # page key → line (page_id · page_key · url · alias · group_id · map head · spares)
            "groups": None,          # the group tree: {revision, groups}
            "files": {},             # map id → wall-clock time its file was written to the cache
            "too_new": {}}           # map id → its version, for files newer than this SDK reads


#: Why a page left the list (`page_removed` · `data.reason`): its maps were deleted, or it moved out of every target
#: loaded.
_DELETED = "deleted"
_LEFT_GROUP = "left_group"
_LEFT = {_DELETED: "its maps were deleted — the page left the list",
         _LEFT_GROUP: "it moved to a group that is not loaded — the page left the list"}

#: What loading takes: ("group", a group id or "default") or ("pages", Page IDs).
Target = Tuple[str, Union[str, Tuple[str, ...]]]
_PAGES = "pages"


def _target_key(target: Target) -> str:
    return _PAGES if target[0] == _PAGES else f"group:{target[1]}"


def _tree_of(state: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    return (state.get("groups") or {}).get("groups") or []


def _held(state: Mapping[str, Any], line: Mapping[str, Any]) -> bool:
    """Whether a loaded target holds this page — its group is in a group target's scope (with the tree now), or its
    Page ID was asked for."""
    tree = _tree_of(state)
    home = _home(tree, line.get("group_id"))
    for key, entry in (state.get("targets") or {}).items():
        if key == _PAGES:
            if line.get("page_id") in (entry.get("ids") or ()):
                return True
        elif home in (entry.get("scope") or ()):
            return True
    return False


def _rescope(state: Dict[str, Any], gone: Optional[Dict[str, str]] = None) -> None:
    """After the tree changed: a group target whose groups differ loads its list again (its new pages do not come as
    changes); one whose group is gone is dropped. Then the lines no target holds are dropped (noted in `gone`)."""
    tree = _tree_of(state)
    targets = state.setdefault("targets", {})
    for key in [k for k in targets if k != _PAGES]:
        entry = targets[key]
        try:
            scope = sorted(g for g in _scope(tree, entry["group"]) if isinstance(g, str))
        except ValueError:
            del targets[key]                           # the group was deleted
            continue
        if scope != entry.get("scope"):
            entry.update(scope=scope, done=False, next=None)
    for key in [k for k, ln in state["pages"].items() if not _held(state, ln)]:
        del state["pages"][key]
        if gone is not None:
            gone[key] = _LEFT_GROUP


def _merge(mine: Dict[str, Any], theirs: Mapping[str, Any]) -> None:
    """Fold a state another process wrote since this one was read into `mine`: both sets of targets and lines, the
    files, and the older change cursor — the changes after it come again, so a line either one missed is fixed by the
    next change sync."""
    targets = mine.setdefault("targets", {})
    for key, entry in (theirs.get("targets") or {}).items():
        if key == _PAGES and key in targets:
            ours = targets[key]
            ours["ids"] = sorted(set(ours.get("ids") or ()) | set(entry.get("ids") or ()))
        elif key not in targets or (entry.get("done") and not targets[key].get("done")):
            targets[key] = copy.deepcopy(dict(entry))
    for key, line in (theirs.get("pages") or {}).items():
        if key in mine["pages"]:
            mine["pages"][key] = _keep_rebuild(line, mine["pages"][key])
        else:
            mine["pages"][key] = copy.deepcopy(dict(line))
    mine.setdefault("files", {}).update({k: v for k, v in (theirs.get("files") or {}).items()
                                          if k not in mine["files"]})
    mine.setdefault("too_new", {}).update(theirs.get("too_new") or {})
    if (theirs.get("groups") or {}).get("revision") is not None and \
            ((theirs.get("groups") or {}).get("revision") or 0) > ((mine.get("groups") or {}).get("revision") or 0):
        mine["groups"] = copy.deepcopy(theirs["groups"])
    older = (theirs.get("cursor_at") or 0) < (mine.get("cursor_at") or 0)
    if theirs.get("cursor") and (not mine.get("cursor") or older):
        mine.update(cursor=theirs["cursor"], cursor_at=theirs.get("cursor_at"), next=theirs.get("next"))
    if theirs.get("sync_after") is not None:
        mine["sync_after"] = min(mine.get("sync_after") or theirs["sync_after"], theirs["sync_after"])
    mine["synced_at"] = mine.get("synced_at") or theirs.get("synced_at")


def _keep_rebuild(old: Optional[Mapping[str, Any]], new: Mapping[str, Any]) -> Dict[str, Any]:
    """`new` with the later `last_rebuild` of the two — a rebuild this machine just submitted is not undone by a line
    the server sent before it heard of it, or by another process's older copy. Its `closed` mark (this cache folder
    will not resume that rebuild) and `answered_at` (when it first gave a candidate to adopt — the earliest) stay
    while the id is the same — on either side — and a new id opens it again."""
    out = dict(new)
    before = (old or {}).get("last_rebuild")
    after = new.get("last_rebuild")
    was = parse_utc(before.get("at")) if isinstance(before, Mapping) else None
    now = parse_utc(after.get("at")) if isinstance(after, Mapping) else None
    kept = before if was is not None and (now is None or was > now) else after
    if not isinstance(kept, Mapping):
        return out
    kept = copy.deepcopy(dict(kept))
    rid = kept.get("id")
    same = [x for x in (before, after) if rid and isinstance(x, Mapping) and x.get("id") == rid]
    if any(x.get("closed") for x in same):
        kept["closed"] = True
    answered = [x["answered_at"] for x in same if isinstance(x.get("answered_at"), str)]
    if answered:
        kept["answered_at"] = min(answered)            # the same UTC `…Z` form — the earliest sorts first
    out["last_rebuild"] = kept
    return out


def _home(tree: List[Mapping[str, Any]], group_id: Optional[str]) -> Optional[str]:
    """The page's group, or the default group when its group is not in the tree."""
    ids = {g.get("id") for g in tree}
    if group_id in ids:
        return group_id
    return next((g.get("id") for g in tree if g.get("is_default")), group_id)


def _no_group(group: str) -> str:
    return f"no group {group!r} in your drawer — a group id or name from the console, or \"default\""


def _many_groups(group: str, ids: List[str]) -> str:
    named = f" ({', '.join(ids)})" if ids else ""
    return (f"more than one group is named {group!r}{named} — names repeat under different groups; pass the group id "
            "from the console")


def _fold(name: str) -> str:
    """A group name as the server compares it — NFKC, case-folded."""
    return unicodedata.normalize("NFKC", name).casefold()


def _named(tree: List[Mapping[str, Any]], name: str) -> List[str]:
    """The ids of the groups with this name."""
    return sorted(str(g.get("id")) for g in tree if isinstance(g.get("name"), str) and _fold(g["name"]) == _fold(name))


def _group_id(tree: List[Mapping[str, Any]], group: str) -> Optional[str]:
    """The group `group=` names: `"default"`, a group id, or a group name that one group alone has (as the server
    reads it); `ValueError` when no group or more than one has that name."""
    for g in tree:
        if (group == "default" and g.get("is_default")) or g.get("id") == group:
            return g.get("id")
    named = _named(tree, group)
    if len(named) == 1:
        return named[0]
    raise ValueError(_many_groups(group, named) if named else _no_group(group))


def _scope(tree: List[Mapping[str, Any]], group: str) -> Set[Optional[str]]:
    """The group (`_group_id` — a name works too) and its subgroups; `ValueError` when there is no such group or the
    name is not one group's."""
    wanted = _group_id(tree, group)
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
    """One snapshot of the page list — its lines and their indexes, made once and never changed. loading, `adopt()`
    and `revert()` make a new one and swap it in whole; a read keeps the one it started with."""

    __slots__ = ("state", "lines", "tree", "by_key", "by_page", "by_alias", "by_id", "by_base", "unpaged", "cut",
                 "failed")

    def __init__(self, state: Optional[Mapping[str, Any]], failed: Iterable[str] = ()) -> None:
        #: The sync state it was made from (None: nothing loaded) — never changed after this.
        self.state = state
        #: Map ids loading tried to download in this process and could not — their pages' reads say so.
        self.failed = frozenset(failed)
        pages = (state or {}).get("pages") or {}
        self.tree: List[Mapping[str, Any]] = ((state or {}).get("groups") or {}).get("groups") or []
        #: Lines with a map, newest extraction first.
        self.lines = sorted((ln for ln in pages.values() if ln.get("map")),
                            key=lambda ln: (_extracted(ln), ln.get("page_key", "")), reverse=True)
        #: map id → the map without its pagers (`pagination=False`), made on first use — the only thing that grows.
        self.unpaged: Dict[str, Any] = {}
        #: (map id, pagers kept, list keys) → (head, the map with only those units — or the key it lacks), made on
        #: first use by `read(units=…)`.
        self.cut: Dict[Any, Any] = {}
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
    """The maps behind `Olssigo`: the page list and its snapshot, the server calls of loading, and the single
    map-file download the rebuild flow uses."""

    def __init__(self, client: Any) -> None:
        self._client = client
        self._wire = client._wire
        self._cache = client._cache
        self._lock = threading.RLock()            # one load · adopt · revert at a time — reads never take it
        self._swap_lock = threading.Lock()        # only to put a snapshot in place
        self._kit: Optional[_Kit] = None
        self._gone: Dict[str, str] = {}           # page key → why it left the list, during one load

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
        """A spare's map from the cache (loading takes them with the current maps); None when not loaded."""
        head = head or next((h for h in the_map.spares if h.get("map_id") == map_id), None)
        body = self._cache.body(map_id)
        if body is None:
            return None
        line = {"page_id": (the_map.head or {}).get("page_id"), "page_key": the_map.page.key, "url": the_map.page.url,
                "alias": the_map.alias,
                "map": {"job_id": (head or {}).get("job_id"), "map_id": map_id,
                        "extracted_at": (head or {}).get("extracted_at")}}
        return Map(body, line)

    # ── loading: the server ──────────────────────────────────────────────────────────────────────────────────────────
    def lines(self, target: Target, *, now: bool = False) -> List[Tuple[Dict[str, Any], Optional[str]]]:
        """Load (`load` — `now`: ask without waiting for the interval) and give (line, group id) per page of `target`
        with a map, newest first."""
        kit, wanted, ids = self.load(target, ask=now)
        return [(dict(ln), home) for ln, home in kit.scoped(wanted)
                if ids is None or ln.get("page_id") in ids]

    def _state(self) -> Dict[str, Any]:
        """The state in the cache folder (another process may have loaded already), else this process's, else new."""
        state = self._cache.sync_state()
        if state is None and self._kit is not None and self._kit.state is not None:
            state = copy.deepcopy(dict(self._kit.state))
        if state is None:
            self._cache.drop_old_lists()
            state = _new_sync()
            state["files"] = self._cache.old_sync_files()     # an older layout's files, for the cleanup
        return state

    def _save(self, state: Dict[str, Any]) -> None:
        """Write the state; when another process wrote since it was read, merge theirs in first (`_merge`), so
        neither removes the other's targets."""
        theirs = self._cache.sync_state()
        if theirs is not None and theirs.get("rev") != state.get("rev"):
            _merge(state, theirs)
            state["rev"] = max(int(theirs.get("rev") or 0), int(state.get("rev") or 0))
        state["rev"] = int(state.get("rev") or 0) + 1
        self._cache.put_sync(state)

    def load(self, target: Target, *,
             ask: bool = False) -> Tuple[_Kit, Optional[Set[Optional[str]]], Optional[Set[str]]]:
        """Ask for what changed since the cursor when `sync_after` has passed, or at once with `ask` (one request for
        every target loaded), load the list of `target` when it is not loaded (and of any target whose groups changed),
        then batch-download the current and spare map files of `target` that are not cached. With no answer, the lines
        already loaded are used (`cached_maps`); a target never loaded raises."""
        with self._lock:
            state = self._state()
            before = {k: (ln.get("map") or {}).get("map_id") for k, ln in state["pages"].items()}
            held = {k: dict(ln) for k, ln in state["pages"].items() if ln.get("map")}
            self._gone = {}
            changed = synced = False
            now = time()
            if state.get("cursor") and (state.get("next") or ask or now >= (state.get("sync_after") or 0)):
                try:
                    self._changes(state)
                    synced = True
                except _Throttled as throttled:
                    state["sync_after"] = now + _later(throttled.seconds)     # never sooner than the server asked
                    changed = True
                    self._client._event("throttled", None, (f"the server asked to wait {throttled.seconds:.0f}s — the "
                                                            "maps already loaded are used",),
                                        data={"retry_after": throttled.seconds})
                except ServerUnavailable as err:
                    self._client._cached(None, [str(err)])
            failed: Set[str] = set()
            try:
                synced = self._lists(state, target) or synced    # what the changes brought is kept if this raises
                tree = _tree_of(state)
                if target[0] == _PAGES:
                    wanted, ids = None, set(target[1])
                else:
                    wanted, ids = _scope(tree, str(target[1])), None
                lines = [ln for ln in state["pages"].values() if ln.get("map")
                         and (wanted is None or _home(tree, ln.get("group_id")) in wanted)
                         and (ids is None or ln.get("page_id") in ids)]
                changed = self._fetch(state, lines, failed) or changed
                if synced:
                    changed = self._clean(state) or changed
            finally:
                if changed or synced:
                    self._save(state)
                earlier = self._kit.failed if self._kit is not None else frozenset()
                kit = self._swap(state, failed | {m for m in earlier if not self._cache.has_body(m)})
            self._refreshed(before, kit)
            self._removed(held, state)
            self._too_new(state, lines)
            return kit, wanted, ids

    def _lists(self, state: Dict[str, Any], target: Target) -> bool:
        """Load the list of `target` when it is not loaded, and of every loaded target that must load again (its
        groups changed, or the change cursor was rejected). Returns whether anything was loaded."""
        targets = state.setdefault("targets", {})
        key = _target_key(target)
        loaded = False
        if target[0] == _PAGES:
            held = set((targets.get(_PAGES) or {}).get("ids") or ())
            asked = [i for i in dict.fromkeys(target[1]) if i not in held]
            if asked or not (targets.get(_PAGES) or {}).get("done", True):
                self._load_pages(state, asked, first=not held)
                loaded = True
        elif not (targets.get(key) or {}).get("done"):
            self._load_group(state, str(target[1]), first=key not in targets)
            loaded = True
        for other in [k for k, e in targets.items() if k != key and not e.get("done")]:
            try:
                if other == _PAGES:
                    self._load_pages(state, [], first=False)
                else:
                    self._load_group(state, targets[other]["group"], first=False)
                loaded = True
            except (ServerUnavailable, ValueError) as err:
                self._client._cached(None, [str(err)])
        return loaded

    def _load_group(self, state: Dict[str, Any], group: str, *, first: bool) -> None:
        """The list of one group and its subgroups, followed to the end — again when the tree changed meanwhile. An
        unknown group is a `ValueError`; with no answer, a group never loaded raises."""
        key = f"group:{group}"
        for _ in range(3):                             # the tree may change between two lists
            entry = state["targets"].setdefault(key, {"group": group, "scope": None, "next": None, "done": False})
            try:
                self._follow(state, {"group": group}, entry)
            except ServerUnavailable:
                if first:
                    state["targets"].pop(key, None)
                raise
            except _BadCursor as err:
                state["targets"].pop(key, None)
                if group == "default":                 # it always has one: the server does not take the request
                    raise ServerMismatch(err.path, f"it answered 400 {err.code}") from None
                if err.code == "group_ambiguous":      # a name more than one group has — the ids, if the tree is known
                    raise ValueError(_many_groups(group, _named(_tree_of(state), group))) from None
                raise ValueError(_no_group(group)) from None
            scope = sorted(g for g in _scope(_tree_of(state), group) if isinstance(g, str))
            if entry.get("scope") in (None, scope):
                entry.update(scope=scope, done=True, next=None)
                return
            entry.update(scope=scope, next=None)       # loaded with an older tree — load again
        entry["done"] = True

    def _load_pages(self, state: Dict[str, Any], asked: List[str], *, first: bool) -> None:
        """The lines of Page IDs, `settings.PAGE_IDS_MAX` a request; all the held ones again when they must reload."""
        entry = state["targets"].setdefault(_PAGES, {"ids": [], "done": True})
        if not entry.get("done"):
            asked = sorted(set(entry.get("ids") or ()) | set(asked))
            entry["ids"] = []
        for at in range(0, len(asked), settings.PAGE_IDS_MAX):
            chunk = asked[at:at + settings.PAGE_IDS_MAX]
            try:
                self._follow(state, {"pages": ",".join(chunk)}, {})
            except _BadCursor as err:
                raise ServerMismatch(err.path, f"it answered 400 {err.code}") from None
            except ServerUnavailable:
                if first and not entry["ids"]:
                    state["targets"].pop(_PAGES, None)
                raise
            entry["ids"] = sorted(set(entry["ids"]) | set(chunk))
        entry["done"] = True

    def _follow(self, state: Dict[str, Any], target: Mapping[str, str], entry: Dict[str, Any]) -> None:
        """Follow one target's list to the end (`entry["next"]` holds where it stopped). Its lines go into the table;
        the first list's cursor becomes the change cursor only when there is none — a kept one is older, and the
        changes after it come again. A list cursor the server rejects starts that list over."""
        since = entry.get("next")
        started = time()
        while True:
            try:
                answer = self._wire.get("/v1/sdk/sync", {**target, "since": since})
            except _BadCursor:
                if since is None:
                    raise
                since = entry["next"] = None
                continue
            if isinstance(answer.get("groups"), dict):
                state["groups"] = {"revision": answer["groups"].get("revision"),
                                   "groups": list(answer["groups"].get("groups") or [])}
            for line in answer.get("pages") or []:
                self._apply(state, line, held=True)
            since = answer.get("next_cursor")
            if since:
                entry["next"] = since
                self._save(state)
                continue
            if not state.get("cursor"):
                if not answer.get("resume_cursor"):
                    raise ServerUnavailable("The map server ended a sync without a cursor to go on from.")
                state.update(cursor=answer["resume_cursor"], cursor_at=started, next=None,
                             sync_after=time() + _after(answer))
            state["synced_at"] = time()
            return

    def _changes(self, state: Dict[str, Any]) -> None:
        """What changed in the whole drawer since the cursor, followed to the end and put into the loaded targets (a
        page moved in comes in, one moved out or deleted goes). A 429 on the first request is `_Throttled` (the lines
        loaded are used); later 429s are waited out. A cursor the server rejects makes every target load again."""
        since = state.get("next") or state["cursor"]
        patient = False
        started = time()
        tree_was = (state.get("groups") or {}).get("revision")
        while True:
            try:
                answer = self._wire.get("/v1/sdk/sync", {"since": since}, patient=patient)
            except _BadCursor:
                state.update(cursor=None, cursor_at=None, next=None, pages={})
                for entry in state.setdefault("targets", {}).values():
                    entry.update(done=False, next=None)
                return
            patient = True
            if isinstance(answer.get("groups"), dict):
                state["groups"] = {"revision": answer["groups"].get("revision"),
                                   "groups": list(answer["groups"].get("groups") or [])}
            for line in answer.get("pages") or []:
                self._apply(state, line, held=_held(state, line))
            since = answer.get("next_cursor")
            if since:
                state["next"] = since
                self._save(state)
                continue
            state.update(cursor=answer.get("resume_cursor") or state["cursor"], cursor_at=started, next=None,
                         synced_at=time(), sync_after=time() + _after(answer))
            if (state.get("groups") or {}).get("revision") != tree_was:
                _rescope(state, self._gone)
            return

    def _apply(self, state: Dict[str, Any], line: Mapping[str, Any], *, held: bool) -> None:
        key = line.get("page_key")
        if not isinstance(key, str):
            return
        if line.get("map") is None or not held:
            if state["pages"].pop(key, None) is not None:
                self._gone[key] = _DELETED if line.get("map") is None else _LEFT_GROUP
            return
        self._gone.pop(key, None)
        state["pages"][key] = _keep_rebuild(state["pages"].get(key), line)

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
            self._client._info(f"downloading {len(wanted)} map files")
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
                    self._gone[key] = _DELETED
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
        """`map_too_new` once per page of this load with a map file newer than this SDK reads."""
        too_new = state.get("too_new") or {}
        if not too_new:
            return
        for line in lines:
            versions = [too_new[h["map_id"]] for h in _heads(line) if h.get("map_id") in too_new]
            if versions:
                self._client._map_too_new(line, max(versions))

    def _refreshed(self, before: Mapping[str, Optional[str]], kit: _Kit) -> None:
        """`map_refreshed` for each page whose current map is another than before this load."""
        for line in kit.lines:
            old, new = before.get(line["page_key"]), line["map"].get("map_id")
            if old and new and old != new:
                self._client._emit(Event("map_refreshed", new, (f"{old} -> {new}",),
                                         data={"previous_map_id": old, "map_id": new},
                                         page_id=line.get("page_id"), alias=line.get("alias")))

    def _removed(self, held: Mapping[str, Mapping[str, Any]], state: Mapping[str, Any]) -> None:
        """`page_removed` for each page with a map before this load that is not in the list after it, when the
        server's answer said why (`data.reason`) — a page is not removed by a load that used the cache."""
        pages = state.get("pages") or {}
        for key in sorted(k for k in held if k not in pages and k in self._gone):
            line = held[key]
            data: Dict[str, Any] = {"reason": self._gone[key], "page_key": key}
            if line.get("url"):
                data["url"] = line["url"]
            self._client._emit(Event("page_removed", (line.get("map") or {}).get("map_id"), (_LEFT[self._gone[key]],),
                                     data=data, page_id=line.get("page_id"), alias=line.get("alias")))
        self._gone = {}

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
        it), and swap in a new snapshot — the next read uses it without loading again."""
        with self._lock:
            state = self._cache.sync_state()
            if state is None and self._kit is not None and self._kit.state is not None:
                state = copy.deepcopy(dict(self._kit.state))
            if state is None or line.get("page_key") not in state["pages"]:
                return
            old = state["pages"][line["page_key"]]
            state["pages"][line["page_key"]] = _keep_rebuild(old, dict(line, group_id=line.get("group_id")
                                                                       or old.get("group_id")))
            files = state.setdefault("files", {})
            for head in _heads(state["pages"][line["page_key"]]):
                map_id = head.get("map_id")
                if isinstance(map_id, str) and map_id not in files and self._cache.has_body(map_id):
                    files[map_id] = time()
            self._save(state)
            self._swap(state)

    def last_rebuild(self, page_key: Optional[str]) -> Optional[Mapping[str, Any]]:
        """The page's `last_rebuild` as the cache folder has it now (another process sharing it may have rebuilt the
        page since this one loaded), else as this process loaded it."""
        if not page_key:
            return None
        state = self._cache.sync_state()
        line = (state or {}).get("pages", {}).get(page_key) or self.kit().by_key.get(page_key)
        return (line or {}).get("last_rebuild")

    def loaded_rebuild(self, page_key: Optional[str]) -> Optional[Mapping[str, Any]]:
        """The page's `last_rebuild` as this process holds it (loaded, or written by its own rebuilds) — no read of
        the cache folder, for showing it; a rebuild asks `last_rebuild`."""
        return (self.kit().by_key.get(page_key) or {}).get("last_rebuild") if page_key else None

    def mark_rebuilt(self, page_key: Optional[str], at: str, rescan_id: Optional[str] = None) -> None:
        """Write that this page was rebuilt at `at` (UTC `…Z`) by the rebuild `rescan_id` into its line, in the cache
        folder and this process's snapshot — the next `rebuild` of it, in any process sharing the folder, counts from
        it and resumes it without waiting for the server's line."""
        mark: Dict[str, Any] = {"at": at, "id": rescan_id} if rescan_id else {"at": at}
        self._touch(page_key, lambda line: _keep_rebuild({"last_rebuild": mark}, line))

    def close_rebuild(self, page_key: Optional[str], rescan_id: str) -> None:
        """Mark the page's rebuild `rescan_id` closed — no `rebuild` in a process sharing the cache folder resumes it
        again. A line that already points at another rebuild is left as it is."""
        def close(line: Dict[str, Any]) -> Dict[str, Any]:
            last = line.get("last_rebuild")
            if isinstance(last, Mapping) and last.get("id") == rescan_id and not last.get("closed"):
                return dict(line, last_rebuild=dict(last, closed=True))
            return line
        self._touch(page_key, close)

    def answer_rebuild(self, page_key: Optional[str], rescan_id: str, at: str) -> None:
        """Write that the page's rebuild `rescan_id` gave a candidate to adopt at `at` (UTC `…Z`) — the first time
        only. Taking it up again waits `RebuildRules.every` from then, in any process sharing the cache folder."""
        def answer(line: Dict[str, Any]) -> Dict[str, Any]:
            last = line.get("last_rebuild")
            if isinstance(last, Mapping) and last.get("id") == rescan_id and not last.get("answered_at"):
                return dict(line, last_rebuild=dict(last, answered_at=at))
            return line
        self._touch(page_key, answer)

    def _touch(self, page_key: Optional[str], change: Callable[[Dict[str, Any]], Dict[str, Any]]) -> None:
        """Change one page's line in the cache folder and this process's snapshot."""
        with self._lock:
            state = self._cache.sync_state()
            if state is None and self._kit is not None and self._kit.state is not None:
                state = copy.deepcopy(dict(self._kit.state))
            if state is None or page_key not in state["pages"]:
                return
            line = state["pages"][page_key]
            changed = change(dict(line))
            if changed == line:
                return
            state["pages"][page_key] = changed
            self._save(state)
            self._swap(state)


def _after(answer: Mapping[str, Any]) -> float:
    """The answer's `sync_after_seconds`, else the default — give or take `settings.SYNC_JITTER` of it, so clients
    that synced at the same moment do not stay in step."""
    after = answer.get("sync_after_seconds")
    if not isinstance(after, (int, float)) or isinstance(after, bool) or after <= 0:
        after = settings.SYNC_INTERVAL_SECONDS
    return _spread(float(after), settings.SYNC_JITTER)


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
