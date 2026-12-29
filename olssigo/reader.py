"""`read(html, map, url)`: extract records from HTML you fetched with a map, and judge whether the map still fits.
The result converts to plain JSON (`to_dict()`, `to_json()`).
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple, Union, cast

from olssigo import engine, page_key, response, settings
from olssigo.clock import parse_utc, utc_text
from olssigo.advice import challenge_marks
from olssigo.errors import UnknownMapVersion
from olssigo.observe import baseline_of, observed
from olssigo.pagination import page_url
from olssigo.events import Event, Handler, emit
from olssigo.response import classify
from olssigo.place import UnitPlace, unit_place
from olssigo.signals import roles_of, unit_signals
from olssigo.constants import Area
from olssigo.problems import Problem
from olssigo.rules import Rules, switch_fields
from olssigo.verdict import BLOCKED_STATUS, Core, core_for, judge, vendors_seen, worst

FORMAT = "olssigo.read/1"
#: The map format this SDK reads (its newest version is `settings.MAP_VERSION_MAX`).
MAP_FORMAT = "olssigo-map"
#: Failures that mean nothing of the unit is on the page.
_NOTHING = {"list_not_found", "no_records", "record_not_found"}
#: A unit with one of these reads the page.
_READS = ("ok", "degraded")


class Node(dict):
    """A JSON object you can also read with attributes (`result.page.verdict`)."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None


def _node(value: Any) -> Any:
    if isinstance(value, dict):
        return Node((k, _node(v)) for k, v in value.items())
    if isinstance(value, list):
        return [_node(v) for v in value]
    return value


def _plain(value: Any) -> Any:
    if not isinstance(value, dict) and callable(getattr(value, "to_dict", None)):
        return value.to_dict()
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


class Document(Node):
    """A JSON answer of the SDK: `to_dict()` gives plain JSON types, `to_json()` the text."""

    def to_dict(self) -> Dict[str, Any]:
        return _plain({k: v for k, v in self.items() if not k.startswith("_")})

    def to_json(self, **kwargs: Any) -> str:
        kwargs.setdefault("ensure_ascii", False)
        return json.dumps(self.to_dict(), **kwargs)


def document(value: Mapping[str, Any]) -> Document:
    return Document(_node(dict(value)))


class Result(Document):
    """One read: `page` (address, map id, verdict, vendors seen, what plain HTML could not honour), `lists` (boxes
    and rows of `fields` and `actions`) and `records` (single records)."""

    def flat(self, unit: Optional[str] = None) -> List[Dict[str, Any]]:
        """Flat rows with the browser extension's download columns, each led by `list_key`. `unit` keeps one unit."""
        out: List[Dict[str, Any]] = []
        for key, rows in self["_flat"].items():
            if unit is not None and key != unit:
                continue
            out.extend(dict({"list_key": key}, **row) for row in rows)
        return out


def _raw_map(the_map: Any) -> Mapping[str, Any]:
    raw = getattr(the_map, "raw", the_map)
    if not isinstance(raw, Mapping):
        raise TypeError("the map must be a map of Olssigo or the map file as a dict")
    return raw


def _check_version(raw: Mapping[str, Any]) -> None:
    meta = raw.get("meta") or {}
    version = meta.get("version")
    if meta.get("format") != MAP_FORMAT or not isinstance(raw.get("extract"), Mapping):
        raise ValueError("not an Olssigo map file (meta.format · extract)")
    if not isinstance(version, int) or isinstance(version, bool):
        raise ValueError("the map's meta.version is not a whole number")
    if version > settings.MAP_VERSION_MAX:
        raise UnknownMapVersion(too_new(version))


def too_new(version: Any) -> str:
    """The reason for a map newer than this SDK reads."""
    return f"this map is version {version}; this SDK reads up to {settings.MAP_VERSION_MAX} — upgrade olssigo"


def newer_version(raw: Mapping[str, Any]) -> Optional[int]:
    """The map file's version when it is newer than this SDK reads, else None."""
    version = (raw.get("meta") or {}).get("version")
    if isinstance(version, int) and not isinstance(version, bool) and version > settings.MAP_VERSION_MAX:
        return version
    return None


