"""Reading a page with a map, following the read rules shared with the browser extension.

`run_map()` gives, for every list or single record the map runs, its rows, observations, boxes and pagers, or a failure.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple, Union

from olssigo import charset, urls
from olssigo.dom import Document, Element, parse
from olssigo.links import link_identity
from olssigo.measure import CONSTANT_MIN_COUNT, box_hash, value_shape, value_steps
from olssigo.selector import SELF, InvalidSelector, Selector, compile
from olssigo.text import collapse, hidden_elements, md_of, raw_text, text_of

Value = Union[None, str, List[Any], Dict[str, Optional[str]]]


# ── the page ────────────────────────────────────────────────────────────────────────────────────────────────────

class Page:
    """A parsed page: the tree, its address (as the browser shows it), the base for relative addresses, the encoding."""

    def __init__(self, doc: Document, url: str, codec: str) -> None:
        self.doc = doc
        self.url = urls.normalize(url) or url
        self.encoding = charset.query_encoding(codec)
        self.base = self.url
        for e in doc.elements:
            if e.name == "base" and "href" in e.attrs:
                self.base = urls.resolve(e.attrs["href"], self.url, self.encoding) or self.url
                break

    def address(self, value: str) -> str:
        """An attribute's address resolved against the base — the attribute text itself when it cannot be resolved."""
        if value == "":
            return self.base
        got = urls.resolve(value, self.base, self.encoding)
        return value if got is None else got

    def href_of(self, e: Element) -> Optional[str]:
        value = e.attrs.get("href")
        return None if value is None else self.address(value)

    def src_of(self, e: Element) -> Optional[str]:
        value = e.attrs.get("src")
        return None if not value else self.address(value)

    def web_link(self, value: str) -> Optional[str]:
        """For md links: the resolved address when it is http(s), else None."""
        got = urls.resolve(value.strip(), self.base, self.encoding)
        return got if got and got.startswith(("http:", "https:")) else None


def load(html: Union[str, bytes], url: str, headers: Optional[Mapping[str, str]] = None,
         map_charset: Optional[str] = None) -> Page:
    if isinstance(html, bytes):
        text, codec = charset.decode(html, headers, map_charset)
    else:
        text, codec = html, "utf-8"
    return Page(parse(text), url, codec)


# ── units (rule 1) ──────────────────────────────────────────────────────────────────────────────────────────────

def _set_number(s: Mapping[str, Any]) -> Tuple[int, str]:
    m = re.search(r"(\d+)$", str(s.get("set_id") or ""))
    return (int(m.group(1)) if m else 1 << 30, str(s.get("set_id") or ""))


def _live(parts: Any) -> List[Mapping[str, Any]]:
    return [p for p in (parts or []) if isinstance(p, Mapping) and not p.get("off")]


def kinds_of(f: Mapping[str, Any]) -> List[str]:
    """A field's kinds (rule 19): `title` (role title), `link` (type URL or attr href), `image` (IMAGE or attr src)."""
    out = []
    if f.get("role") == "title":
        out.append("title")
    if f.get("type") == "URL" or (f.get("attr") or "text") == "href":
        out.append("link")
    if f.get("type") == "IMAGE" or f.get("attr") == "src":
        out.append("image")
    return out


class RunSet:
    """One set (or the single record) as it runs: its record selector, live value fields, named actions, and for each
    kind its records must have (`required_kinds` — rule 19) the fields of that kind, turned-off ones too."""

    def __init__(self, unit: Mapping[str, Any], selector_key: str) -> None:
        self.raw = unit
        self.id = unit.get("set_id") or unit.get("record_id")
        self.record_selector = unit.get(selector_key)
        self.fields = [f for f in _live(unit.get("fields")) if f.get("key")]
        every = [f for f in (unit.get("fields") or []) if isinstance(f, Mapping) and f.get("key") and f.get("selector")]
        kinds = [k for k in (unit.get("required_kinds") or []) if isinstance(k, str)]
        self.kinds = [spot for spot in ([f for f in every if k in kinds_of(f)] for k in kinds) if spot]
        taken = {f["key"] for f in self.fields}
        self.actions: List[Tuple[str, Optional[str]]] = []
        for a in _live(unit.get("actions")):
            key = a.get("key") or "action"
            name, n = key, 1
            while name in taken:
                n += 1
                name = f"{key}_{n}"
            taken.add(name)
            self.actions.append((name, a.get("selector")))


