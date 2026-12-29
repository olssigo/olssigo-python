"""`PageSet` (the pages `olssigo.group()` · `olssigo.pages()` loaded, with the `Rules` they are read by) and `Page` (one
page you scanned: its address, the hints for fetching it, what the scan saw, and `read()`)."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Tuple, Union

from olssigo.events import Event
from olssigo import page_key
from olssigo.errors import ServerUnavailable
from olssigo.plan import FetchHints, ScanFacts, fetch_hints_of, scan_of
from olssigo.response import map_address
from olssigo.constants import BuildStatus
from olssigo.results import BuildResult, LastRebuild, Reading, RebuildResult
from olssigo.rules import Rules, switch_fields

__all__ = ["PageSet", "Page"]


def _rules(rules: Any) -> Rules:
    if rules is None:
        return Rules()
    if not isinstance(rules, Rules):
        raise TypeError(f"rules is Rules(...), not {type(rules).__name__}")
    return rules


def _text(value: Any) -> Optional[str]:
    if isinstance(value, bytes):
        return value.decode("latin-1")
    return value if isinstance(value, str) else None


def source_of(source: Any) -> Dict[str, Any]:
    """What `read()` takes, told apart by its shape (no package is imported): HTML (text or bytes), a requests ·
    httpx response, a Scrapy response, a Playwright sync page or a Selenium driver."""
    if isinstance(source, (str, bytes)):
        return {"html": source}
    if hasattr(source, "status_code") and (hasattr(source, "content") or hasattr(source, "text")):   # requests · httpx
        body = getattr(source, "content", None)
        return {"html": body if isinstance(body, (bytes, str)) else source.text, "status": source.status_code,
                "headers": {str(k): str(v) for k, v in dict(getattr(source, "headers", {}) or {}).items()},
                "final_url": str(source.url) if getattr(source, "url", None) else None, "rendered": False}
    if hasattr(source, "body") and hasattr(source, "status") and isinstance(source.body, bytes):  # Scrapy
        raw = getattr(source, "headers", {}) or {}
        headers = {}
        for k in list(raw.keys()) if hasattr(raw, "keys") else []:
            value = raw.get(k)
            headers[_text(k) or str(k)] = _text(value[0] if isinstance(value, list) and value else value) or ""
        return {"html": source.body, "status": source.status, "headers": headers, "final_url": str(source.url),
                "rendered": False}
    if callable(getattr(source, "content", None)) and isinstance(getattr(source, "url", None), str):  # Playwright
        return {"html": source.content(), "final_url": source.url, "rendered": True}
    if isinstance(getattr(source, "page_source", None), str):                                       # Selenium
        return {"html": source.page_source, "final_url": getattr(source, "current_url", None), "rendered": True}
    raise TypeError("read() takes the HTML (text or bytes), a requests · httpx · Scrapy response, a Playwright sync "
                    f"page or a Selenium driver — not {type(source).__name__}")


class Page:
    """One page you scanned, as `olssigo.group()` · `olssigo.pages()` loaded it (or `Page.from_map()`).

    - `id` (Page ID, `pg_…`) · `name` (the name you gave it in the extension; None without one) · `url` (its saved
      address) · `page_key` · `map_id` (its current map) · `group` · `last_rebuild` (`LastRebuild` — when the SDK last
      rebuilt it, from any machine) · `rules` (what it is read by).
    - Before you fetch: `hints` (`FetchHints` — fetch with a browser? which window, what to wait for) · `scan`
      (`ScanFacts` — its units and fields as your rules turn them on and off) · `map` (a copy of its map file).
    - `read(…)` → `Reading`. `capture_script()` · `revert()` for rebuilding.
    No call sends a request but `reading.rebuild()`, `result.adopt()` and `revert()`."""

    def __init__(self, client: Any, line: Mapping[str, Any], rules: Rules, raw: Optional[Mapping[str, Any]] = None):
        self._client = client
        self._line = dict(line)
        self.rules = rules
        self._raw = raw

    @classmethod
    def from_map(cls, map: Mapping[str, Any], *, rules: Optional[Rules] = None, url: Optional[str] = None) -> "Page":
        """A page from a map file (the JSON), read with no server — for tests and maps you keep yourself. Nothing is
        rebuilt (`rebuild_skip.reason` is `offline`); a map newer than this SDK reads raises `UnknownMapVersion`."""
        from olssigo.reader import _check_version
        if not isinstance(map, Mapping):
            raise TypeError(f"map is the map file as a dict, not {type(map).__name__}")
        _check_version(map)
        page = map.get("page") or {}
        meta = map.get("meta") or {}
        line = {"url": url or page.get("url"), "page_id": None, "page_key": page.get("key"),
                "map_id": meta.get("id"), "job_id": None, "alias": None, "extracted_at": None, "group": None,
                "last_rebuild": None}
        return cls(None, line, _rules(rules), raw=json.loads(json.dumps(map)))

    # ── who it is ──
    @property
    def id(self) -> Optional[str]:
        return self._line.get("page_id")

    @property
    def name(self) -> Optional[str]:
        return self._line.get("alias")

    @property
    def url(self) -> Optional[str]:
        return self._line.get("url")

    @property
    def page_key(self) -> Optional[str]:
        return self._line.get("page_key")

    @property
    def map_id(self) -> Optional[str]:
        return self._client._current_map_id(self) if self._client is not None else self._line.get("map_id")

    @property
    def group(self) -> Optional[str]:
        return self._line.get("group")

    @property
    def last_rebuild(self) -> Optional[LastRebuild]:
        return self._client._last_rebuild(self) if self._client is not None else None

    # ── before you fetch ──
    @property
    def hints(self) -> Optional[FetchHints]:
        """How the page was fetched when its map was made; None when this SDK has no map of it it can read."""
        if self._client is None:
            return fetch_hints_of(self._raw or {}, self.url, pagination=self.rules.pagination)
        return self._client._hints(self)

    @property
    def scan(self) -> Optional[ScanFacts]:
        """What the scan saw — each unit and its fields, on or off as your rules turn them; None without a map."""
        if self._client is None:
            return scan_of(switch_fields(self._raw or {}, self.rules), list_headers=self.rules.list_headers,
                           pagination=self.rules.pagination)
        return self._client._scan(self)

    @property
    def map(self) -> Optional[Dict[str, Any]]:
        """A copy of the page's current map file (JSON) as the server keeps it; None when it is not loaded."""
        if self._client is None:
            return json.loads(json.dumps(self._raw))
        return self._client._map_copy(self)

    # ── reading ──
    def read(self, source: Any, *, url: Optional[str] = None, page_no: int = 1, units: Optional[Any] = None,
             status: Optional[int] = None, headers: Optional[Mapping[str, str]] = None,
             final_url: Optional[str] = None, rendered: Optional[bool] = None) -> Reading:
        """Read what you fetched with this page's map and its rules. No request is sent.

        - `source`: the HTML (text, or bytes — decoded by BOM, Content-Type, `<meta charset>`, then UTF-8), or what your
          fetch gave: a requests · httpx · Scrapy response (body, status, headers, final address) or a Playwright sync
          page · Selenium driver (the drawn page — `rendered`). The keywords give or override those facts.
        - `url`: the address you fetched — default: the page's (or the response's). Give `reading.next_page` here
          with `page_no=2` and up for the next pages; from page 2 on, record counts are not compared with the scan.
        - `units`: read only these units (keys of `page.scan.units`) — the others are not in the verdict or the rows.
        - `rendered`: the HTML came from a browser — its size is compared with the map's drawn page."""
        got = source_of(source)
        given = {"status": status, "headers": headers, "final_url": final_url, "rendered": rendered}
        got.update({k: v for k, v in given.items() if v is not None})
        where = url or (got.get("final_url") if page_no > 1 else None) or self.url or got.get("final_url") or ""
        if not isinstance(page_no, int) or isinstance(page_no, bool) or page_no < 1:
            raise ValueError(f"page_no is 1 or more, not {page_no!r}")
        chosen = _units(units)
        if self._client is None:
            return _offline_read(self, got, where, page_no, chosen)
        return self._client._reading(self, got.get("html"), where, got.get("status"), got.get("headers"),
                                     got.get("final_url"), bool(got.get("rendered")), page_no, chosen)

    def capture_script(self) -> Optional[str]:
        """The capture script for `reading.rebuild()`: run it in your browser, on the page, with the window at
        `hints.viewport` — `tab.evaluate(script)` (Playwright, Puppeteer), `driver.execute_script("return " + script)`
        (Selenium) — and pass what it returns. It reads the page and leaves nothing behind in it. None without a map.
        No request is sent."""
        if self._client is None:
            return None
        return self._client._capture_script(self)

    def revert(self) -> "Page":
        """Undo the map the SDK rebuilt for this page — the previous one becomes current again — and return the page
        as it is now. Raises `RevertRefused` (`not_sdk_map` for a map made in the extension · `server_off` ·
        `not_found` · `offline` · `sdk_too_old`)."""
        from olssigo.errors import RevertRefused
        if self._client is None:
            raise RevertRefused("a page read from a map file has no server to revert on", "offline")
        return Page(self._client, self._client._revert(self), self.rules)

    def to_dict(self) -> Dict[str, Any]:
        last = self.last_rebuild
        return {"id": self.id, "name": self.name, "url": self.url, "page_key": self.page_key, "map_id": self.map_id,
                "group": self.group, "last_rebuild": last.to_dict() if last else None}

    def __repr__(self) -> str:
        return f"Page({self.name or self.id or self.url!r})"

    # ── for Reading · RebuildResult ──
    def _rebuild(self, reading: Reading, captured: Any, *, units: Any = None, force: bool = False) -> RebuildResult:
        if captured is None:
            raise ValueError("the capture script gave back nothing — was the browser on the page?")
        if not isinstance(captured, Mapping):
            raise TypeError(f"reading.rebuild() takes what page.capture_script() returned in your browser, not a "
                            f"{type(captured).__name__} — e.g. reading.rebuild(tab.evaluate(page.capture_script()))")
        if not isinstance(force, bool):
            raise TypeError(f"force is True or False, not {type(force).__name__}")
        if self._client is None:
            from olssigo.constants import RebuildReason, RebuildStatus
            return RebuildResult(RebuildStatus.SKIPPED, reason=RebuildReason.OFFLINE, _page=self)
        return self._client._rebuild(self, reading, captured, _units(units), force)

    def _adopt(self, result: RebuildResult) -> RebuildResult:
        return self._client._adopt(self, result)


