"""A unit's observations for the verdict.

Counts and shapes come from the record selector, as the baseline counted them; miss rates and value shapes come from
reading the page; text hashes come from the first box and the unit's first record.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

from olssigo.dom import Document, Element
from olssigo.measure import majority_hash, place_text, text_hash
from olssigo.selector import SELF, InvalidSelector, compile

#: How many records' shapes are measured for the majority (the verdict rules' `shape_roots`).
SHAPE_ROOTS = 20


def _select(doc: Document, selector: Optional[str], within: Optional[Element]) -> List[Element]:
    if not isinstance(selector, str):
        return []
    try:
        return compile(selector).select(doc, within)
    except InvalidSelector:
        return []


def _first(doc: Document, selector: Optional[str], within: Optional[Element]) -> Optional[Element]:
    if selector == SELF:
        return within
    found = _select(doc, selector, within)
    return found[0] if found else None


def probe(doc: Document, unit: Mapping[str, Any], list_raw: Optional[Mapping[str, Any]], single: bool) -> Dict[str, Any]:  # noqa: E501
    """Counts, the records whose shapes are measured, and the places' texts of one unit (set or single record)."""
    list_selector = (list_raw or {}).get("list_selector") if not single else None
    record_selector = unit.get("selector" if single else "record_selector")
    out: Dict[str, Any] = {}
    if list_selector:
        scopes: List[Optional[Element]] = _select(doc, list_selector, None)  # type: ignore[assignment]
        out["list_count"] = len(scopes)
    else:
        scopes = [None]
    found: List[Element] = []
    seen = set()
    for scope in scopes:
        for e in _select(doc, record_selector, scope):
            if e.order not in seen:
                seen.add(e.order)
                found.append(e)
    out["match_count" if single else "record_count"] = len(found)
    out["roots"] = found[:SHAPE_ROOTS]
    first_scope = scopes[0] if scopes else None
    if single:
        record = found[0] if found else None
    else:
        in_first = _select(doc, record_selector, first_scope) if (scopes and (first_scope is not None or not list_selector)) else []  # noqa: E501
        record = in_first[0] if in_first else None
    texts: Dict[str, Dict[str, str]] = {"headers": {}, "fields": {}, "headings": {}, "actions": {}}
    if not single:
        for i, h in enumerate((list_raw or {}).get("headers") or []):
            if not isinstance(h, Mapping):
                continue
            where = first_scope if h.get("relative") else None
            if h.get("relative") and list_selector and first_scope is None:
                continue
            e = _first(doc, h.get("selector"), where)  # type: ignore[assignment]
            if e is not None:
                t = place_text(e)
                if t:
                    texts["headers"][str(i)] = t
    if record is not None:
        for f in unit.get("fields") or []:
            if isinstance(f, Mapping) and f.get("label_selector"):
                e = _first(doc, f["label_selector"], record)  # type: ignore[assignment]
                t = place_text(e) if e is not None else ""
                if t:
                    texts["fields"][f["key"]] = t
        for group in ("headings", "actions"):
            for item in unit.get(group) or []:
                if isinstance(item, Mapping) and item.get("key"):
                    e = _first(doc, item.get("selector"), record)  # type: ignore[assignment]
                    t = place_text(e) if e is not None else ""
                    if t:
                        texts[group][item["key"]] = t
    out["texts"] = texts
    return out


def observed(doc: Document, unit: Mapping[str, Any], list_raw: Optional[Mapping[str, Any]], single: bool,
             read: Mapping[str, Any], own: Mapping[str, Any]) -> Dict[str, Any]:
    """The verdict's `observed` for one unit, given the page's read of the unit's list or record (`read`) and the
    observations counted on the rows this unit produced (`own` — `engine.set_observation`)."""
    p = probe(doc, unit, list_raw, single)
    live = [f["key"] for f in unit.get("fields") or [] if isinstance(f, Mapping) and not f.get("off") and f.get("key")]

    def pick(table: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
        return {k: table[k] for k in live if table and table.get(k) is not None}

    out: Dict[str, Any] = {k: p[k] for k in ("list_count", "record_count", "match_count") if k in p}
    out["structure_hash"] = majority_hash(p["roots"])
    failed = "error_kind" in read
    out["fields"] = {} if failed else pick(own.get("miss_rates"))
    out["shapes"] = {} if failed else pick(own.get("value_shapes"))
    out["same_values"] = {} if failed else pick(own.get("same_values"))
    if not single and not failed and own.get("row_count") is not None:
        out["row_count"] = own["row_count"]
    if not single and not failed and read.get("pagers_found") is not None:
        out["pagers_found"] = read["pagers_found"]
    out["all_empty"] = read.get("error_kind") == "all_empty"
    out["hashes"] = {group: {k: h for k, h in ((k, text_hash(t)) for k, t in table.items()) if h}
                     for group, table in p["texts"].items()}
    return out


def baseline_of(baseline: Mapping[str, Any], unit: Mapping[str, Any]) -> Dict[str, Any]:
    """The unit's baseline without the fields and actions turned off."""
    out = dict(baseline or {})
    live_fields = {f.get("key") for f in unit.get("fields") or [] if isinstance(f, Mapping) and not f.get("off")}
    out["fields"] = {k: v for k, v in (out.get("fields") or {}).items() if k in live_fields}
    if "actions" in out:
        live_actions = {a.get("key") for a in unit.get("actions") or [] if isinstance(a, Mapping) and not a.get("off")}
        out["actions"] = {k: v for k, v in (out.get("actions") or {}).items() if k in live_actions}
    return out