class Unit:
    def __init__(self, key: str, kind: str, sets: List[RunSet], list_raw: Optional[Mapping[str, Any]] = None) -> None:
        self.key = key
        self.kind = kind                      # "list" or "record"
        self.sets = sets
        self.list = list_raw or {}
        scoped = bool(self.list.get("list_selector"))
        self.list_selector = self.list.get("list_selector") if kind == "list" else None
        headers = [h for h in (self.list.get("headers") or []) if isinstance(h, Mapping)]
        all_headers = list(self.list.get("headers") or [])
        # Meta columns: every relative header with a selector, numbered among them.
        self.meta: List[Tuple[str, Mapping[str, Any]]] = []
        if kind == "list" and scoped:
            relative = [h for h in headers if h.get("relative") and h.get("selector")]
            for i, h in enumerate(relative):
                self.meta.append(("" if i == 0 else f"_{i}", h))
        # Name header: its text is the list's name on this page.
        self.name_header: Optional[Mapping[str, Any]] = None
        self.name_relative = False
        nh = self.list.get("name_header")
        if kind == "list" and isinstance(nh, int) and not isinstance(nh, bool) and 0 <= nh < len(all_headers):
            h = all_headers[nh]
            if isinstance(h, Mapping) and h.get("selector"):
                self.name_header = h
                self.name_relative = bool(scoped and h.get("relative"))
        # Box identity: the instance_key slot, only when it is read per box.
        self.identity: Optional[Tuple[Mapping[str, Any], str]] = None
        ik = self.list.get("instance_key")
        if kind == "list" and scoped and isinstance(ik, Mapping):
            slot = ik.get("slot")
            if isinstance(slot, int) and 0 <= slot < len(all_headers):
                h = all_headers[slot]
                if isinstance(h, Mapping) and h.get("relative") and h.get("selector"):
                    self.identity = (h, ik.get("attr") or "text")
        self.off: Set[str] = set()
        if self.identity is not None:
            for s in self.list.get("sets") or []:
                for h in (s.get("off_instances") or []) if isinstance(s, Mapping) else []:
                    if isinstance(h, str):
                        self.off.add(h)
        self.pagers = [p for p in (self.list.get("paginations") or [])
                       if kind == "list" and scoped and isinstance(p, Mapping) and p.get("relative") and p.get("selector")]  # noqa: E501
        self.visible_only = bool(self.list.get("visible_only")) if kind == "list" else False


def units_of(extract: Mapping[str, Any]) -> List[Unit]:
    out: List[Unit] = []
    for lst in extract.get("lists") or []:
        sets = [s for s in (lst.get("sets") or []) if isinstance(s, Mapping)]
        if not sets or all(s.get("off") for s in sets):
            continue
        runnable = [RunSet(s, "record_selector") for s in sorted(sets, key=_set_number) if not s.get("off")]
        runnable = [s for s in runnable if s.record_selector and s.fields]
        out.append(Unit(lst.get("key"), "list", runnable, lst))
    for rec in extract.get("records") or []:
        if not isinstance(rec, Mapping) or rec.get("off"):
            continue
        s = RunSet(rec, "selector")
        out.append(Unit(rec.get("key"), "record", [s] if s.record_selector and s.fields else []))  # type: ignore[arg-type]
    return out


# ── reading values (rule 6) ─────────────────────────────────────────────────────────────────────────────────────

def _sel(text: Optional[str]) -> Optional[Selector]:
    if not isinstance(text, str):
        return None
    try:
        return compile(text)
    except InvalidSelector:
        return None