def _capture_of(captured: Any) -> Mapping[str, Any]:
    """What `pages.capture_script()` gave in the browser: its text, or what your code already read of it."""
    if captured is None:
        raise ValueError("the capture script gave back nothing — was the browser on the page?")
    if not isinstance(captured, (str, Mapping)):
        raise TypeError("pages.build() takes what pages.capture_script() returned in your browser, not a "
                        f"{type(captured).__name__}")
    try:
        shot = json.loads(captured) if isinstance(captured, str) else captured
    except ValueError:
        shot = None
    if not isinstance(shot, Mapping) or not isinstance(shot.get("nodes"), list) or \
            not isinstance(shot.get("page"), Mapping):
        raise ValueError("captured must be what pages.capture_script() returned — page.capture_script() is for "
                         "reading.rebuild()")
    return shot


def _listed(urls: Any) -> List[str]:
    if isinstance(urls, (str, bytes, Mapping)) or not isinstance(urls, Iterable):
        raise TypeError(f"urls is a list of addresses, not {type(urls).__name__}")
    return list(urls)


def _units(units: Any) -> Optional[Tuple[str, ...]]:
    """`units=`: None (every unit), else the unit keys — given as keys, `ScanUnit`s or `UnitReading`s."""
    if units is None:
        return None
    if isinstance(units, (str, bytes, Mapping)) or not hasattr(units, "__iter__"):
        raise TypeError(f"units is a list of unit keys (or of page.scan.units), not {type(units).__name__}")
    keys: List[str] = []
    for u in units:
        k = getattr(u, "key", u)
        if not isinstance(k, str) or not k:
            raise TypeError(f"units holds unit keys (text), ScanUnit or UnitReading — not {u!r}")
        if k not in keys:
            keys.append(k)
    if not keys:
        raise ValueError("units is empty — give the unit keys to read (page.scan.units), or leave it out")
    return tuple(keys)