def _retry_after(headers: Optional[Mapping[str, str]]) -> Optional[float]:
    for name, value in (headers or {}).items():
        if isinstance(name, str) and name.lower() == "retry-after":
            try:
                return float(str(value).strip())
            except ValueError:
                return None
    return None


#: Row columns read from a list's headers — left out of the result with `headers=False`.
_HEADER_COLUMNS = ("_list_title", "_list_href", "_list_name")


def _header_column(key: str) -> bool:
    return key == "_list_name" or key.startswith(_HEADER_COLUMNS[:2])


def has_pagination(raw: Mapping[str, Any]) -> bool:
    """Whether the map has a pager to leave out: a list's `paginations`, or a set baseline's."""
    lists = (raw.get("extract") or {}).get("lists") or []
    units = ((raw.get("meta") or {}).get("baseline") or {}).get("units") or {}
    return any(isinstance(lst, Mapping) and lst.get("paginations") for lst in lists) or \
        any(isinstance(b, Mapping) and "paginations" in b for b in units.values())


def without_pagination(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """A copy of the map without its pagers: every list's `paginations` emptied (nothing to find on the page) and
    every set baseline's `paginations` (`meta.baseline.units.<set>.paginations`) dropped (nothing to compare — no
    "pager gone"). The map itself is left as it is."""
    out = dict(raw)
    extract = dict(raw.get("extract") or {})
    extract["lists"] = [dict(lst, paginations=[]) if isinstance(lst, Mapping) else lst
                        for lst in extract.get("lists") or []]
    out["extract"] = extract
    meta = raw.get("meta") or {}
    baseline = meta.get("baseline") if isinstance(meta, Mapping) else None
    if isinstance(baseline, Mapping) and isinstance(baseline.get("units"), Mapping):
        units = {k: ({n: v for n, v in b.items() if n != "paginations"} if isinstance(b, Mapping) else b)
                 for k, b in baseline["units"].items()}
        out["meta"] = dict(meta, baseline=dict(baseline, units=units))
    return out


def _found_in(page: Any, extract: Mapping[str, Any]) -> bool:
    """Whether any unit of `extract` finds a record on the page — only asked whether the HTML came whole."""
    for unit in engine.units_of(extract):
        if unit.sets and engine.table_result(page, engine.run_unit(page, unit)).get("error_kind") not in _NOTHING:
            return True
    return False


def unit_keys(raw: Mapping[str, Any]) -> List[str]:
    """The list keys of the units the map reads, in its order — a unit turned off in the extension, one with nothing to
    run (no record selector or no field left on) or one without a key is not one."""
    return [u.key for u in engine.units_of(raw.get("extract") or {}) if u.sets and isinstance(u.key, str) and u.key]


def unrepaired_at(set_ids: Iterable[Any], baselines: Mapping[str, Any]) -> Optional[str]:
    """When a rebuild last could not fix this unit (`unrepaired_at` of its sets' baselines — the latest, `…Z`), or
    None. It changes no verdict."""
    marks = [parse_utc(b.get("unrepaired_at")) for b in (baselines.get(i) for i in set_ids) if isinstance(b, Mapping)]
    found = [m for m in marks if m is not None]
    return utc_text(max(found)) if found else None


def replaces_of(set_ids: Iterable[Any], baselines: Mapping[str, Any]) -> Optional[str]:
    """The key of the unit this one took the place of (`replaces` of its sets' baselines) — a rebuild added it because
    it could not fix that one; None for any other unit."""
    keys = (b.get("replaces") for b in (baselines.get(i) for i in set_ids) if isinstance(b, Mapping))
    return next((k for k in keys if isinstance(k, str) and k), None)


def only_units(raw: Mapping[str, Any], keys: Iterable[str]) -> Dict[str, Any]:
    """A copy of the map with only the units `keys` (list keys): its other lists and single records, and their
    baselines (`meta.baseline.units.<set>`), dropped — so the verdict, reasons, advice, rows and pagers come from
    those units alone. The map itself is left as it is; a key it does not have is simply not there."""
    keep = set(keys)
    out = dict(raw)
    extract = dict(raw.get("extract") or {})
    lists = [lst for lst in extract.get("lists") or [] if isinstance(lst, Mapping) and lst.get("key") in keep]
    records = [rec for rec in extract.get("records") or [] if isinstance(rec, Mapping) and rec.get("key") in keep]
    extract["lists"], extract["records"] = lists, records
    out["extract"] = extract
    ids = {s.get("set_id") for lst in lists for s in lst.get("sets") or [] if isinstance(s, Mapping)}
    ids |= {rec.get("record_id") for rec in records}
    meta = raw.get("meta") or {}
    baseline = meta.get("baseline") if isinstance(meta, Mapping) else None
    if isinstance(baseline, Mapping) and isinstance(baseline.get("units"), Mapping):
        units = {k: b for k, b in baseline["units"].items() if k in ids}
        out["meta"] = dict(meta, baseline=dict(baseline, units=units))
    return out


def _unit_name(run: engine.Run, headers: bool = True) -> Optional[str]:
    for s in run.unit.sets:
        if s.raw.get("renamed") and s.raw.get("name"):
            return s.raw["name"]
    if run.unit.kind != "list" or not headers:
        return None
    if run.name:
        return run.name
    for box in run.kept:
        if box.meta.get("_list_name"):
            return cast(str, box.meta["_list_name"])
    return None


def link_keys_of(fields: Iterable[Mapping[str, Any]]) -> List[str]:
    """Keys of the link columns (live fields of type URL or read from `href`), checked by `link_not_address`."""
    out: List[str] = []
    for f in fields:
        if f.get("off") or not f.get("key"):
            continue
        if (f.get("type") == "URL" or f.get("attr") == "href") and f["key"] not in out:
            out.append(f["key"])
    return out


def _pagination(unit: engine.Unit, table: Mapping[str, Any], url: str) -> Optional[Dict[str, Any]]:
    slots = unit.pagers
    if not slots:
        return None
    kind = next((p.get("kind") for p in slots if p.get("kind")), None)
    pattern = next((p.get("url_pattern") for p in slots if p.get("url_pattern")), None)
    selector = next((p.get("next_selector") for p in slots if p.get("next_selector")), None)
    pager = next((p for p in (table.get("pagers") or []) if p), None) if "error_kind" not in table else None
    pages = [{"n": x["n"], "url": x["href"] or page_url(pattern, x["n"], url)}
             for x in (pager or {}).get("pages") or []]
    nxt_url = (pager or {}).get("next")
    if nxt_url is None and pattern and pager and pager.get("current"):
        nxt_url = page_url(pattern, pager["current"] + 1, url)
    return {"kind": kind, "current": (pager or {}).get("current"),
            "next": {"url": nxt_url, "selector": selector} if (nxt_url or selector) else None,
            "pages": pages}


def read(html: Union[str, bytes], the_map: Any, url: str, *, status: Optional[int] = None,
         headers: Optional[Mapping[str, str]] = None, final_url: Optional[str] = None, page_no: int = 1,
         rendered: bool = False,
         on_event: Optional[Handler] = None, thresholds: Optional[Mapping[str, float]] = None,
         pagination: bool = True, list_headers: bool = True,
         elsewhere: Optional[Callable[[], Mapping[str, Any]]] = None, rules: Optional[Rules] = None) -> Result:
    """Read `html` (fetched from `url`) with `the_map`.

    - `html`: text or bytes (decoded by BOM, then the Content-Type charset, `<meta charset>`, the map's charset, UTF-8).
    - `status`, `headers`: the response, if known (404/410 gone, 500/502/504 unavailable, 403/429/503 blocked);
      headers add bot-protection evidence and `Retry-After`.
    - `final_url`: where redirects ended; landing on a page other than the map's is `moved`.
    - `page_no`: page of a paged list; from page 2 on, record counts are not compared with the scan.
    - `rendered`: the HTML came from a browser (or you know that it is the whole page), so it is never
      `needs_browser`, and the page's size is compared with the map's rendered page — pass `True` for browser HTML, so
      a block screen of a script-drawn page is `blocked`.
    - `on_event`: your event handler for this read (default: the `olssigo` logger).
    - `thresholds`: overrides of `olssigo.settings.REISSUE_THRESHOLDS`.
    - `pagination=False`: read without the map's pagers (no `pagination`, no "pager gone"); `list_headers=False`: leave
      the list headers out of the result (the verdict and the rows are the same). Both are named in `read_without`.
    - From `page_no` 2 on, an address on the map page's base (host and path) is the same page — no `other_page`.
    - `elsewhere`: for a map cut to some units — gives the `extract` of the units left out. Asked only when the units
      read find no record anywhere and that alone would make the page `needs_browser`: a record in one of them
      means the HTML came whole. Nothing else of them is read.
    - `rules`: what counts (`core`) and which fields are on (`Rules`) — fields are switched on a copy of the map.

    A unit a rebuild could not fix (`unrepaired_at`) keeps its own verdict. While it does not read, the page's comes
    from the other units but is `degraded` at best, with `needs_rescan` (`_Units.page_word`).
    """
    raw = _raw_map(the_map)
    _check_version(raw)
    raw = switch_fields(raw, rules)
    if not pagination and has_pagination(raw):
        raw = without_pagination(raw)
    handler = on_event or getattr(the_map, "on_event", None)
    meta: Dict[str, Any] = raw.get("meta") or {}
    map_page: Dict[str, Any] = raw.get("page") or {}
    fetch: Any = map_page.get("fetch") if isinstance(map_page.get("fetch"), Mapping) else {}
    page = engine.load(html, url, headers, fetch.get("charset"))
    vendors, scripts, after = _evidence(html, page.doc, headers, fetch, status, rendered)
    # The response is judged first: gone, unavailable and moved are not the map's problem, so every unit gets that
    # word instead of a verdict from the rules.
    response_word, response_reasons = classify(status, url, final_url, map_page.get("key"), map_page.get("url"))
    units = _Units(page, meta, map_page, after, dict(settings.REISSUE_THRESHOLDS, **(thresholds or {})), page_no,
                   (response_word, response_reasons), list_headers, rules.core_spec if rules else None)
    if not pagination:
        units.read_without.append("pagination")
    for unit in engine.units_of(raw["extract"]):
        units.read(unit)
    if not list_headers:
        units.read_without.append("list_headers")
    verdict, needs_rescan = (response_word, False) if response_word else units.page_word()
    needs_browser = not rendered and units.needs_browser(scripts)
    if needs_browser and elsewhere is not None and units.nothing_everywhere and False not in units.raw_flags \
            and _found_in(page, elsewhere()):
        units.nothing_everywhere = False             # a unit not read has records: the HTML came whole
        needs_browser = units.needs_browser(scripts)
    mine = response.map_address(map_page.get("key"), map_page.get("url"))
    same = page_key.fits(mine, page.url) if mine else None
    if same is False and page_no >= 2 and page_key.page_base(mine) == page_key.page_base(page.url):
        same = True                                   # another page of the list, its address made by the script
    known = set(((map_page.get("network") or {}).get("antibot") or {}).get("vendors") or [])
    new_vendors = [v for v in vendors if v not in known]
    result = Result(_node({
        "format": FORMAT, "sdk": _sdk_version(),
        "page": {"url": page.url, "map_id": units.map_id, "same_page": same, "page_no": page_no, "verdict": verdict,
                 "needs_browser": needs_browser,
                 "needs_rescan": needs_rescan and not needs_browser and verdict in ("degraded", "stale"),
                 "vendors_seen": vendors, "read_without": units.read_without,
                 "challenge_marks": challenge_marks(page.doc)},
        "lists": units.lists, "records": units.records,
    }))
    dict.__setitem__(result, "_flat", units.flat)
    dict.__setitem__(result, "_roles", units.roles)
    dict.__setitem__(result, "_places", units.places)
    dict.__setitem__(result, "_fit", response_word or units.fit_word())
    for event in units.events(page.url, map_page, same, new_vendors, verdict):
        emit(handler, event)
    return result


def _evidence(html: Union[str, bytes], doc: Any, headers: Optional[Mapping[str, str]], fetch: Mapping[str, Any],
              status: Optional[int], rendered: bool = False) -> Tuple[List[str], bool, Dict[str, Any]]:
    """(bot-protection vendors seen, whether the page has scripts, response facts for the verdict). The page's size is
    its body and the elements below it, as the map's `raw_elements` · `rendered_elements` count them (parsed as a
    browser with scripting on parses: `<noscript>` content is text, so a page with markup in `<noscript>` counts a few
    elements fewer than the map's raw count — never more)."""
    text = html if isinstance(html, str) else None
    if text is None:
        from olssigo.charset import decode
        text = decode(cast(bytes, html), headers, fetch.get("charset"))[0]
    srcs = [e.attrs["src"] for e in doc.elements if e.name == "script" and "src" in e.attrs]
    scripts = any(e.name == "script" for e in doc.elements)
    vendors = vendors_seen(srcs, text, headers)
    after: Dict[str, Any] = {"network": {"antibot": {"detected": bool(vendors) or status in BLOCKED_STATUS,
                                                     "vendors": vendors}}}
    fetched: Dict[str, Any] = {"rendered": rendered}
    if status is not None:
        fetched["status"] = status
    body = doc.first("body")
    if body is not None:
        fetched["elements"] = body.end - body.order + 1
    after["fetch"] = fetched
    return vendors, scripts, after


class _Units:
    """The units of one read, each judged set by set, and what they say about the whole page."""

    def __init__(self, page: Any, meta: Mapping[str, Any], map_page: Mapping[str, Any], after: Mapping[str, Any],
                 limits: Mapping[str, float], page_no: int, response_word: Tuple[Optional[str], List[str]],
                 headers: bool = True, core: Optional[Core] = None) -> None:
        self.page, self.map_page, self.after, self.limits, self.page_no = page, map_page, after, limits, page_no
        self.headers = headers
        self.core = core
        self.response_word, self.response_reasons = response_word
        self.baselines = ((meta.get("baseline") or {}).get("units") or {})
        self.unit_access: Any = map_page.get("units") if isinstance(map_page.get("units"), Mapping) else {}
        self.map_id = meta.get("id")
        self.lists: List[Dict[str, Any]] = []
        self.records: List[Dict[str, Any]] = []
        self.flat: Dict[str, List[Dict[str, Any]]] = {}
        self.roles: Dict[str, Dict[str, Optional[str]]] = {}   # unit → field → role (not in the JSON)
        self.places: Dict[str, Optional[UnitPlace]] = {}       # unit → where it was at the scan (not in the JSON)
        self.viewport = (map_page.get("identity") or {}).get("viewport") \
            if isinstance(map_page.get("identity"), Mapping) else None
        self.words: List[str] = []
        self.keys: List[str] = []
        self.marked: List[bool] = []                # per unit: a rebuild could not fix it (`unrepaired_at`)
        self.replaces: List[Optional[str]] = []     # per unit: the unit it took the place of (`replaces`)
        self.has_core: List[bool] = []              # per unit: it has a core field
        self.warnings: List[Event] = []
        self.raw_flags: List[Any] = []
        self.held: List[bool] = []                  # per set the scan did not find in the plain HTML: this HTML has it
        self.nothing_everywhere = True
        self.baseline_had_records = False
        self.empty_scopes: List[bool] = []          # per set: the list's box matched but holds no records
        self.read_without: List[str] = []

    def read(self, unit: Any) -> None:
        run = engine.run_unit(self.page, unit)
        table = engine.table_result(self.page, run)
        single = unit.kind == "record"
        word, problems, outside, unit_core, unit_bases, unit_counts = self._judge(unit, run, table, single)
        marked = unrepaired_at([s.id for s in unit.sets], self.baselines)
        replaces = replaces_of([s.id for s in unit.sets], self.baselines)
        self.keys.append(unit.key)
        self.words.append(word)
        self.marked.append(marked is not None)
        self.replaces.append(replaces)
        self.has_core.append(self.core is not None and any(f["key"] in self.core.fields
                                                           for s in unit.sets for f in s.fields))
        if table.get("error_kind") not in _NOTHING:
            self.nothing_everywhere = False
        rows = table.get("rows") or []
        self.flat[unit.key] = rows if self.headers else [{k: v for k, v in row.items() if not _header_column(k)}
                                                         for row in rows]
        signals = unit_signals([s.raw for s in unit.sets], unit_bases, unit_counts, table, rows, single)
        self.roles[unit.key] = roles_of(unit.sets)
        self.places[unit.key] = unit_place([s.id for s in unit.sets], self.baselines, self.viewport)
        judged = {"problems": problems, "outside_core": outside, "core": unit_core}
        if single:
            values = {f["key"]: rows[0].get(f["key"]) for f in unit.sets[0].fields} if rows else None
            self.records.append({"key": unit.key, "name": _unit_name(run, self.headers), "verdict": word,
                                 **judged, "unrepaired_at": marked, "replaces": replaces,
                                 "row": {"fields": values, "actions": (table.get("row_actions") or [[]])[0]}
                                 if rows else None,
                                 "signals": signals})
            return
        self._list(unit, run, table, rows, word, judged, signals, marked, replaces)

    def _judge(self, unit: Any, run: Any, table: Mapping[str, Any], single: bool) -> Tuple[
            str, List[Problem], List[Problem], List[str], List[Dict[str, Any]], List[Optional[int]]]:
        """Judge each set against its own baseline: (word, problems, problems outside the core, the core that applied —
        its field keys then areas, baselines, counts). A response word (`gone` · `unavailable` · `moved`) gives its
        problems with no kind — the verdict says it."""
        unit_words: List[str] = []
        problems: List[Problem] = []
        outside: List[Problem] = []
        unit_bases: List[Dict[str, Any]] = []
        unit_counts: List[Optional[int]] = []
        core = core_for(self.core, [f["key"] for s in unit.sets for f in s.fields])
        for s in unit.sets:
            base = baseline_of(self.baselines.get(s.id) or {}, s.raw)
            obs = observed(self.page.doc, s.raw, None if single else unit.list, single, table,
                           engine.set_observation(run, s))
            unit_bases.append(base)
            unit_counts.append(obs.get("match_count" if single else "record_count"))
            if self.response_word:
                word = self.response_word
                found = [Problem(None, Area.RESPONSE, r) for r in self.response_reasons]
                kept: List[Problem] = []
            else:
                got = judge(base, obs, self.map_page, self.after, self.limits, single,
                            counts_records=self.page_no < 2, core=core)
                word, found, kept = got.word, got.problems, got.outside
            texts = {p.text for p in problems}
            for p in found:
                if p.text not in texts:
                    texts.add(p.text)
                    problems.append(dataclasses.replace(p, unit=unit.key))
            for p in kept:
                if p.text not in texts and p.text not in {o.text for o in outside}:
                    outside.append(dataclasses.replace(p, unit=unit.key))
            unit_words.append(word)
            access: Any = self.unit_access.get(s.id) if isinstance(self.unit_access.get(s.id), Mapping) else {}
            self.raw_flags.append(access.get("in_raw_html"))
            count = "match_count" if single else "record_count"
            if access.get("in_raw_html") is False:
                was, now = base.get(count), obs.get(count)
                self.held.append(word == "ok" and was is not None and now is not None
                                 and now >= was * self.limits["record_ratio_low"])
            self.empty_scopes.append(not single and (obs.get("list_count") or 0) > 0 and obs.get("record_count") == 0)
            if base.get("match_count" if single else "record_count") != 0:
                self.baseline_had_records = True
        applied = [] if core is None else sorted(core.fields) + sorted(a.value for a in core.areas)
        return self.response_word or worst(unit_words), problems, outside, applied, unit_bases, unit_counts

    def page_word(self) -> Tuple[str, bool]:
        """The page's word, and whether a unit no rebuild could fix is missing from it (`needs_rescan`).

        The word is the worst of the units, but a marked one (`unrepaired_at`) that does not read makes the page
        `degraded`, not `stale` — the rest can be used, and the page is not whole. Two do not count: a unit that
        replaced one that reads again and does not read itself, and a marked one with no core field while another unit
        has one. No unit left to count: the worst of them all."""
        reading = {k for k, w in zip(self.keys, self.words, strict=True) if w in _READS}
        counted: List[str] = []
        missing = False
        for word, marked, replaces, core in zip(self.words, self.marked, self.replaces, self.has_core, strict=True):
            if word in _READS or not (marked or replaces in reading):
                counted.append(word)
            elif replaces not in reading and word == "stale" and (core or not any(self.has_core)):
                missing = True
        if not counted:
            return worst(self.words), missing
        return worst(counted + ["degraded"] if missing else counted), missing

    def fit_word(self) -> str:
        """How well the map itself fits the page, for choosing among a page's maps: the worst of the units with no
        mark — every unit marked: of them all."""
        steady = [w for w, m in zip(self.words, self.marked, strict=True) if not m]
        return worst(steady if steady else self.words)

    def _list(self, unit: Any, run: Any, table: Mapping[str, Any], rows: List[Dict[str, Any]], word: str,
              judged: Mapping[str, Any], signals: Any, marked: Optional[str], replaces: Optional[str]) -> None:
        if unit.visible_only and "visible_only" not in self.read_without:
            self.read_without.append("visible_only")
        fields = [f for s in unit.sets for f in s.fields]
        not_addresses = engine.links_not_addresses(cast(List[Mapping[str, Any]], rows), link_keys_of(fields),
                                                   self.page.url, settings.LINKS_NOT_ADDRESSES_SHARE)
        if not_addresses:
            self.warnings.append(Event("link_not_address", self.map_id, tuple(not_addresses), unit.key))
        boxes: List[Dict[str, Any]] = []
        headers_of = list(unit.list.get("headers") or [])
        for box in run.kept:
            box_rows = []
            for row, s, acts in zip(box.rows, box.row_sets, box.row_actions, strict=False):
                box_rows.append({"fields": {f["key"]: row.get(f["key"]) for f in s.fields}, "actions": acts})
            head: Dict[str, Any] = {}
            for sfx, h in (unit.meta if self.headers else ()):
                head[str(headers_of.index(h))] = {"text": box.meta.get(f"_list_title{sfx}"),
                                                  "href": box.meta.get(f"_list_href{sfx}")}
            boxes.append({"id": box.identity, "headers": head, "rows": box_rows})
        self.lists.append({"key": unit.key, "name": _unit_name(run, self.headers), "verdict": word,
                           **judged, "unrepaired_at": marked, "replaces": replaces,
                           "boxes": boxes, "pagination": _pagination(unit, table, self.page.url),
                           "links_not_addresses": not_addresses, "signals": signals})

    def needs_browser(self, scripts: bool) -> bool:
        """Whether the records are missing only because of how the HTML was fetched: a set the scan did not find in the
        plain HTML is not in this HTML either (it does not read `ok`, or has fewer than `record_ratio_low` of the
        scan's records), or every box is present but empty on a page with scripts. A redesign whose boxes are gone
        stays `stale`."""
        if False in self.raw_flags:
            return not all(self.held)
        if any(f is None for f in self.raw_flags) and self.nothing_everywhere and self.baseline_had_records \
                and self.words:
            return True
        return bool(self.nothing_everywhere and self.baseline_had_records and self.empty_scopes
                    and all(self.empty_scopes) and scripts)

    def events(self, url: str, map_page: Mapping[str, Any], same: Optional[bool], new_vendors: List[str],
               verdict: str) -> List[Event]:
        """The read's events, each (kind, unit) once."""
        warnings = list(self.warnings)
        if same is False:
            warnings.insert(0, Event("other_page", self.map_id, (f"{url} is not {map_page.get('key')}",)))
        if self.read_without:
            warnings.append(Event("read_without", self.map_id, tuple(self.read_without)))
        if new_vendors and verdict != "blocked":
            warnings.append(Event("vendor_seen", self.map_id, tuple(new_vendors)))
        out, sent = [], set()
        for w in warnings:
            if (w.kind, w.unit) not in sent:
                sent.add((w.kind, w.unit))
                out.append(w)
        return out


def _sdk_version() -> str:
    from olssigo import __version__
    return __version__