def _targets(page: Page, record: Element, selector: Optional[str], many: bool) -> List[Element]:
    if selector == SELF:
        return [record]
    sel = _sel(selector)
    if sel is None:
        return []
    if many:
        return sel.select(page.doc, record)
    first = sel.first(page.doc, record)
    return [first] if first is not None else []


def _inside(doc: Document, element: Element, orders: Set[int]) -> Set[int]:
    return {o for o in orders if element.order < o <= element.end}


def _pair(page: Page, e: Element, f: Mapping[str, Any]) -> Optional[Dict[str, Optional[str]]]:
    doc = page.doc
    hidden = hidden_elements(doc, e, f.get("hidden_parts"))
    if f.get("pair_selector"):
        sel = _sel(f["pair_selector"])
        label = sel.first(doc, e) if sel else None
        if label is None:
            value = text_of(doc, e, hidden=hidden)
            return {"key": None, "value": value} if value else None
        cut = set(range(label.order, label.end + 1))
        value = collapse(raw_text(e, hidden | cut)) or collapse(raw_text(e, cut))
        if not value:
            return None
        key = text_of(doc, label, hidden=_inside(doc, label, hidden)) or None
        return {"key": key, "value": value}
    sel = _sel(f.get("pair_value_selector"))
    inner = sel.first(doc, e) if sel else None
    if inner is None:
        return None
    value = text_of(doc, inner, hidden=_inside(doc, inner, hidden))
    if not value:
        return None
    cut = set(range(inner.order, inner.end + 1))
    key = collapse(raw_text(e, hidden | cut)) or collapse(raw_text(e, cut))
    return {"key": key or None, "value": value}


def _one(page: Page, e: Element, f: Mapping[str, Any]) -> Value:
    attr = f.get("attr") or "text"
    if attr == "href":
        return page.href_of(e)
    if attr == "src":
        return page.src_of(e)
    if attr == "md":
        return md_of(page.doc, e, f.get("hidden_parts"), page.web_link)
    if f.get("pair_selector") or f.get("pair_value_selector"):
        if attr == "text":
            return _pair(page, e, f)
    if attr == "text":
        return text_of(page.doc, e, f.get("hidden_parts"))
    return None


def _empty(v: Value) -> bool:
    if v is None:
        return True
    if isinstance(v, str):
        return not v.strip()
    if isinstance(v, list):
        return not v
    return False


def read_value(page: Page, record: Element, f: Mapping[str, Any]) -> Value:
    many = bool(f.get("many"))
    found = _targets(page, record, f.get("selector"), many)
    if not found:
        return None
    if not many:
        return _one(page, found[0], f)          # found but empty text is "" — not null (rule 6)
    values = [v for v in (_one(page, e, f) for e in found) if not _empty(v)]
    if not values:
        return None
    if (f.get("attr") or "text") == "md":
        return "\n\n".join(values)  # type: ignore[arg-type]
    return values


# ── boxes, records, rows (rules 2–9) ────────────────────────────────────────────────────────────────────────────

def _is_row(page: Page, record: Element, s: RunSet, values: Mapping[str, Value]) -> bool:
    """Rules 7 and 19 — a record is a row when a value field has a value and, if the set names kinds its records must
    have, a field of one of those kinds has a value (turned-off fields are read for this only)."""
    if all(_empty(v) for v in values.values()):
        return False
    has = lambda f: not _empty(values[f["key"]] if f["key"] in values else read_value(page, record, f))  # noqa: E731
    return not s.kinds or any(has(f) for spot in s.kinds for f in spot)

def _first(page: Page, within: Optional[Element], selector: Optional[str]) -> Optional[Element]:
    sel = _sel(selector)
    return sel.first(page.doc, within) if sel else None


def _slot_href(page: Page, slot: Element) -> Optional[str]:
    if slot.name == "a" and "href" in slot.attrs:
        return page.href_of(slot)
    for e in page.doc.descendants(slot):
        if e.name == "a" and "href" in e.attrs:
            return page.href_of(e)
    return None