def _offline_read(page: Page, got: Mapping[str, Any], url: str, page_no: int,
                  chosen: Optional[Tuple[str, ...]]) -> Reading:
    """Read with a map file: the current map only (no spares, no server)."""
    from olssigo import reader
    from olssigo.constants import RebuildReason
    from olssigo.results import RebuildSkip, reading_of
    raw: Mapping[str, Any] = page._raw or {}
    rules = page.rules
    if chosen is not None:
        have = reader.unit_keys(raw)
        missing = [k for k in chosen if k not in have]
        if missing:
            raise ValueError(f"units: {missing[0]!r} is not a unit this map reads — pick from page.scan.units "
                             "(a unit turned off in the extension is not there)")
        raw = reader.only_units(raw, chosen)
    seen: List[Event] = []
    result = reader.read(got.get("html") or "", raw, url, status=got.get("status"), headers=got.get("headers"),
                         final_url=got.get("final_url"), page_no=page_no, rendered=bool(got.get("rendered")),
                         on_event=seen.append, thresholds=rules.thresholds.to_dict() if rules.thresholds else None,
                         pagination=rules.pagination, list_headers=rules.list_headers, rules=rules)
    reading = reading_of(result, status=got.get("status"), headers=got.get("headers"), page_key=page.page_key,
                         rendered=bool(got.get("rendered")), final_url=got.get("final_url"),
                         read_units=list(chosen) if chosen is not None else None)
    dict.__setitem__(reading, "_page", page)
    reading["rebuild_skip"] = RebuildSkip(RebuildReason.OFFLINE)
    reading["events"] = seen
    return reading


