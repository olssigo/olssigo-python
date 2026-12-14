"""Signals: the scan's numbers next to this read's, per unit, for judging quiet breaks with your own thresholds.
They never change the verdict or the events. A number the scan did not record is `None`.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, cast

from olssigo.engine import _empty, _is_address, _joined


def _numeric(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _rate(b: Mapping[str, Any]) -> Optional[float]:
    for name in ("value_rate", "match_rate"):
        v = _numeric(b.get(name))
        if v is not None:
            return v
    return None


def _count(b: Mapping[str, Any], single: bool) -> Optional[int]:
    v = b.get("match_count" if single else "record_count")
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _placeholders(rows: List[Mapping[str, Any]], key: str) -> Optional[float]:
    values = [_joined(r.get(key)) for r in rows if key in r and not _empty(r.get(key))]
    if not values:
        return None
    return round(sum(1 for v in values if v.startswith("data:")) / len(values), 4)


def _weighted(had: List[Tuple[Optional[float], Optional[int]]]) -> Optional[float]:
    """A scan rate of a field: its one set's, or across several sets each set's weighted by its records (None when one
    is unknown)."""
    if len(had) == 1:
        return had[0][0]
    rates = [r for r, _ in had]
    weights = [c for _, c in had]
    if not had or any(r is None for r in rates) or not all(weights):
        return None
    known_rates, known_weights = cast(List[float], rates), cast(List[int], weights)
    return round(sum(r * w for r, w in zip(known_rates, known_weights, strict=False)) / sum(known_weights), 4)


def _agreed(values: List[Any]) -> Any:
    """The value every set gives, else None."""
    return values[0] if values and all(v == values[0] for v in values) else None


def field_scan(sets: Sequence[Mapping[str, Any]], baselines: Sequence[Mapping[str, Any]], key: str,
               single: bool, live_only: bool = True) -> Dict[str, Any]:
    """What the scan recorded of one field, over the sets of a unit that hold it (turned-off fields excluded):
    `fill` (share of records with a value), `hidden` (share of records where its place was hidden), `same_in_all`
    (every record held the same value — lists' value fields only), `size` (an image's size class) and `shape` (the
    value shape). A field in several sets weighs its rates by each set's records; `same_in_all` is then False if it
    varied in any set and else unknown (the sets may hold different values), and `size` · `shape` are kept only if
    every set agrees. Unknown is None. `baselines` are the sets' baselines as `observe.baseline_of` gives them;
    `live_only=False` reads a field that is off too."""
    entries = [(bb.get("fields", {}).get(key) or {}, _count(bb, single))
               for ss, bb in zip(sets, baselines, strict=False)
               if any(isinstance(x, Mapping) and x.get("key") == key and (not live_only or not x.get("off"))
                      for x in ss.get("fields") or [])]
    # a recorded field without `hidden_rate` was never hidden; a field the scan did not record is unknown
    hidden = [((_numeric(e.get("hidden_rate")) or 0.0) if e else None, c) for e, c in entries]
    same = [e.get("same_in_all") for e, _ in entries]
    return {
        "fill": _weighted([(_rate(e), c) for e, c in entries]),
        "hidden": _weighted(hidden),
        "same_in_all": None if single else same[0] if len(same) == 1 else (False if False in same else None),
        "size": _agreed([e.get("size") for e, _ in entries]),
        "shape": _agreed([e.get("shape") for e, _ in entries]),
    }


def roles_of(sets: Sequence[Any]) -> Dict[str, Optional[str]]:
    """Each live field's `role` in the map (`title` · `value` · `body`, None when the map does not say), over a unit's
    sets (`engine.RunSet`), the first set that holds the field deciding."""
    out: Dict[str, Optional[str]] = {}
    for s in sets:
        for f in s.fields:
            role = f.get("role")
            out.setdefault(f["key"], role if isinstance(role, str) else None)
    return out


def unit_signals(sets: List[Mapping[str, Any]], baselines: Sequence[Mapping[str, Any]], counts: List[Optional[int]],
                 table: Mapping[str, Any], rows: List[Mapping[str, Any]], single: bool) -> Dict[str, Any]:
    """One unit's signals: `{"records": {scan, now}, "fields": {key: {fill_scan, fill_now, same_now, placeholder_now,
    shape_scan, shape_now}}}`. `fill_*` is the share of rows with a value, `same_now` whether every row holds the same
    value, `placeholder_now` the share of `data:` values in link and image fields, `shape_*` the value shape."""
    scan = [_count(b, single) for b in baselines]
    records = {"scan": sum(scan) if scan and all(c is not None for c in scan) else None,   # type: ignore[arg-type]
               "now": sum(counts) if counts and all(c is not None for c in counts) else None}  # type: ignore[arg-type]
    failed = "error_kind" in table
    miss = table.get("miss_rates") or {}
    shapes = table.get("value_shapes") or {}
    same = table.get("same_values") or {}
    fields: Dict[str, Dict[str, Any]] = {}
    for s in sets:
        for f in s.get("fields") or []:
            if not isinstance(f, Mapping) or f.get("off") or not f.get("key"):
                continue
            k = f["key"]
            if k in fields:
                continue
            scanned = field_scan(sets, baselines, k, single)
            now_miss = None if failed else miss.get(k)
            fields[k] = {
                "fill_scan": scanned["fill"],
                "fill_now": None if now_miss is None else round(1 - now_miss, 4),
                "same_now": None if failed else same.get(k),
                "placeholder_now": _placeholders(rows, k) if _is_address(f) else None,
                "shape_scan": scanned["shape"] if isinstance(scanned["shape"], Mapping) else None,
                "shape_now": None if failed else shapes.get(k),
            }
    return {"records": records, "fields": fields}