def _slot_text(page: Page, slot: Element, h: Mapping[str, Any]) -> str:
    return text_of(page.doc, slot, h.get("hidden_parts"))


class Box:
    def __init__(self, number: int, element: Optional[Element]) -> None:
        self.number = number
        self.element = element
        self.meta: Dict[str, Value] = {}
        self.identity: Optional[str] = None
        self.off = False
        self.rows: List[Dict[str, Value]] = []
        self.row_sets: List[RunSet] = []
        self.row_actions: List[List[str]] = []
        self.records: List[Tuple[Element, RunSet]] = []
        self.copy = False


class Run:
    """The result of running one unit: boxes with rows, or a failure."""

    def __init__(self, unit: Unit) -> None:
        self.unit = unit
        self.error: Optional[str] = None
        self.boxes: List[Box] = []
        self.matched = 0
        self.unreadable_sets = 0
        self.name: Optional[str] = None       # the name header's text read in the document (not per box)

    @property
    def live(self) -> List[Box]:
        return [b for b in self.boxes if not b.off]

    @property
    def kept(self) -> List[Box]:
        return [b for b in self.boxes if not b.off and not b.copy]

    def rows(self) -> List[Tuple[Dict[str, Value], RunSet, List[str]]]:
        out = []  # type: ignore[var-annotated]
        for b in self.kept:
            out.extend(zip(b.rows, b.row_sets, b.row_actions))  # noqa: B905 — the verdict code is left as it is
        return out


def _read_meta(page: Page, unit: Unit, box: Box) -> None:
    within = box.element
    for sfx, h in unit.meta:
        slot = _first(page, within, h.get("selector"))
        box.meta[f"_list_title{sfx}"] = _slot_text(page, slot, h) if slot is not None else None
        box.meta[f"_list_href{sfx}"] = _slot_href(page, slot) if slot is not None else None
    if unit.name_header is not None and unit.name_relative:
        slot = _first(page, within, unit.name_header.get("selector"))
        box.meta["_list_name"] = _slot_text(page, slot, unit.name_header) if slot is not None else None
    if unit.identity is not None:
        h, attr = unit.identity
        slot = _first(page, within, h.get("selector"))
        if slot is None:
            value = None
        elif attr == "href":
            value = _slot_href(page, slot)
        else:
            value = _slot_text(page, slot, h)
        box.identity = value if value else None
        box.meta["_list_key"] = value