class PageSet:
    """The pages one `olssigo.group()` or `olssigo.pages()` loaded, with the `rules` they are read by — `for page in
    pages`, `len(pages)`. `refresh()` learns what changed in the extension; `find(url)` the pages an address belongs
    to; `missing(urls)` · `capture_script()` · `build()` · `build_status(urls)` make first maps from code; `events` what
    loading did (`cached_maps` · `map_not_loaded` · `throttled` · `map_refreshed` …)."""

    def __init__(self, client: Any, target: Tuple[str, Any], rules: Rules) -> None:
        self._client = client
        self._target = target
        self.rules = rules
        self._pages: List[Page] = []
        self.events: List[Event] = []
        self._ask = False                         # a map was made since the last load — the next one asks at once
        self.refresh()

    def refresh(self) -> "PageSet":
        """Ask the server what changed (new scans, rescans, edits, deleted pages, pages moved between groups) — only
        once the interval the server gives has passed (kept in the cache folder, shared by processes), then only for
        what changed. After a `build()` that made a map it asks at once. The rules stay. Returns this set."""
        self.events = self._load(self._ask)
        return self

    def _load(self, now: bool) -> List[Event]:
        lines, events = self._client._load(self._target, now)
        self._pages, self._ask = [Page(self._client, line, self.rules) for line in lines], False
        return events

    def find(self, url: str) -> Tuple[Page, ...]:
        """The pages of this set that `url` is — none, one, or several. Of the pages on the address's path, those whose
        saved address fits it with the most pairs (every page on the path when none fits), most recently extracted
        first. Which of several is the page is your call — the SDK never picks one."""
        if not isinstance(url, str) or not url:
            raise TypeError(f"url is an address, not {url!r}")
        lines = [{"key": p.page_key, "url": map_address(p.page_key, p.url),
                  "extracted_at": p._line.get("extracted_at"), "_page": p} for p in self._pages]
        return tuple(line["_page"] for line in page_key.find(url, lines).candidates)

    # ── first maps from code ──
    def missing(self, urls: Iterable[str]) -> List[str]:
        """The addresses of `urls` to make a map for: this set has no page for them, and none is being made. As you gave
        them, in your order. The same address is the same host, path and query pairs (their order, `www.` and empty
        values aside); a page number (`page=2`) does not make another. An address given twice comes once, an empty line
        not at all; what is no address comes back too.

        An address sent with `build()` within a day, from any machine, is left out while its map is being made, and when
        nothing was found on it: `build_status()` says which, the log how many. One that `failed` comes at once again.

        When one has no page the server is asked, even within the sync interval — another machine or the extension may
        have made it (the set has it then, and `events` gains what that load did). With no answer the pages already
        loaded are used."""
        left = [url for url, page in self._found(_listed(urls)).items() if page is None]
        if not left:
            return left
        kind, group = self._target
        sent = self._sent(group) if kind == "group" else {}
        self.events = self.events + self._load(True)
        left = [url for url, page in self._found(left).items() if page is None]
        told = {url: sent.get(page_key.address_id(url) or "", (None,))[0] for url in left}
        out = [status for status in told.values() if status in (BuildStatus.PENDING, BuildStatus.NOTHING_FOUND)]
        if out:
            each = ", ".join(f"{out.count(status)} {status}" for status in sorted(set(out)))
            self._client._warning(f"missing: left out {len(out)} without a map that were sent within a day ({each}) — "
                                  "pages.build_status(urls) has each")
        return [url for url in left if told[url] not in out]

    def _sent(self, group: str) -> Dict[str, Tuple[BuildStatus, Optional[int]]]:
        """What was sent to `group` within a day. Nothing when the server does not answer: your script goes on, and one
        sent again is not made again."""
        try:
            return self._client._builds_sent(group)
        except ServerUnavailable as err:
            self._client._warning(f"what was sent within a day is not known: {err}")
            return {}

    def _found(self, urls: Iterable[str]) -> Dict[str, Optional[Page]]:
        """Each address once, the first as given, with its page — None when the set has none."""
        saved: Dict[Optional[str], List[Tuple[Page, List[str]]]] = {}
        for page in self._pages:
            address = map_address(page.page_key, page.url)
            saved.setdefault(page_key.page_base(address), []).append((page, page_key.pairs(address)))
        out: Dict[str, Tuple[str, Optional[Page]]] = {}
        for url in urls:
            if not isinstance(url, str):
                raise TypeError(f"urls holds addresses (text), not {url!r}")
            if not url.strip():
                continue
            base, mine = page_key.page_base(url), page_key.pairs(url)
            here = saved.get(base, []) if base is not None else []
            found = next((page for page, theirs in here if self._same(page, theirs, mine)), None)
            out.setdefault(page_key.address_id(url) or url.strip(), (url, found))
        return dict(out.values())

    def _same(self, page: Page, saved: List[str], given: List[str]) -> bool:
        """The pairs given are the page's — but for the page number its saved address leaves out."""
        if not set(saved) <= set(given):
            return False
        more = [pair.partition("=")[0] for pair in given if pair not in saved]
        return not more or set(more) <= set(self._client._page_params(page))

    def capture_script(self) -> str:
        """The capture script for `build()`: run it in your browser, on the page, in a window of 1440×900 or the like —
        `tab.evaluate(script)` (Playwright, Puppeteer), `driver.execute_script("return " + script)` (Selenium) — and
        give `build()` the text (JSON) it returns. Besides what `page.capture_script()` collects for a rebuild it asks
        the site for robots.txt, and scrolls the window to the bottom once and back. It leaves nothing behind in the
        page. No request to Olssigo."""
        return self._client._build_script()

    def build(self, captured: Union[str, Mapping[str, Any]], *, url: str, force: bool = False) -> BuildResult:
        """Send `url` to have its first map made from `captured` — what `pages.capture_script()` returned, run in your
        browser on that page — and return once the server has taken it: `pending`. The map is made on the server and
        goes into this set's group; `build_status()` tells how far it is, and the next load brings it in. It costs what
        a scan costs, and needs "Allow the SDK to make and rebuild maps" on in the console. The HTML is not sent.

        Nothing is sent (`skipped`) for a page the set already has, one that did not answer 200, another page than
        `url`, one with nothing on it, or one with too many nodes. The same address in the same group is made once,
        however many machines send it: sent again, it gives the earlier one's result for 0 credits. The server keeps a
        few of your pages in line; with the line full this call waits for a place, for ten minutes at most (then
        `skipped`, `busy`). What happens to one page is never an exception: only a wrong key, group or argument is.

        `force=True` sends an address again within a day of `nothing_found`, and spends the credits again. For the same
        page the model gives the same answer — it helps only when the page has changed.

        `build()` measures what a scan in the extension measures by default. Two things differ:
        https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#pagehints"""
        group, shot = self._group(), _capture_of(captured)
        if not isinstance(url, str) or not url.strip():
            raise TypeError(f"url is the address you opened, not {url!r}")
        if not isinstance(force, bool):
            raise TypeError(f"force is True or False, not {type(force).__name__}")
        exists = any(page is not None for page in self._found([url]).values())
        result = self._client._build(shot, url, group, exists, force)
        self._ask = self._ask or result.status is BuildStatus.CREATED
        return result

    def build_status(self, urls: Iterable[str]) -> List[BuildResult]:
        """What became of the addresses of `urls` sent with `build()` within a day, from any machine: a `BuildResult`
        for each, in your order — `pending` (being made), `created`, `nothing_found` or `failed`, and the `credits` it
        spent. What the screen was (`title` …) is told only by `build()`. An address not sent within a day has none.
        With no answer from the server the list is empty, and the log says so. After a `created` the set does not have
        yet, `refresh()` asks at once."""
        found = self._found(_listed(urls))
        sent = self._sent(self._group())
        told = {url: sent[who] for url, who in ((url, page_key.address_id(url)) for url in found) if who in sent}
        self._ask = self._ask or any(status is BuildStatus.CREATED and found[url] is None
                                     for url, (status, _) in told.items())
        return [BuildResult(status, url=url, credits=credits) for url, (status, credits) in told.items()]

    def _group(self) -> str:
        kind, group = self._target
        if kind != "group":
            raise ValueError("these pages were loaded by Page ID — load the group the map goes into: olssigo.group(…)")
        return group

    def __iter__(self) -> Iterator[Page]:
        return iter(list(self._pages))

    def __len__(self) -> int:
        return len(self._pages)

    def __getitem__(self, index: Union[int, slice]) -> Any:
        return self._pages[index]

    def __repr__(self) -> str:
        kind, what = self._target
        return f"PageSet({kind}={what!r}, pages={len(self._pages)})"
