"""A fake Olssigo API for the client tests — the key-only `/v1/sdk/*` routes on a local thread.

It keeps pages, their maps, groups and page → group relations in memory and answers:
- `GET /v1/sdk/sync` — the first list of one target (`group=` — that group and its subgroups — or `pages=` — Page IDs,
  `page_ids_max` at most; `group=` takes `default`, an id or a name one group alone has — neither, both or an unknown
  group is 400, a name more than one group has 400 `group_ambiguous`, more Page IDs 422) with each page's `group_id` and
  current map head (no file), and the group tree on the first answer and when it changed; then what changed in the
  whole drawer since the cursor (a new current map, a group or alias change, `map: null` for a page whose maps were
  deleted); every answer says `sync_after_seconds`; past `sync_per_minute` syncs in a minute, 429 with a `Retry-After`
  to the end of it;
- `POST /v1/sdk/maps/batch` — map files by job id (`maps` in the asked order · `missing` · `rest` past the byte limit),
  one map file by job id, 401 for a wrong key;
- rescans: submit (one open rescan per page, credits, `units` — the keys of the units that did not read: missing,
  empty or not a unit the page's map reads is 422 `validation_failed` naming `units`), the rescan state with the
  candidate map and its `candidate_hash`, adopt (409 `candidate_changed` when the hash is not the candidate's),
  decline, and revert. A candidate is built whole when every unit the map reads is in `units`; else only those units
  are fixed — a unit not in `units` stays as it was (`kept`), one in `units` whose key the built map has is taken from
  it (`repaired`), and one it has not — or named in `without` (state: `?without=a,b`; adopt: the body) — stays as it
  was with `unrepaired_at` (`unrepaired`). The state says which (`units`). With `accept_added` in the submit, a unit of
  the built map whose baseline names an `unrepaired` one (`replaces`) is added after them — unless named in `without` —
  and the state lists it (`added`);
- builds: submit an address with no map yet (one per group · address · query pairs: under way, its map still there, or
  nothing found within a day gives the earlier one, `deduped` — `force` passes the last). It stays `queued` until
  `make_builds()`; a finished one puts the page in the group. The list of what was sent to a group
  (`GET /v1/sdk/builds`) names each address by its `address_id`, the last one of each, newest first, whatever the
  switch; `builds.clear()` is a day later.

Each page keeps up to `per_page` extractions; every line carries `spares` (the other live ones, newest first).
Failures are injected per request (`fail`), or the whole server is stopped. Every `start()` points the SDK's cache
folder at a new empty temporary folder, and the `olssigo` logger gets a `NullHandler` (`assertLogs` still sees lines).
"""

from __future__ import annotations

import atexit
import gzip
import hashlib
import logging
import shutil
import tempfile
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest import mock
import urllib.parse
import uuid

from olssigo import settings
from olssigo.page_key import TOKEN_ALPHABET, TOKEN_CHARS, address_id, page_base, pairs
from olssigo.reader import unit_keys

_CACHES = tempfile.mkdtemp(prefix="olssigo-tests-")
atexit.register(shutil.rmtree, _CACHES, True)
logging.getLogger("olssigo").addHandler(logging.NullHandler())


def _now_z() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def handle_of(url: str) -> str:
    """A page key derived from the address, so that the same address twice is the same page."""
    digest = hashlib.sha256(url.encode("utf-8")).digest()
    return page_base(url) + "#" + "".join(TOKEN_ALPHABET[b % len(TOKEN_ALPHABET)] for b in digest[:TOKEN_CHARS])

KEY = "olg_test-key"
DEFAULT_GROUP = "grp_default"


class Request:
    def __init__(self, path: str, query: Dict[str, str], headers: Dict[str, str], method: str = "GET",
                 payload: Any = None) -> None:
        self.path = path
        self.query = query
        self.headers = headers
        self.method = method
        self.payload = payload

    def __repr__(self) -> str:
        return f"Request({self.path!r}, {self.query!r})"


class _Server(ThreadingHTTPServer):
    #: The listen backlog. The default (5) overflows when eight threads connect at once, and macOS resets
    #: the extra connections.
    request_queue_size = 128