def run_unit(page: Page, unit: Unit) -> Run:
    run = Run(unit)
    doc = page.doc
    if not unit.sets:
        run.error = "no_selectors"
        return run
    # Rule 2 — boxes.
    if unit.kind == "list" and unit.list_selector:
        try:
            scopes = compile(unit.list_selector).select(doc)
        except InvalidSelector:
            run.error = "invalid_list_selector"
            return run
        if not scopes:
            run.error = "list_not_found"
            return run
        run.boxes = [Box(i + 1, e) for i, e in enumerate(scopes)]
    else:
        run.boxes = [Box(1, None)]
    # Rule 3 — meta per box; boxes turned off keep their meta.
    for box in run.boxes:
        if box.element is not None:
            _read_meta(page, unit, box)
            if unit.identity is not None and box.identity and box_hash(box.identity) in unit.off:
                box.off = True
    if unit.name_header is not None and not unit.name_relative:
        slot = _first(page, None, unit.name_header.get("selector"))
        run.name = _slot_text(page, slot, unit.name_header) if slot is not None else None
    if not run.live:
        run.error = "all_turned_off"
        return run
    # Rule 4 — records.
    if unit.kind == "record":
        s = unit.sets[0]
        try:
            found = compile(s.record_selector).select(doc) if s.record_selector != SELF else []
        except InvalidSelector:
            run.error = "invalid_record_selector"
            return run
        if not found:
            run.error = "record_not_found"
            return run
        run.matched = len(found)
        run.boxes[0].records = [(found[0], s)]
    else:
        taken: Set[int] = set()
        compiled: List[Tuple[RunSet, Optional[Selector]]] = []
        for s in unit.sets:
            sel = _sel(s.record_selector)
            if sel is None:
                run.unreadable_sets += 1
            compiled.append((s, sel))
        for box in run.live:
            got: List[Tuple[Element, RunSet]] = []
            for s, sel in compiled:
                if sel is None:
                    continue
                for e in sel.select(doc, box.element):
                    if e.order not in taken:
                        taken.add(e.order)
                        got.append((e, s))
            got.sort(key=lambda x: x[0].order)
            # An element that holds a later one is dropped — the inner one is the real record.
            kept = [g for i, g in enumerate(got) if not (i + 1 < len(got) and g[0].contains(got[i + 1][0]))]
            box.records = kept
            run.matched += len(kept)
        if run.matched == 0:
            run.error = "invalid_record_selector" if run.unreadable_sets else "no_records"
            return run
    # Rules 6–8 — rows and the actions each record has.
    for box in run.live:
        for record, s in box.records:
            values = {f["key"]: read_value(page, record, f) for f in s.fields}
            if not _is_row(page, record, s, values):
                continue
            row: Dict[str, Value] = {}
            if unit.kind == "list" and unit.list_selector:
                row["_list"] = box.number  # type: ignore[assignment]
                row.update(box.meta)
            if run.name is not None or (unit.name_header is not None and not unit.name_relative):
                row["_list_name"] = run.name
            row.update(values)
            box.rows.append(row)
            box.row_sets.append(s)
            box.row_actions.append([name for name, sel in s.actions
                                    if sel == SELF or (_sel(sel) is not None and _sel(sel).first(doc, record) is not None)])  # type: ignore[union-attr]  # noqa: E501
    if not any(b.rows for b in run.live):
        run.error = "all_empty"
        return run
    # Rule 9 — copies of the same box (same identity, same rows) keep the first in document order.
    if unit.kind == "list" and unit.list_selector:
        seen: Dict[Tuple[str, str], int] = {}
        for box in run.live:
            if not box.identity:
                continue
            bundle = repr([{k: v for k, v in r.items() if k != "_list"} for r in box.rows])
            sig = (box.identity, bundle)
            if sig in seen:
                box.copy = True
            else:
                seen[sig] = box.number
    return run


# ── pagers (rule 10) ────────────────────────────────────────────────────────────────────────────────────────────

_NUMBER = re.compile(r"[0-9]{1,6}")
_ASCII_WS = " \t\n\f\r"
#: How many elements of a pager area are looked at for the current page's number.
PAGER_SCAN = 200


def _rel_next(e: Element) -> bool:
    rel = e.attrs.get("rel")
    return rel is not None and "next" in [t.lower() for t in rel.split()]


