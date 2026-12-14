"""The 0.4 calls on top of the 0.5 surface — for the tests that check the machinery underneath (loading, syncing,
spares, reading, rebuilding), written before the surface changed. Test-only: the SDK has none of this.

`Kit(api_key, …)` takes the 0.4 settings and turns them into `Rules`; `read(html, url, map=…)` finds the loaded page
(or reads a map file) and calls `page.read`; `maps()` loads and returns one line per page; `rebuild(browser, map=…)`
reads the captured page and calls `reading.rebuild`. Results are the 0.5 ones (`Reading`, `RebuildResult`)."""

from __future__ import annotations

from collections import abc
from datetime import timedelta
from enum import Enum
from typing import Any, Dict, Iterator, List, Mapping, Optional

from olssigo import Olssigo, Page, Rules, RebuildRules, settings
from olssigo.constants import Adopt
from olssigo.page_key import find
from olssigo.reader import Node
from olssigo.response import map_address


class AutoReplace(str, Enum):
    """0.4's `auto_replace`."""
    NEVER = "never"
    ALWAYS = "always"
    SAME_KEYS = "same_keys"


_ADOPT = {AutoReplace.NEVER: Adopt.NEVER, AutoReplace.ALWAYS: Adopt.ALWAYS, AutoReplace.SAME_KEYS: Adopt.IF_CORE_KEPT,
          False: Adopt.NEVER, True: Adopt.ALWAYS, "never": Adopt.NEVER, "always": Adopt.ALWAYS,
          "same_keys": Adopt.IF_CORE_KEPT}
_UNSET = object()


class Line(Node):
    """A 0.4 `maps()` line: the page's facts as keys and attributes, and the `Page` itself (`line.page`)."""

    def to_dict(self) -> Dict[str, Any]:
        out = {k: v for k, v in self.items() if not k.startswith("_")}
        last = out.get("last_rebuild")
        out["last_rebuild"] = last.to_dict() if hasattr(last, "to_dict") else last
        return out


def _line(page: Page) -> Line:
    last = page.last_rebuild
    line = Line(url=page.url, page_id=page.id, page_key=page.page_key, map_id=page.map_id,
                job_id=page._line.get("job_id"), alias=page.name, extracted_at=page._line.get("extracted_at"),
                group=page.group, last_rebuild=last)
    dict.__setitem__(line, "_page", page)
    return line