class FakeServer:
    """Start with `start()`, stop with `stop()`; `url` is the base URL to give the client."""

    def __init__(self, *, page_size: int = 100, gzip_bodies: bool = False, per_page: int = 3) -> None:
        self.key = KEY
        self.page_size = page_size
        self.gzip_bodies = gzip_bodies
        self.lock = threading.Lock()
        self.requests: List[Request] = []
        self.pages: Dict[str, Dict[str, Any]] = {}       # page key → line (page_id · page_key · url · alias · map)
        self.bodies: Dict[str, Dict[str, Any]] = {}      # job id → current map file
        self.seq = 0
        self.changes: Dict[str, int] = {}                # page key → seq of its last current-map change
        self.groups: List[Dict[str, Any]] = [{"id": DEFAULT_GROUP, "name": "Default", "parent_id": None,
                                              "is_default": True}]
        self.rev = 1
        self.members: Dict[str, str] = {}                # page key → group id (no row = default group)
        self.member_changes: Dict[str, int] = {}
        self.extracted_at_of: Dict[str, str] = {}
        self.epoch = 1                                   # bump to make every cursor given so far invalid (400)
        #: sync — `sync_after_seconds` on every answer (None: the field is left out)
        self.sync_after: Optional[int] = 300
        #: sync — requests the key may send in one minute of `minute_clock` (None: no limit); more is 429 with a
        #: `Retry-After` to the end of that minute, and the refused ones count too, as on the real server
        self.sync_per_minute: Optional[int] = None
        self.minute_clock: Callable[[], float] = time.time
        self._sync_minute: Tuple[int, int] = (-1, 0)     # (minute, syncs in it)
        #: sync — Page IDs one first list may name (more is 422)
        self.page_ids_max = 100
        #: batch — job ids one request may name (more is 422) and the bytes of map files one answer carries (None: no
        #: limit; a file alone over it still comes)
        self.batch_maps_max = 100
        self.batch_bytes_max: Optional[int] = None
        #: job ids whose file came in a batch answer, in order
        self.batched: List[str] = []
        self.per_page = per_page
        self.live: Dict[str, List[Tuple[str, str]]] = {}  # page key → [(extracted_at, job id)] of live extractions
        self.models = [{"id": "test-model", "name": "Test model", "version": "1", "node_limit": 5000, "credit_cost": 2,
                        "fail_cost": 0, "default": True}]
        self.rescans: Dict[str, Dict[str, Any]] = {}     # rescan id → {id, status, page_key, map_id, job_id, body, …}
        self.rescan_bodies: List[Dict[str, Any]] = []    # every POST /v1/sdk/rescans body, as received
        #: Builds the candidate map from (the request body, the page's current map file) on the first GET of a rescan
        #: — None leaves it queued until the test calls `finish_rescan`.
        self.rescan_builder: Optional[Callable[[Dict[str, Any], Dict[str, Any]], Optional[Dict[str, Any]]]] = None
        self.rescan_dedupe = True                        # same page while one is open or just finished → same id
        self.says_added = True                           # False: a server that does not name what it added
        #: The account's switch "Allow the SDK to make and rebuild maps" (the API key page). The real default is off;
        #: the tests here are about rebuilding, so it starts on — False answers every write door 403 `rescans_off`.
        self.rescans_on = True
        self.credits: Optional[int] = None               # None = never runs out; each accepted rescan costs one
        self.credits_spent = 0
        #: Candidates that replace a rescan's candidate right before the next adopts that carry a hash — one per adopt.
        self.candidate_changes: List[Dict[str, Any]] = []
        #: Every `candidate_hash` a rescan state answered with, in order.
        self.served_hashes: List[str] = []
        #: True — every submit is refused 429 `same_page` (this screen was already rebuilt and not adopted).
        self.same_page = False
        self.builds: Dict[str, Dict[str, Any]] = {}      # build id → {id, status, credits_used, url, group, page_key}
        self.build_bodies: List[Dict[str, Any]] = []     # every POST /v1/sdk/builds body, as received
        self.builds_page_size = 100
        #: The map a build gives, from its body — None: nothing found; `"failed"`; `"queued"`: still being made.
        self.build_maker: Callable[[Dict[str, Any]], Any] = lambda body: None
        #: Injected answers: (predicate on the path and method, status, headers, error code) — used once each, in order.
        self.failures: List[Tuple[Callable[[str, str], bool], int, Dict[str, str], Optional[str]]] = []
        self._httpd: Optional[_Server] = None
        self._thread: Optional[threading.Thread] = None
        self._url: Optional[str] = None

    # ── life ──
    def start(self) -> "FakeServer":
        server = self
        settings.CACHE_DIR = tempfile.mkdtemp(dir=_CACHES)

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:  # noqa: N802
                parts = urllib.parse.urlsplit(self.path)
                query = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
                status, headers, body = server.answer(parts.path, query, {k: v for k, v in self.headers.items()})
                raw = json.dumps(body).encode("utf-8") if body is not None else b""
                if server.gzip_bodies and raw and "gzip" in (self.headers.get("Accept-Encoding") or ""):
                    raw = gzip.compress(raw)
                    headers = dict(headers, **{"Content-Encoding": "gzip"})
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                parts = urllib.parse.urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw_in = self.rfile.read(length) if length else b""
                if (self.headers.get("Content-Encoding") or "").lower() == "gzip" and raw_in:
                    raw_in = gzip.decompress(raw_in)
                try:
                    payload = json.loads(raw_in.decode("utf-8")) if raw_in else None
                except ValueError:
                    payload = "<not json>"
                status, headers, body = server.answer(parts.path, {}, {k: v for k, v in self.headers.items()},
                                                      method="POST", payload=payload)
                raw = json.dumps(body).encode("utf-8") if body is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args: Any) -> None:
                pass

        self._httpd = _Server(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._httpd.serve_forever, kwargs={"poll_interval": 0.02},
                                        daemon=True)
        self._thread.start()
        self._url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    @property
    def url(self) -> str:
        """The base URL — still the same after `stop()` (then nothing answers there)."""
        assert self._url is not None
        return self._url

    # ── drawer ──
    def put(self, url: str, *, extracted_at: str = "2026-11-01T00:00:00Z", group: Optional[str] = None,
            alias: Optional[str] = None, page_key: Optional[str] = None,
            body: Optional[Dict[str, Any]] = None, cause: str = "extract") -> Dict[str, Any]:
        """A new extraction becomes the page's current map (if it is the newest). Returns the map file. `body` gives a
        real map file to serve (its id, job and page are replaced). The page keeps `per_page` extractions — the oldest
        is dropped."""
        key = page_key or handle_of(url)
        job = uuid.uuid4().hex
        if body is not None:
            body = json.loads(json.dumps(body))
            body["meta"].update({"id": uuid.uuid4().hex, "saved_at": extracted_at,
                                 "cause": {"kind": cause, "job_id": job}})
            body["page"].update({"key": key, "url": url, "domain": key.split("/")[0]})
        else:
            body = {"meta": {"format": "olssigo-map", "version": 1, "id": uuid.uuid4().hex, "parent": None,
                             "saved_at": extracted_at, "cause": {"kind": "extract", "job_id": job}},
                    "page": {"key": key, "url": url, "domain": key.split("/")[0], "units": {}},
                    "extract": {"lists": [], "records": []}}
        with self.lock:
            self._add_extraction(key, url, alias, job, body, extracted_at)
            if group is not None:
                self._member(key, group)
        return body

    def _add_extraction(self, key: str, url: str, alias: Optional[str], job: str, body: Dict[str, Any],
                        extracted_at: str) -> None:
        line = self.pages.get(key) or {"page_id": "pg_" + uuid.uuid4().hex, "page_key": key, "url": url, "alias": alias}
        if line.get("map") is None:
            self.live[key] = []
        self.pages[key] = line
        self.bodies[job] = body
        self.extracted_at_of[job] = extracted_at
        live = sorted(self.live.setdefault(key, []) + [(extracted_at, job)])
        while len(live) > self.per_page:
            _, old = live.pop(0)
            self.bodies.pop(old, None)
        self.live[key] = live
        self._set_current(key)

    def _set_current(self, key: str) -> None:
        """The newest live extraction is the current map; a change of it is a delta."""
        line = self.pages[key]
        live = self.live.get(key) or []
        before = (line.get("map") or {}).get("map_id")
        if not live:
            line["map"] = None
        else:
            at, job = live[-1]
            line["map"] = self._head(line, job, self.bodies[job], at)
        if (line.get("map") or {}).get("map_id") != before or not live:
            self._changed(key)

    def page_key(self, page: str) -> str:
        """A page's key — given as the key, or as the address it was put at without its scheme (`a.example/x` for the
        page put at `https://a.example/x`)."""
        return page if page in self.pages or "#" in page else handle_of("https://" + page)

    def spares_of(self, key: str) -> List[Dict[str, Any]]:
        live = self.live.get(key) or []
        return [{"job_id": job, "map_id": self.bodies[job]["meta"]["id"], "extracted_at": at}
                for at, job in reversed(live[:-1]) if job in self.bodies]

    def drop_file(self, job: str) -> None:
        """The file of an extraction disappears without the list knowing (a spare deleted since the list was read)."""
        with self.lock:
            self.bodies.pop(job, None)

    def edit(self, key: str) -> Dict[str, Any]:
        """An edit of the current map — same job, a new file id."""
        key = self.page_key(key)
        with self.lock:
            line = self.pages[key]
            job = line["map"]["job_id"]
            body = json.loads(json.dumps(self.bodies[job]))
            body["meta"]["parent"], body["meta"]["id"] = body["meta"]["id"], uuid.uuid4().hex
            self.bodies[job] = body
            line["map"] = dict(line["map"], map_id=body["meta"]["id"], rev=line["map"]["rev"] + 1)
            self._changed(key)
        return body

    def edit_silently(self, key: str) -> Dict[str, Any]:
        """The file changes but the list does not know yet (an edit landing between a list and its downloads)."""
        key = self.page_key(key)
        with self.lock:
            job = self.pages[key]["map"]["job_id"]
            body = json.loads(json.dumps(self.bodies[job]))
            body["meta"]["id"] = uuid.uuid4().hex
            self.bodies[job] = body
        return body

    def delete(self, key: str) -> None:
        key = self.page_key(key)
        with self.lock:
            line = self.pages[key]
            for _, job in self.live.get(key) or []:
                self.bodies.pop(job, None)
            self.live[key] = []
            line["map"] = None
            self._changed(key)

    # ── rescans (tests drive them) ──
    def finish_rescan(self, rescan_id: str, candidate: Optional[Dict[str, Any]] = None, *,
                      failed: bool = False) -> None:
        """The model finished: the candidate map (assembled on the server), or a failure."""
        with self.lock:
            r = self.rescans[rescan_id]
            if failed:
                r.update(status="failed", map=None)
            else:
                body = json.loads(json.dumps(candidate))
                body["meta"].update({"id": uuid.uuid4().hex, "cause": {"kind": "sdk_rescan", "job_id": r["job_id"]}})
                r.update(status="done", map=body, finished_at=_now_z())
            r["finished_seq"] = self.seq

    def adopted(self) -> List[str]:
        return [r.path for r in self.requests if r.path.endswith("/adopt")]

    def adopt_payloads(self) -> List[Any]:
        """The body of every adopt request, in order (also the refused ones)."""
        with self.lock:
            return [r.payload for r in self.requests if r.method == "POST" and r.path.endswith("/adopt")]

    def adoptions(self) -> List[str]:
        """Rescan ids whose candidate became a map."""
        with self.lock:
            return [rid for rid, r in self.rescans.items() if r.get("adopted")]

    def declined(self) -> List[str]:
        return [r.path for r in self.requests if r.method == "POST" and r.path.endswith("/decline")]

    @staticmethod
    def hash_of(candidate: Dict[str, Any]) -> str:
        return hashlib.sha256(json.dumps(candidate, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    def rename(self, key: str, alias: Optional[str]) -> None:
        """The page's alias changes (a relation change — no new map file)."""
        key = self.page_key(key)
        with self.lock:
            self.pages[key]["alias"] = alias
            self._member(key, self.members.get(key, DEFAULT_GROUP))

    def move(self, key: str, group: str) -> None:
        key = self.page_key(key)
        with self.lock:
            self._member(key, group)

    def add_group(self, group_id: str, name: str, parent_id: Optional[str] = None) -> None:
        with self.lock:
            self.groups.append({"id": group_id, "name": name, "parent_id": parent_id, "is_default": False})
            self.rev += 1

    def reparent(self, group_id: str, parent_id: Optional[str]) -> None:
        with self.lock:
            for g in self.groups:
                if g["id"] == group_id:
                    g["parent_id"] = parent_id
            self.rev += 1

    def fail(self, status: int, *, path: str = "/v1/sdk/", times: int = 1, headers: Optional[Dict[str, str]] = None,
             exact: bool = False, code: Optional[str] = "injected", method: Optional[str] = None) -> None:
        """The next `times` requests whose path starts with (or, `exact`, equals) `path` get this status, with the error
        `code` (None: an answer without one, as a gateway gives). `method`: only the ones sent with it."""
        def test(p: str, m: str) -> bool:
            return (p == path if exact else p.startswith(path)) and method in (None, m)
        with self.lock:
            self.failures.extend([(test, status, dict(headers or {}), code)] * times)

    def _head(self, line: Dict[str, Any], job: str, body: Dict[str, Any], extracted_at: str) -> Dict[str, Any]:
        return {"job_id": job, "page_id": line["page_id"], "page_key": line["page_key"], "url": line["url"],
                "map_id": body["meta"]["id"], "rev": 1, "extracted_at": extracted_at,
                "updated_at": extracted_at, "deleted_at": None, "list_count": 1}

    def _changed(self, key: str) -> None:
        self.seq += 1
        self.changes[key] = self.seq

    def _member(self, key: str, group: str) -> None:
        self.seq += 1
        self.members[key] = group
        self.member_changes[key] = self.seq

    # ── requests seen ──
    def seen(self, prefix: str = "/v1/sdk/") -> List[Request]:
        with self.lock:
            return [r for r in self.requests if r.path.startswith(prefix)]

    def bodies_fetched(self) -> List[str]:
        """Job ids of the one-map-file requests (`GET /v1/sdk/maps/{job_id}`), in order."""
        return [r.path.rsplit("/", 1)[1] for r in self.seen("/v1/sdk/maps/") if r.method == "GET"]

    def batches(self) -> List[List[str]]:
        """The job ids of every batch request, in order."""
        return [list((r.payload or {}).get("job_ids") or []) for r in self.seen("/v1/sdk/maps/batch")
                if r.method == "POST"]

    def syncs(self) -> int:
        return len(self.seen("/v1/sdk/sync"))

    def clear(self) -> None:
        with self.lock:
            self.requests.clear()

    # ── answers ──
    def answer(self, path: str, query: Dict[str, str], headers: Dict[str, str], *, method: str = "GET",
               payload: Any = None) -> Tuple[int, Dict[str, str], Any]:
        with self.lock:
            self.requests.append(Request(path, query, headers, method, payload))
            for index, (test, status, extra, code) in enumerate(self.failures):
                if test(path, method):
                    del self.failures[index]
                    return status, extra, ({"code": code} if code is not None else {"message": "Not Found"})
            if headers.get("Authorization") != f"Bearer {self.key}":
                return 401, {}, {"code": "key_rejected", "message": "Key rejected."}
            if method == "POST":
                return self._post(path, payload)
            if path == "/v1/sdk/sync":
                wait = self._sync_wait()
                if wait is not None:
                    return 429, {"Retry-After": str(wait)}, {"code": "rate_limited", "message": "Too many syncs."}
                return self._sync(query.get("since"), query.get("group"), query.get("pages"))
            if path == "/v1/sdk/models":
                return 200, {}, {"models": self.models}
            if path == "/v1/sdk/builds":
                return self._builds_sent(query)
            if path.startswith("/v1/sdk/rescans/"):
                return self._rescan_state(path.rsplit("/", 1)[1], query.get("without"))
            if path.startswith("/v1/sdk/maps/"):
                body = self.bodies.get(path.rsplit("/", 1)[1])
                return (200, {}, body) if body is not None else (404, {}, {"code": "not_found"})
            return 404, {}, {"code": "route_not_found"}                 # a path the server does not have

    def _with_spares(self, line: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(line)
        out["spares"] = self.spares_of(line["page_key"]) if line.get("map") else []
        out.setdefault("last_rebuild", None)
        return out

    def rebuilt_at(self, url: str, at: str, rescan_id: Optional[str] = None) -> None:
        """The page was rebuilt at `at` (`…Z`) — by another machine, say: its line carries `last_rebuild` and is a
        change, as the server does when a rebuild is accepted. Without `rescan_id`, a line written before the server
        kept the id."""
        key = url if url in self.pages else handle_of(url)
        with self.lock:
            self.pages[key]["last_rebuild"] = {"at": at, "id": rescan_id} if rescan_id else {"at": at}
            self._changed(key)

    def expire_rescan(self, rescan_id: str) -> None:
        """The candidate's life is over: the server answers 404 for it."""
        with self.lock:
            self.rescans.pop(rescan_id, None)

    # ── write routes ──
    def _post(self, path: str, payload: Any) -> Tuple[int, Dict[str, str], Any]:
        if path == "/v1/sdk/maps/batch":
            return self._batch(payload)
        if not self.rescans_on:
            if path == "/v1/sdk/rescans":
                self.rescan_bodies.append(payload)
            return 403, {}, {"code": "rescans_off", "message": "Rebuilding maps with the SDK is off for this account."}
        if path == "/v1/sdk/rescans":
            return self._rescan(payload)
        if path == "/v1/sdk/builds":
            return self._build(payload)
        if path.startswith("/v1/sdk/rescans/") and path.endswith("/adopt"):
            return self._adopt(path.split("/")[-2], payload)
        if path.startswith("/v1/sdk/rescans/") and path.endswith("/decline"):
            return self._decline(path.split("/")[-2])
        if path.startswith("/v1/sdk/maps/") and path.endswith("/revert"):
            return self._revert(path.split("/")[-2])
        return 404, {}, {"code": "route_not_found"}

    def _build_group(self, given: str) -> Optional[str]:
        if self._scope(given) is None:
            return None
        return given if given in {g["id"] for g in self.groups} else \
            DEFAULT_GROUP if given == "default" else self._named(given)[0]

    def _last_build(self, group: str, url: str) -> Optional[Dict[str, Any]]:
        """The address's last one — None when its map was deleted."""
        sent = [b for b in self.builds.values()
                if (b["group"], page_base(b["url"]), pairs(b["url"])) == (group, page_base(url), pairs(url))]
        if not sent or sent[-1]["status"] == "done" and not (self.pages.get(sent[-1]["page_key"]) or {}).get("map"):
            return None
        return sent[-1]

    def _builds_sent(self, query: Dict[str, str]) -> Tuple[int, Dict[str, str], Any]:
        group = self._build_group(query.get("group") or "")
        if group is None:
            return 400, {}, {"code": "bad_request"}
        last: Dict[str, Dict[str, Any]] = {}
        for b in self.builds.values():
            if b["group"] == group:
                last.pop(address_id(b["url"]) or "", None)
                last[address_id(b["url"]) or ""] = b
        lines = [{"address_id": who, "status": b["status"], "credits_used": b["credits_used"]}
                 for who, b in reversed(last.items())]
        start = int(query.get("cursor") or 0)
        more = start + self.builds_page_size < len(lines)
        return 200, {}, {"builds": lines[start:start + self.builds_page_size],
                         "next_cursor": str(start + self.builds_page_size) if more else None}

    def make_builds(self) -> None:
        """The server's workers: what is in line is made (`build_maker`)."""
        with self.lock:
            for build in list(self.builds.values()):
                self._make(build)

    def _build(self, payload: Dict[str, Any]) -> Tuple[int, Dict[str, str], Any]:
        self.build_bodies.append(payload)
        group = self._build_group(payload["group"])
        if group is None:
            return 400, {}, {"code": "bad_request"}
        b = self._last_build(group, payload["url"])
        if b is not None and b["status"] != "failed" and not (b["status"] == "empty" and payload["force"]):
            return 202, {}, {"id": b["id"], "status": b["status"], "deduped": True}
        if self.credits is not None and self.credits <= 0:
            return 402, {}, {"code": "insufficient_credits"}
        bid = uuid.uuid4().hex
        self.builds[bid] = {"id": bid, "status": "queued", "credits_used": None, "url": payload["url"], "group": group,
                            "body": payload, "page_key": None}
        return 202, {}, {"id": bid, "status": "queued", "deduped": False}

    def _make(self, build: Dict[str, Any]) -> None:
        made = self.build_maker(build["body"]) if build["status"] == "queued" else "queued"
        if made == "queued":
            return
        if not isinstance(made, dict):
            build.update(status="failed" if made == "failed" else "empty", credits_used=0 if made == "failed" else 2)
        else:
            url = build["url"]
            key, job = page_base(url) + "#" + handle_of(url + build["id"]).partition("#")[2], build["id"]
            body = json.loads(json.dumps(made))
            body["meta"].update({"id": uuid.uuid4().hex, "cause": {"kind": "extract", "job_id": job}})
            body["page"].update({"key": key, "url": url, "domain": key.split("/")[0]})
            self._add_extraction(key, url, None, job, body, _now_z())
            self._member(key, build["group"])
            build.update(status="done", credits_used=10, page_key=key)
        self.credits_spent += build["credits_used"]

    def _page_of_map(self, map_id: Any) -> Optional[str]:
        for key, live in self.live.items():
            if any(self.bodies.get(job, {}).get("meta", {}).get("id") == map_id for _, job in live):
                return key
        return None

    def _rescan(self, payload: Any) -> Tuple[int, Dict[str, str], Any]:
        self.rescan_bodies.append(payload)
        if not isinstance(payload, dict) or not isinstance(payload.get("nodes"), list):
            return 400, {}, {"code": "bad_request"}
        if not isinstance(payload.get("material"), dict):
            return 422, {}, {"code": "validation_failed", "message": "A rebuild carries its material."}
        key = self._page_of_map(payload.get("map_id"))
        if key is None:
            return 404, {}, {"code": "not_found"}
        limit = next((m["node_limit"] for m in self.models if m.get("default")), None)
        if limit is not None and len(payload["nodes"]) > limit:
            return 422, {}, {"code": "node_limit_exceeded", "message": "This page has more elements than the model "
                                                                       "accepts."}
        current = self._current_body(key)
        units = payload.get("units")
        if not isinstance(units, list) or not units or not all(isinstance(u, str) and u for u in units):
            return 422, {}, {"code": "validation_failed", "message": "A rebuild names the units to fix.",
                             "detail": {"field": "units"}}
        unknown = [u for u in units if current is None or u not in unit_keys(current)]
        if unknown:
            return 422, {}, {"code": "validation_failed", "message": "Not a unit of this map.",
                             "detail": {"field": "units", "unknown": unknown[:10]}}
        if self.same_page:
            return 429, {"Retry-After": "60"}, {"code": "same_page",
                                                   "message": ("This screen was rebuilt and not adopted — "
                                                              "not again yet.")}
        if self.rescan_dedupe:
            for r in self.rescans.values():
                if r["page_key"] == key and (r["status"] in ("queued", "running") or r.get("finished_seq") == self.seq):
                    return 202, {}, {"id": r["id"], "status": r["status"], "deduped": True}
        if self.credits is not None and self.credits <= 0:
            return 402, {}, {"code": "no_credits", "message": "Not enough credits."}
        if self.credits is not None:
            self.credits -= 1
        self.credits_spent += 1
        rid = "rsc_" + uuid.uuid4().hex[:16]
        self.rescans[rid] = {"id": rid, "status": "queued", "page_key": key, "map_id": payload["map_id"],
                             "job_id": uuid.uuid4().hex, "body": payload, "map": None,
                             "units": list(dict.fromkeys(units)), "previous": json.loads(json.dumps(current))}
        # the server writes when the page was rebuilt and sends the line as a change (not for a deduped answer)
        self.pages[key]["last_rebuild"] = {"at": datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                                           .replace("+00:00", "Z"), "id": rid}
        self._changed(key)
        return 202, {}, {"id": rid, "status": "queued", "deduped": False}

    def _current_body(self, key: str) -> Optional[Dict[str, Any]]:
        line = self.pages.get(key) or {}
        return self.bodies.get(line["map"]["job_id"]) if line.get("map") else None

    def _built(self, r: Dict[str, Any],
               without: Tuple[str, ...] = ()) -> Tuple[Dict[str, Any], Optional[Dict[str, str]]]:
        """The candidate as the server assembles it from the built map (`r["map"]`) and the previous map, and its
        unit marks (None when built whole)."""
        draft, previous = r["map"], r.get("previous")
        units = r.get("units") or []
        if previous is None or set(unit_keys(previous)) <= set(units) and not without:
            return draft, None
        out = json.loads(json.dumps(draft))
        out["extract"] = {"lists": [], "records": []}
        bases: Dict[str, Any] = {}
        out["meta"]["baseline"] = dict(out["meta"].get("baseline") or {}, units=bases)
        marks: Dict[str, str] = {}
        at = r.get("finished_at") or "2026-12-01T00:00:00.000Z"
        new = {"lists": {lst.get("key"): lst for lst in (draft.get("extract") or {}).get("lists") or []},
               "records": {rec.get("key"): rec for rec in (draft.get("extract") or {}).get("records") or []}}
        readable = set(unit_keys(previous))
        for part, ids in (("lists", lambda e: [st["set_id"] for st in e.get("sets") or []]),
                          ("records", lambda e: [e["record_id"]])):
            for old in (previous.get("extract") or {}).get(part) or []:
                k = old.get("key")
                old_bases = (previous["meta"].get("baseline") or {}).get("units") or {}
                if k in readable and k in units and k in new[part] and k not in without:
                    fixed = new[part][k]
                    out["extract"][part].append(json.loads(json.dumps(fixed)))
                    for i in ids(fixed):
                        bases[i] = json.loads(json.dumps(((draft["meta"].get("baseline") or {}).get("units") or {})
                                                         .get(i) or {}))
                    marks[k] = "repaired"
                    continue
                out["extract"][part].append(json.loads(json.dumps(old)))
                for i in ids(old):
                    base = dict(old_bases.get(i) or {})
                    base.pop("unrepaired_at", None)
                    if k in units:
                        base["unrepaired_at"] = at
                    bases[i] = base
                if k in readable:
                    marks[k] = "unrepaired" if k in units else "kept"
        for part, k, unit, unit_bases in self._offered(r):
            if k not in without and all(marks.get(b.get("replaces")) == "unrepaired" for b in unit_bases.values()):
                out["extract"][part].append(json.loads(json.dumps(unit)))
                bases.update(json.loads(json.dumps(unit_bases)))
        return out, marks

    @staticmethod
    def _offered(r: Dict[str, Any]) -> List[Tuple[str, str, Dict[str, Any], Dict[str, Any]]]:
        """The units of the built map that replace a unit of the previous one: (part, key, unit, baselines)."""
        if not r["body"].get("accept_added") or not r["map"]:
            return []
        known = (r["map"]["meta"].get("baseline") or {}).get("units") or {}
        out = []
        for part in ("lists", "records"):
            for unit in (r["map"].get("extract") or {}).get(part) or []:
                ids = [st["set_id"] for st in unit["sets"]] if part == "lists" else [unit["record_id"]]
                mine = {i: known.get(i) or {} for i in ids}
                if any(b.get("replaces") for b in mine.values()):
                    out.append((part, unit["key"], unit, mine))
        return out

    def _rescan_state(self, rid: str, without: Optional[str] = None) -> Tuple[int, Dict[str, str], Any]:
        r = self.rescans.get(rid)
        if r is None:
            return 404, {}, {"code": "not_found"}
        left = tuple(k for k in (without or "").split(",") if k)
        if without is not None and (not left or any(
                k not in (r.get("units") or []) + [k for _, k, _, _ in self._offered(r)] for k in left)):
            return 422, {}, {"code": "validation_failed", "detail": {"field": "without"}}
        if r["status"] == "queued" and self.rescan_builder is not None:
            line = self.pages[r["page_key"]]
            current = self.bodies[line["map"]["job_id"]] if line.get("map") else None
            built = self.rescan_builder(r["body"], current)
            if built is None:
                r.update(status="failed", map=None)
            else:
                body = json.loads(json.dumps(built))
                body["meta"].update({"id": uuid.uuid4().hex, "cause": {"kind": "sdk_rescan", "job_id": r["job_id"]}})
                r.update(status="done", map=body, finished_at=_now_z())
        answer = {"id": rid, "status": r["status"], "page_key": r["page_key"], "previous_map_id": r["map_id"],
                  "map": r["map"], "units": None, "declined": bool(r.get("declined"))}
        if r["map"] is not None:
            built, marks = self._built(r, left)
            if left and marks is None:
                return 422, {}, {"code": "validation_failed", "detail": {"field": "without"}}
            answer.update(map=built, units=marks, candidate_hash=self.hash_of(built))
            if self.says_added:
                have = {u.get("key") for p in ("lists", "records") for u in built["extract"][p]}
                answer["added"] = [k for _, k, _, _ in self._offered(r) if marks is not None and k in have]
            self.served_hashes.append(answer["candidate_hash"])
        return 200, {}, answer

    def _swap_candidate(self, r: Dict[str, Any], candidate: Dict[str, Any]) -> None:
        body = json.loads(json.dumps(candidate))
        body["meta"].update({"id": uuid.uuid4().hex, "cause": {"kind": "sdk_rescan", "job_id": r["job_id"]}})
        r["map"] = body

    def _adopt(self, rid: str, payload: Any = None) -> Tuple[int, Dict[str, str], Any]:
        r = self.rescans.get(rid)
        if r is None or r["status"] != "done" or r.get("adopted"):
            return (404, {}, {"code": "not_found"}) if r is None or r["status"] != "done" else \
                (200, {}, self._with_spares(self.pages[r["page_key"]]))
        payload = payload if isinstance(payload, dict) else {}
        wanted = payload.get("candidate_hash")
        if wanted is not None and self.candidate_changes:
            self._swap_candidate(r, self.candidate_changes.pop(0))       # edited between the check and this adopt
        left = tuple(payload.get("without") or ())
        built, _marks = self._built(r, left)
        if wanted is not None and wanted != self.hash_of(built):
            return 409, {}, {"code": "candidate_changed", "message": "The candidate is not the one you checked."}
        if "measurements" in payload:
            return 422, {}, {"code": "validation_failed", "message": "The server measures the candidate."}
        body = json.loads(json.dumps(built))                             # the candidate as the server measured it
        body["meta"].setdefault("measured", "none")
        line = self.pages[r["page_key"]]
        at = self._later(r["page_key"])
        self._add_extraction(r["page_key"], line["url"], line.get("alias"), r["job_id"], body, at)
        r["adopted"] = True
        return 200, {}, self._with_spares(self.pages[r["page_key"]])

    def _decline(self, rid: str) -> Tuple[int, Dict[str, str], Any]:
        r = self.rescans.get(rid)
        if r is None:
            return 404, {}, {"code": "not_found"}
        r["declined"] = True
        return 200, {}, {"id": rid, "declined": True}

    def _later(self, key: str) -> str:
        """An extraction time one second after the page's newest — an adopted map is the newest extraction."""
        import datetime
        newest = max([a for a, _ in self.live.get(key) or []] or ["2026-12-01T00:00:00Z"])
        when = datetime.datetime.strptime(newest, "%Y-%m-%dT%H:%M:%SZ") + datetime.timedelta(seconds=1)
        return when.strftime("%Y-%m-%dT%H:%M:%SZ")

    def _revert(self, job: str) -> Tuple[int, Dict[str, str], Any]:
        body = self.bodies.get(job)
        key = next((k for k, live in self.live.items() if any(j == job for _, j in live)), None)
        if body is None or key is None:
            return 404, {}, {"code": "not_found"}
        if (body["meta"].get("cause") or {}).get("kind") != "sdk_rescan":
            return 403, {}, {"code": "not_sdk_map", "message": "Only maps the SDK rebuilt can be reverted."}
        self.live[key] = [(a, j) for a, j in self.live[key] if j != job]
        self.bodies.pop(job, None)
        self._set_current(key)
        return 200, {}, self._with_spares(self.pages[key])

    def _batch(self, payload: Any) -> Tuple[int, Dict[str, str], Any]:
        """`POST /v1/sdk/maps/batch` — each job's file in the asked order (repeats once), unknown jobs in `missing`,
        and past `batch_bytes_max` the rest in `rest` (a file alone over it still comes)."""
        jobs = payload.get("job_ids") if isinstance(payload, dict) else None
        if not isinstance(jobs, list) or not jobs or not all(isinstance(j, str) for j in jobs):
            return 422, {}, {"code": "validation_failed"}
        wanted = list(dict.fromkeys(jobs))
        if len(wanted) > self.batch_maps_max:
            return 422, {}, {"code": "validation_failed"}
        maps: List[Dict[str, Any]] = []
        missing: List[str] = []
        rest: List[str] = []
        carried = 0
        for index, job in enumerate(wanted):
            body = self.bodies.get(job)
            if body is None:
                missing.append(job)
                continue
            size = len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if maps and self.batch_bytes_max is not None and carried + size > self.batch_bytes_max:
                rest = wanted[index:]
                break
            maps.append(json.loads(json.dumps(body)))
            carried += size
            self.batched.append(job)
        return 200, {}, {"maps": maps, "missing": missing, "rest": rest}

    def _home(self, key: str) -> str:
        group = self.members.get(key)
        return group if group in {g["id"] for g in self.groups} else DEFAULT_GROUP

    def _sync_wait(self) -> Optional[int]:
        """Seconds to the end of this minute when the key is past `sync_per_minute` syncs in it — else None."""
        if self.sync_per_minute is None:
            return None
        now = self.minute_clock()
        minute, count = self._sync_minute
        count = count + 1 if int(now // 60) == minute else 1
        self._sync_minute = (int(now // 60), count)
        return math.ceil(60 - now % 60) if count > self.sync_per_minute else None

    def _named(self, name: str) -> List[str]:
        """The ids of the groups with this name — compared as the server does (NFKC, case-folded)."""
        fold = lambda text: unicodedata.normalize("NFKC", text).casefold()   # noqa: E731
        return sorted(g["id"] for g in self.groups if fold(g["name"]) == fold(name))

    def _scope(self, group: str) -> Optional[set]:
        """The group (`default`, an id, or a name one group alone has) and its subgroups; None when there is no such
        group (a name more than one group has is answered before — `_sync`)."""
        ids = {g["id"] for g in self.groups}
        wanted = DEFAULT_GROUP if group in ("default", DEFAULT_GROUP) else group
        if wanted not in ids:
            named = self._named(group)
            if len(named) != 1:
                return None
            wanted = named[0]
        found, todo = {wanted}, [wanted]
        while todo:
            parent = todo.pop()
            for g in self.groups:
                if g["parent_id"] == parent and g["id"] not in found:
                    found.add(g["id"])
                    todo.append(g["id"])
        return found

    def first_lists(self) -> List[Dict[str, str]]:
        """The target (`group` or `pages`) of every first-list request, in order."""
        return [{k: v for k, v in r.query.items() if k in ("group", "pages")} for r in self.seen("/v1/sdk/sync")
                if "group" in r.query or "pages" in r.query]

    def change_syncs(self) -> int:
        """Change requests (`since` a change cursor, no target)."""
        return len([r for r in self.seen("/v1/sdk/sync") if "group" not in r.query and "pages" not in r.query])

    def _sync(self, since: Optional[str], group: Optional[str] = None,
              pages: Optional[str] = None) -> Tuple[int, Dict[str, str], Any]:
        """`GET /v1/sdk/sync` — a target's pages with their group and current map head; then what changed in the whole
        drawer (a new current map · only the group or alias · deleted: `map: null`). The group tree on the first answer
        and when its revision changed. Cut at `page_size` lines; `sync_after_seconds` on every answer."""
        tree = {"revision": self.rev, "groups": [dict(g) for g in self.groups]}
        if not since:
            started, offset, rev, first = self.seq, 0, self.rev, True
        else:
            pieces = since.split("-")
            if len(pieces) != 5 or pieces[0] not in ("page", "after") or pieces[1] != str(self.epoch):
                return 400, {}, {"code": "bad_request"}
            first = pieces[0] == "page"
            started, offset, rev = int(pieces[2]), int(pieces[3]), int(pieces[4])
        if first:
            ids = [p for p in (pages or "").split(",") if p.strip()]
            if (group is None) == (not ids):
                return 400, {}, {"code": "bad_request"}
            if len(set(ids)) > self.page_ids_max:
                return 422, {}, {"code": "validation_failed"}
            if group is not None and group not in ("default", DEFAULT_GROUP) \
                    and group not in {g["id"] for g in self.groups} and len(self._named(group)) > 1:
                return 400, {}, {"code": "group_ambiguous", "detail": {"groups": self._named(group)}}
            scope = self._scope(group) if group is not None else None
            if group is not None and scope is None:
                return 400, {}, {"code": "bad_request"}
            keys = sorted((k for k, ln in self.pages.items() if ln["map"] is not None
                           and (scope is None or self._home(k) in scope) and (not ids or ln["page_id"] in ids)),
                          key=lambda k: (self.pages[k]["map"]["extracted_at"], k), reverse=True)[offset:]
        else:
            moved = {k: seq for k, seq in self.member_changes.items() if seq > started}
            mapped = {k: seq for k, seq in self.changes.items() if seq > started}
            keys = sorted(set(moved) | set(mapped), key=lambda k: max(moved.get(k, 0), mapped.get(k, 0)))
        lines = [dict(self._with_spares(self.pages[key]), group_id=self._home(key)) for key in keys[:self.page_size]]
        answer: Dict[str, Any] = {"pages": lines}
        if self.sync_after is not None:
            answer["sync_after_seconds"] = self.sync_after
        if first and offset == 0 or not first and rev != self.rev:
            answer["groups"] = tree
        done = len(lines) == len(keys)
        if first:
            position = offset + len(lines)
            answer["next_cursor"] = None if done else f"page-{self.epoch}-{started}-{position}-{rev}"
            answer["resume_cursor"] = f"after-{self.epoch}-{started}-0-{rev}" if done else None
        else:
            last = max(max(self.member_changes.get(k, 0), self.changes.get(k, 0)) for k in keys[:len(lines)]) \
                if lines else started
            answer["next_cursor"] = None if done else f"after-{self.epoch}-{last}-0-{self.rev}"
            answer["resume_cursor"] = f"after-{self.epoch}-{last}-0-{self.rev}" if done else None
        return 200, {}, answer


#: Where the SDK waits (`sleep`) and reads the clock (`time` · `monotonic` · the UTC time it gives out).
WAITS = ("olssigo.wire.sleep", "olssigo.rebuilding.sleep")
CLOCKS = {"time": ("olssigo.maps.time", "olssigo.wire.time"),
          "monotonic": ("olssigo.wire.monotonic",)}
UTC_CLOCKS = ("olssigo.client.utc_now", "olssigo.rebuilding.utc_now")


def no_sleep(case: Any) -> mock.MagicMock:
    """One mock for every place the SDK waits — the test sees the waits asked for (`call_args_list`)."""
    fake = mock.MagicMock()
    for target in WAITS:
        patcher = mock.patch(target, fake)
        patcher.start()
        case.addCleanup(patcher.stop)
    return fake


def waited_out(sleep: mock.MagicMock, seconds: float) -> bool:
    """Some wait asked for honours a server's `Retry-After` of `seconds`: no sooner, and at most the spread later."""
    return any(seconds <= c.args[0] <= seconds * (1 + settings.RETRY_JITTER) for c in sleep.call_args_list)


def past(interval: Optional[float] = None) -> float:
    """Seconds after a sync by which the next one is due however the spread fell: `interval` (the server's
    `sync_after_seconds`; the settings' interval when not given) at its longest (`settings.SYNC_JITTER`), and one
    more."""
    interval = settings.SYNC_INTERVAL_SECONDS if interval is None else interval
    return interval * (1 + settings.SYNC_JITTER) + 1


def later(case: Any, seconds: float) -> None:
    """The SDK's clocks run `seconds` ahead from now on, for the rest of the test."""
    import time as real
    for name, targets in CLOCKS.items():
        now = getattr(real, name)() + seconds
        for target in targets:
            patcher = mock.patch(target, return_value=now)
            patcher.start()
            case.addCleanup(patcher.stop)
    utc = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    for target in UTC_CLOCKS:
        patcher = mock.patch(target, return_value=utc)
        patcher.start()
        case.addCleanup(patcher.stop)