def _pager(page: Page, unit: Unit, box: Box) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """(an area was found, the box's pager or None)."""
    doc = page.doc
    areas: List[Tuple[Element, Mapping[str, Any]]] = []
    for p in unit.pagers:
        area = _first(page, box.element, p.get("selector"))
        if area is not None:
            areas.append((area, p))
    if not areas:
        return False, None
    hidden: Set[int] = set()
    for area, p in areas:
        hidden |= hidden_elements(doc, area, p.get("hidden_parts"))

    def number(e: Element) -> Optional[int]:
        t = text_of(doc, e, hidden=_inside(doc, e, hidden)).strip(_ASCII_WS)
        return int(t) if _NUMBER.fullmatch(t) else None

    candidates: List[Element] = []
    for area, p in areas:
        if p.get("links_selector"):
            sel = _sel(p["links_selector"])
            for e in (sel.select(doc, box.element) if sel else []):
                if e.name == "a" and (e is area or area.contains(e)):
                    candidates.append(e)
        else:
            if area.name == "a" and "href" in area.attrs:
                candidates.append(area)
            candidates.extend(e for e in doc.descendants(area) if e.name == "a" and "href" in e.attrs)
    if not candidates:
        return True, None
    pages: Dict[int, Optional[str]] = {}
    for e in candidates:
        n = number(e)
        if n is None or n in pages:
            continue
        href = page.href_of(e)
        if href is None:
            continue
        pages[n] = href
    numbers = sorted(pages)
    listed = [{"n": n, "href": pages[n]} for n in numbers]
    alive = True
    if len(listed) >= 2 and len({x["href"] for x in listed}) == 1:
        for x in listed:
            x["href"] = None
        alive = False
    current: Optional[int] = None
    if listed:
        low, high = numbers[0] - 1, numbers[-1] + 1
        for area, _p in areas:
            for e in doc.descendants(area)[:PAGER_SCAN]:
                if any(isinstance(c, Element) for c in e.children):
                    continue
                up, in_link = e, False
                while up is not None and up is not area.parent:
                    if up.name == "a" and "href" in up.attrs:
                        in_link = True
                        break
                    up = up.parent  # type: ignore[assignment]
                if in_link:
                    continue
                n = number(e)
                if n is not None and n not in pages and low <= n <= high:
                    current = n
                    break
            if current is not None:
                break
        if current is None and alive:
            here = [x["n"] for x in listed if x["href"] == page.url]
            if len(here) == 1:
                current = here[0]  # type: ignore[assignment]
    nxt: Optional[str] = None
    for area, _p in areas:
        for e in doc.descendants(area):
            if e.name == "a" and _rel_next(e) and (e.attrs.get("href") or "").strip(_ASCII_WS):
                nxt = page.href_of(e)
                break
        if nxt is not None:
            break
    if nxt is None and alive and current is not None and (current + 1) in pages:
        nxt = pages[current + 1]
    if not listed and nxt is None:
        return True, None
    return True, {"pages": listed, "current": current, "next": nxt}


# ── observations (rule 11) and the table's result shape ─────────────────────────────────────────────────────────

def _is_address(f: Mapping[str, Any]) -> bool:
    return f.get("attr") in ("href", "src") or f.get("type") == "IMAGE"


def _scalars(v: Value) -> List[str]:
    """A value's measurable texts — array elements one by one, a pair's value text."""
    if v is None:
        return []
    if isinstance(v, list):
        out: List[str] = []
        for x in v:
            out.extend(_scalars(x))
        return out
    if isinstance(v, dict):
        return [v["value"]] if v.get("value") else []  # type: ignore[list-item]
    return [v] if v.strip() else []


def _joined(v: Value) -> str:
    """A value as one text for "every row has the same value" (array elements joined with U+001F)."""
    if isinstance(v, list):
        return "\x1f".join(_scalars(v))
    if isinstance(v, dict):
        return v.get("value") or ""
    return v or ""


def _values(rows: List[Tuple[Dict[str, Value], RunSet, List[str]]], key: str) -> List[Value]:
    return [row.get(key) for row, _s, _a in rows if key in row and not _empty(row.get(key))]


def _is_text(f: Mapping[str, Any]) -> bool:
    """Only text fields have a value shape — the shape of an address or a picture means nothing."""
    return (f.get("attr") or "text") in ("text", "md") and f.get("type") != "IMAGE"


def _texts(values: List[Value]) -> List[str]:
    out: List[str] = []
    for v in values:
        out.extend(_scalars(v))
    return out


