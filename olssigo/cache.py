"""Where the client keeps map files and sync state: `DiskCache` (the default), `MemoryCache`, or your own object with
`get(name)` · `put(name, value)` · `delete(name)` holding JSON values (`get` returns None for a missing name).
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import threading
from typing import Any, Dict, Optional

__all__ = ["DiskCache", "MemoryCache"]


class DiskCache:
    """JSON files under `root` (`<root>/<name>.json`), made on the first write.

    Each write goes to a temporary file renamed into place, so several processes may share one folder. Folders are
    0700 and files 0600, since a map file holds the page's saved address.
    """

    def __init__(self, root: str) -> None:
        self.root = os.path.abspath(root)

    def _path(self, name: str) -> str:
        parts = [p for p in name.split("/") if p not in ("", ".", "..")]
        return os.path.join(self.root, *parts) + ".json"

    def get(self, name: str) -> Optional[Any]:
        try:
            with open(self._path(name), encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return None

    def _folder(self, folder: str) -> None:
        """Make the missing folders on the path with mode 0700; existing ones are left alone."""
        missing = []
        here = folder
        while not os.path.isdir(here):
            missing.append(here)
            parent = os.path.dirname(here)
            if parent == here:
                break
            here = parent
        for path in reversed(missing):
            try:
                os.mkdir(path, 0o700)
            except FileExistsError:
                if not os.path.isdir(path):
                    raise
                continue
            os.chmod(path, 0o700)                    # the umask may have cleared bits

    def put(self, name: str, value: Any) -> None:
        path = self._path(name)
        folder = os.path.dirname(path)
        self._folder(folder)
        fd, temp = tempfile.mkstemp(dir=folder, prefix=".tmp-", suffix=".json")     # 0600 — the owner's only
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(temp, path)
        except BaseException:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise

    def delete(self, name: str) -> None:
        try:
            os.unlink(self._path(name))
        except OSError:
            pass

    def __repr__(self) -> str:
        return f"DiskCache({self.root!r})"


class MemoryCache:
    """Kept in this process only. Values are copied in and out, so callers cannot change what is stored."""

    def __init__(self) -> None:
        self._data: Dict[str, Any] = {}
        self._lock = threading.Lock()

    def get(self, name: str) -> Optional[Any]:
        with self._lock:
            value = self._data.get(name)
        return copy.deepcopy(value)

    def put(self, name: str, value: Any) -> None:
        kept = json.loads(json.dumps(value))
        with self._lock:
            self._data[name] = kept

    def delete(self, name: str) -> None:
        with self._lock:
            self._data.pop(name, None)

    def __getstate__(self) -> Dict[str, Any]:
        """Passed to another process as a copy of what it holds (the lock is made anew there)."""
        with self._lock:
            return {"data": copy.deepcopy(self._data)}

    def __setstate__(self, state: Dict[str, Any]) -> None:
        self._data = state["data"]
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"MemoryCache({len(self._data)} entries)"
