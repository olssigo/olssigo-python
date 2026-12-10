"""The client's view of the cache — map files by id, and each account's sync state."""

from __future__ import annotations

import hashlib
import re
import threading
from typing import Any, Callable, Dict, Optional

from olssigo.cache import DiskCache, MemoryCache
from olssigo.page_key import is_page_key

#: Cache layout version — a folder written by an incompatible layout is ignored, not misread.
_LAYOUT = 3
_SAFE_NAME = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}")


def _safe(name: str) -> str:
    return name if _SAFE_NAME.fullmatch(name) else hashlib.sha256(name.encode("utf-8")).hexdigest()


class _Cache:
    """Map files and per-account sync state on the store; an unwritable `DiskCache` falls back to memory."""

    def __init__(self, store: Any, account: str, warn: Callable[[str], None]) -> None:
        self.store = store
        self._warn = warn
        self._account = f"accounts/{account}"
        self._bodies: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.RLock()

    def _get(self, name: str) -> Any:
        try:
            return self.store.get(name)
        except (OSError, ValueError):
            return None              # missing or half-written by a crash — treated as not cached

    def body(self, map_id: str) -> Optional[Dict[str, Any]]:
        """A cached map file. No lock: reads call it from many threads, and a file never changes once written."""
        found = self._bodies.get(map_id)
        if found is None:
            found = self._get(f"maps/{_safe(map_id)}")
            if not isinstance(found, dict):
                return None
            self._bodies[map_id] = found
        return found

    def has_body(self, map_id: str) -> bool:
        return self.body(map_id) is not None

    def _put(self, name: str, value: Any) -> None:
        try:
            self.store.put(name, value)
        except OSError as err:
            if not isinstance(self.store, DiskCache):
                raise
            with self._lock:
                if isinstance(self.store, DiskCache):
                    self._warn(f"olssigo: cannot write the cache folder {self.store.root} ({err.strerror or err}) — "
                               "maps are kept in memory for this run; pass cache= a folder you can write")
                    self.store = MemoryCache()
            self.store.put(name, value)

    def put_body(self, map_id: str, body: Dict[str, Any]) -> None:
        self._put(f"maps/{_safe(map_id)}", body)
        self._bodies[map_id] = body

    def drop_body(self, map_id: str) -> None:
        """Delete a cached map file (the cache cleanup)."""
        self._bodies.pop(map_id, None)
        try:
            self.store.delete(f"maps/{_safe(map_id)}")
        except (OSError, ValueError):
            pass                     # gone already, or the store cannot delete

    def sync_state(self) -> Optional[Dict[str, Any]]:
        """This account's cached sync state; None when it has another layout or keys that are not page keys."""
        found = self._get(f"{self._account}/sync")
        if not isinstance(found, dict) or found.get("layout") != _LAYOUT or not isinstance(found.get("pages"), dict):
            return None
        return found if all(is_page_key(k) for k in found["pages"]) else None

    def old_sync_files(self) -> Dict[str, Any]:
        """The map files an older layout's sync state lists (map id → when written), so the cleanup still finds them."""
        found = self._get(f"{self._account}/sync")
        files = found.get("files") if isinstance(found, dict) and found.get("layout") != _LAYOUT else None
        return {k: v for k, v in files.items() if isinstance(k, str)} if isinstance(files, dict) else {}

    def put_sync(self, state: Dict[str, Any]) -> None:
        self._put(f"{self._account}/sync", state)

    def drop_old_lists(self) -> None:
        """Delete page-list files left by an older cache layout; they are never read."""
        found = self._get(f"{self._account}/lists")
        names = found.get("names") if isinstance(found, dict) else None
        old = [f"list-{n}" for n in (names if isinstance(names, list) else []) if isinstance(n, str)]
        for name in old + ["list-all", "lists", "groups"]:
            try:
                self.store.delete(f"{self._account}/{name}")
            except (OSError, ValueError):
                pass                 # gone already, or the store cannot delete; it is never read again