def observe(rows: List[Tuple[Dict[str, Value], RunSet, List[str]]], sets: List[RunSet]) -> Dict[str, Any]:
    """Rule 11. Miss rates count the fields of the set each row came from; value shapes and "all the same" cover every
    field name of the unit, read through its representative field (the first set, in set order, that has the name)."""
    seen: Dict[str, int] = {}
    empty: Dict[str, int] = {}
    first: Dict[str, Mapping[str, Any]] = {}
    for s in sets:
        for f in s.fields:
            first.setdefault(f["key"], f)
    for row, s, _acts in rows:
        for f in s.fields:
            k = f["key"]
            seen[k] = seen.get(k, 0) + 1
            empty[k] = empty.get(k, 0) + (1 if _empty(row.get(k)) else 0)
    miss = {k: empty[k] / seen[k] for k in seen}
    shapes: Dict[str, Any] = {}
    same: Dict[str, Optional[bool]] = {}
    for k, f in first.items():
        values = _values(rows, k)
        if _is_text(f):
            shapes[k] = value_shape(_texts(values))
        joined = [_joined(v) for v in values]
        if _is_address(f):
            joined = [j for j in joined if not j.startswith("data:")]
        same[k] = None if len(joined) < CONSTANT_MIN_COUNT else len(set(joined)) == 1
    return {
        "missing_fields": [k for k in seen if empty[k] > seen[k] * 0.5],
        "miss_rates": miss,
        "value_shapes": shapes,
        "same_values": same,
    }


def set_observation(run: Run, s: RunSet) -> Dict[str, Any]:
    """The verdict's observations for one set: rule 11 counted on the rows that set produced, over its own fields — a
    field name another set of the list shares is not mixed in — and the steps its values take one by one. Empty when
    the read failed."""
    if run.error:
        return {}
    mine = [r for r in run.rows() if r[1] is s]
    steps = {f["key"]: value_steps(_texts(_values(mine, f["key"]))) for f in s.fields if _is_text(f)}
    return {**observe(mine, [s]), "value_steps": steps, "row_count": len(mine)}


def links_not_addresses(rows: List[Mapping[str, Any]], link_keys: List[str], page_url: str,
                        share: float) -> List[str]:
    """Rule 18 — link columns where more than `share` of the rows with a value hold no real address."""
    out: List[str] = []
    for key in link_keys:
        counted = [r.get(key) for r in rows if not _empty(r.get(key))]
        if not counted:
            continue
        bad = sum(1 for v in counted if link_identity(v, page_url) is None)
        if bad / len(counted) > share:
            out.append(key)
    return out


def table_result(page: Page, run: Run) -> Dict[str, Any]:
    """The unit's result in the read rules' own shape."""
    unit = run.unit
    off_lists = [dict({"_list": b.number}, **b.meta) for b in run.boxes if b.off]
    if run.error:
        out: Dict[str, Any] = {"error_kind": run.error}
        if run.error == "all_turned_off":
            out.update({"list_count": 0, "row_count": 0, "matched_records": 0, "off_lists": off_lists})
        elif run.error == "record_not_found":
            out.update({"matched_records": 0, "row_count": 0})
        elif run.error == "all_empty":
            out.update({"matched_records": run.matched, "row_count": 0})
        return out
    rows = run.rows()
    pagers = None
    found = None
    if unit.pagers:
        found = 0
        pagers = []
        for box in run.live:
            hit, pager = _pager(page, unit, box)
            found += 1 if hit else 0
            pagers.append(pager)
        if all(p is None for p in pagers):
            pagers = None  # type: ignore[assignment]
    out = {"rows": [r for r, _s, _a in rows], "row_count": len(rows)}
    out.update(observe(rows, unit.sets))
    out.update({
        "row_actions": [a for _r, _s, a in rows],
        "list_count": len(run.kept) if (unit.kind == "list" and unit.list_selector) else 1,
        "matched_records": run.matched,
        "off_lists": off_lists,
        "pagers": pagers,
        "pagers_found": found,
    })
    if unit.visible_only:
        out["visible_only_ignored"] = True
    return out


def run_map(html: Union[str, bytes], the_map: Mapping[str, Any], url: str, *,
            headers: Optional[Mapping[str, str]] = None) -> Dict[str, Dict[str, Any]]:
    """Every unit of the map read from this page: unit key → result in the read rules' shape."""
    fetch = ((the_map.get("page") or {}).get("fetch") or {}) if isinstance(the_map.get("page"), Mapping) else {}
    page = load(html, url, headers, fetch.get("charset") if isinstance(fetch, Mapping) else None)
    return {u.key: table_result(page, run_unit(page, u)) for u in units_of(the_map.get("extract") or {})}