class Kit:
    """0.4's `Olssigo(...)`: the connection plus the read and rebuild settings, as one `Rules` for every page."""

    def __init__(self, api_key: str, *, base_url: Optional[str] = None, cache: Any = None, transport: Any = None,
                 timeout: Optional[float] = None, spares: bool = True,
                 pagination: bool = True, list_headers: bool = True, thresholds: Any = None,
                 auto_replace: Any = AutoReplace.NEVER, wait: float = 0.0,
                 rebuild_every: Any = timedelta(seconds=settings.REBUILD_EVERY_SECONDS),
                 retry_unrepaired_every: Any = timedelta(seconds=settings.RETRY_UNFIXED_EVERY_SECONDS),
                 core: Any = (), rebuilds: bool = True) -> None:
        self.olssigo = Olssigo(api_key, base_url=base_url, cache=cache, transport=transport, timeout=timeout)
        self._settings = dict(spares=spares, pagination=pagination, list_headers=list_headers, thresholds=thresholds,
                              auto_replace=auto_replace, wait=wait, rebuild_every=rebuild_every,
                              retry_unrepaired_every=retry_unrepaired_every, core=core, rebuilds=rebuilds)
        self.rules = self._rules()
        self._sets: List[Any] = []

    def _rules(self, **over: Any) -> Rules:
        s = dict(self._settings, **{k: v for k, v in over.items() if v is not None})
        rebuild = RebuildRules(adopt=_ADOPT[s["auto_replace"]], every=s["rebuild_every"],
                               retry_unfixed_every=s["retry_unrepaired_every"], wait_seconds=s["wait"]) \
            if s["rebuilds"] else None
        return Rules(core=s["core"], spares=s["spares"], pagination=s["pagination"], list_headers=s["list_headers"],
                     thresholds=s["thresholds"], rebuild=rebuild)

    def __getattr__(self, name: str) -> Any:
        inner = self.__dict__.get("olssigo")
        if inner is not None and name.startswith("_") and name not in ("_settings", "_sets"):
            return getattr(inner, name)
        raise AttributeError(name)

    @property
    def base_url(self) -> str:
        return self.olssigo.base_url

    def spare_maps(self, map: Any) -> List[Dict[str, Any]]:
        """Copies of the page's spare map files, newest first (what loading kept)."""
        import json
        from olssigo.maps import Map
        page = self.page(map)
        found = self.olssigo._map_of(page)[0] if page is not None and page._client is not None else None
        if not isinstance(found, Map):
            return []
        spares = [self.olssigo._maps.spare_map(found, head["map_id"], head) for head in found.spares]
        return [json.loads(json.dumps(s.raw)) for s in spares if s is not None]

    # ── what 0.4 had ──
    @property
    def cache(self) -> Any:
        return self.olssigo.cache

    @property
    def _maps(self) -> Any:
        return self.olssigo._maps

    @property
    def _wire(self) -> Any:
        return self.olssigo._wire

    def maps(self, *, group: Optional[str] = None, page_ids: Any = None) -> List[Line]:
        found = self.olssigo.group(group, rules=self.rules) if page_ids is None or group is not None \
            else self.olssigo.pages(page_ids, rules=self.rules)
        self._sets.append(found)
        out = _Lines(_line(p) for p in found)
        out.events = list(found.events)
        return out

    def page(self, given: Any, rules: Optional[Rules] = None) -> Optional[Page]:
        """The loaded page `given` names — a line, a `Page`, a Page ID, a name, a map id, an address — or a map file."""
        rules = rules or self.rules
        if isinstance(given, Page):
            return given
        if isinstance(given, Line):
            return _with(given["_page"], rules)
        if isinstance(given, Mapping) and ("meta" in given or "extract" in given):
            return Page.from_map(given, rules=rules)
        pages = [p for s in self._sets for p in s]
        for p in reversed(pages):
            if isinstance(given, str) and given in (p.id, p.name, p.map_id):
                return _with(p, rules)
        if isinstance(given, str) and given.lower().startswith(("http://", "https://")):
            latest = {p.id: p for p in pages}
            lines = [{"key": p.page_key, "url": map_address(p.page_key, p.url),
                      "extracted_at": p._line.get("extracted_at"), "_page": p} for p in latest.values()]
            found = find(given, lines).page
            if found is not None:
                return _with(found["_page"], rules)
        return None

    def read(self, html: Any, url: Optional[str] = None, *, map: Any = None, status: Optional[int] = None,
             headers: Any = None, final_url: Optional[str] = None, rendered: bool = False, page_no: int = 1,
             units: Any = None, spares: Optional[bool] = None, pagination: Optional[bool] = None,
             list_headers: Optional[bool] = None, thresholds: Any = None) -> Any:
        rules = self._rules(spares=spares, pagination=pagination, list_headers=list_headers, thresholds=thresholds)
        page = self.page(map if map is not None else url, rules)
        if page is None and final_url:
            page = self.page(final_url, rules)
        if page is None:
            from olssigo.results import no_map
            return no_map(url, f"no map for {url or map}", page_no)
        return page.read(html, url=url, page_no=page_no, units=units, status=status, headers=headers,
                         final_url=final_url, rendered=rendered)

    def rebuild(self, browser: Any, *, map: Any = None, url: Optional[str] = None, units: Any = None,
                force: bool = False, auto_replace: Any = None, wait: Optional[float] = None) -> Any:
        rules = self._rules(auto_replace=auto_replace, wait=wait)
        where = url or (browser.get("url") if isinstance(browser, Mapping)
                        else getattr(browser, "url", None) or getattr(browser, "current_url", None))
        page = self.page(map if map is not None else where, rules)
        if page is None:
            raise LookupError(f"no loaded page for {map or where!r}")
        html = browser.get("html") if isinstance(browser, Mapping) else None
        reading = page.read(html if isinstance(html, (str, bytes)) else _UNREAD, url=where or page.url, rendered=True)
        shot = browser if isinstance(browser, Mapping) else _Shot(browser, page)
        return reading.rebuild(shot, units=units, force=force)

    def adopt(self, result: Any) -> Any:
        return result.adopt()

    def revert(self, map: Any) -> Any:
        page = self.page(map)
        if page is None:
            from olssigo.errors import RevertRefused
            raise RevertRefused("no such page", "not_found")
        back = page.revert()
        line = _line(back)
        line["events"] = []
        return line

    def schema(self, map: Any) -> Any:
        page = self.page(map)
        return page.scan if page is not None else None

    def fetch_plan(self, map: Any) -> Any:
        page = self.page(map)
        return page.hints if page is not None else None

    def map(self, map: Any) -> Any:
        page = self.page(map)
        return page.map if page is not None else None

    def capture_script(self, map: Any) -> Any:
        page = self.page(map)
        return page.capture_script() if page is not None else None


class _Shot(abc.Mapping):
    """0.4's `rebuild(browser)`: the user's own capture (`page.capture_script()` run in the browser), taken the first
    time the SDK looks at it — a rebuild that is skipped never captures."""

    def __init__(self, browser: Any, page: Any) -> None:
        self._browser, self._page = browser, page
        self._got: Optional[Dict[str, Any]] = None

    def _data(self) -> Dict[str, Any]:
        if self._got is None:
            script = self._page.capture_script()
            if callable(getattr(self._browser, "evaluate", None)):
                out = self._browser.evaluate(script)
            else:
                out = self._browser.execute_script("return " + script)
            self._got = dict(out)
        return self._got

    def __getitem__(self, key: str) -> Any:
        return self._data()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data())

    def __len__(self) -> int:
        return len(self._data())


#: What 0.4's `rebuild(browser)` stood for when the browser gives no HTML to read first: a page that is there (big
#: enough not to look like a block screen) and that the map no longer reads — `stale`.
_UNREAD = "<html><body>" + "<div><p>moved</p></div>" * 500 + "</body></html>"


class _Lines(list):
    events: List[Any]


def _with(page: Page, rules: Rules) -> Page:
    """The same page read by other rules (a 0.4 call's own settings)."""
    if page.rules == rules:
        return page
    return Page(page._client, page._line, rules, raw=page._raw)
