"""`Rules`: how a group of pages is read — what counts (`core`), which fields are on (the map's rules, or yours), and
when a broken map is rebuilt (`RebuildRules`). A value: give the same `Rules` to several groups.

Fields are turned on and off here only, on the SDK's copy of the map; the map on the server stays as it is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple, Union

from olssigo import settings
from olssigo.constants import Adopt, Area, SmallImages, Verdict
from olssigo.thresholds import Thresholds, thresholds_of
from olssigo.verdict import CORE_AREAS, Core

__all__ = ["Rules", "FieldRules", "RebuildRules"]

#: The map rules, in the order that names the reason when two match — the extension's and the server's order.
RULE_ORDER = ("small_images", "constant_fields", "action_fields", "hidden_fields")
#: Each `small_images` step → the image sizes (the scan's `size`) it turns off.
SMALL_SIZES = {SmallImages.NONE: (), SmallImages.ICONS: ("icon",), SmallImages.AVATARS: ("icon", "avatar")}
#: A map's own rules when it has none: nothing turned off.
NO_RULES: Dict[str, Any] = {"small_images": SmallImages.NONE, "constant_fields": False, "action_fields": False,
                            "hidden_fields": False}
#: The record's main link — the row's address, never turned off by `hidden_fields`.
MAIN_LINK_KEY = "link"
#: `switched_by` of a field the map's owner switched in the extension — no rule touches it.
BY_USER = "user"
#: `switched_by` this SDK writes for `FieldRules(off=…)` · `FieldRules(on=…)`.
BY_FIELDS_OFF = "fields_off"
BY_FIELDS_ON = "fields_on"
#: Unit verdicts `RebuildRules(when=…)` takes.
REBUILD_VERDICTS = (Verdict.STALE, Verdict.DEGRADED)


def _seconds(value: Any, name: str) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, timedelta):
        seconds = value.total_seconds()
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        seconds = float(value)
    else:
        raise TypeError(f"{name} is a timedelta or seconds (or None for off), not {type(value).__name__}")
    if seconds < 0:
        raise ValueError(f"{name} is 0 or more, not {value!r}")
    return seconds


def _keys(value: Any, name: str) -> Tuple[str, ...]:
    if isinstance(value, str):
        value = (value,)
    out = tuple(value or ())
    wrong = [k for k in out if not isinstance(k, str) or isinstance(k, Area) or not k.strip()]
    if wrong:
        raise ValueError(f"{name} takes field keys (text), not {wrong[0]!r}")
    return out


@dataclass(frozen=True)
class FieldRules:
    """Which fields are on — for your reads only; the map on the server stays as it is. Every argument is keyword-only
    and optional.

    - `small_images` (`SmallImages`) · `constant_fields` · `action_fields` · `hidden_fields` (True · False): the map
      rules the extension has, by the same names and values. None follows the map's rule; a value replaces it — it may
      turn fields off, or turn back on a field the map's rule turned off. A field its owner switched by hand in the
      extension is left as it is.
    - `on` · `off`: field keys to turn on or off whatever the rules say (a key a map does not have is not there)."""

    small_images: Optional[SmallImages] = field(default=None, kw_only=True)
    constant_fields: Optional[bool] = field(default=None, kw_only=True)
    action_fields: Optional[bool] = field(default=None, kw_only=True)
    hidden_fields: Optional[bool] = field(default=None, kw_only=True)
    on: Tuple[str, ...] = field(default=(), kw_only=True)
    off: Tuple[str, ...] = field(default=(), kw_only=True)

    def __post_init__(self) -> None:
        if self.small_images is not None:
            try:
                object.__setattr__(self, "small_images", SmallImages(self.small_images))
            except ValueError:
                raise ValueError(f"small_images is one of {', '.join(v.value for v in SmallImages)} or None, "
                                 f"not {self.small_images!r}") from None
        for name in ("constant_fields", "action_fields", "hidden_fields"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, bool):
                raise TypeError(f"{name} is True, False or None, not {value!r}")
        on, off = _keys(self.on, "on"), _keys(self.off, "off")
        both = sorted(set(on) & set(off))
        if both:
            raise ValueError(f"{both[0]!r} is in both on and off")
        object.__setattr__(self, "on", on)
        object.__setattr__(self, "off", off)

    def switches(self) -> bool:
        """Whether these rules change any field of a map."""
        return bool(self.on or self.off) or any(getattr(self, n) is not None for n in RULE_ORDER)


@dataclass(frozen=True)
class RebuildRules:
    """When a broken map may be rebuilt. Without it (`Rules(rebuild=None)`, the default) nothing is ever sent.

    - `when`: the unit verdicts to rebuild — `Verdict.STALE` (default), and `Verdict.DEGRADED` for units whose core
      fields (or, with no core, any field) came back empty.
    - `adopt`: what happens to a rebuilt map that passed the check (`Adopt`).
    - `every`: a page is rebuilt at most once in this time (from any machine) — a `timedelta` or seconds; None: no
      limit.
    - `retry_unfixed_every`: a unit a rebuild could not fix is sent again only after this; None: only with `force=True`.
    - `wait_seconds`: how long `rebuild()` waits for the server; 0 returns `pending`, and the next `rebuild()` of the
      page takes it up."""

    when: Tuple[Verdict, ...] = (Verdict.STALE,)
    adopt: Adopt = Adopt.NEVER
    every: Any = timedelta(seconds=settings.REBUILD_EVERY_SECONDS)
    retry_unfixed_every: Any = timedelta(seconds=settings.RETRY_UNFIXED_EVERY_SECONDS)
    wait_seconds: float = settings.REBUILD_WAIT_SECONDS

    def __post_init__(self) -> None:
        when = (self.when,) if isinstance(self.when, str) else tuple(self.when or ())
        wrong = [w for w in when if not isinstance(w, str) or w not in REBUILD_VERDICTS]
        if wrong or not when:
            raise ValueError(f"when takes {', '.join(v.value for v in REBUILD_VERDICTS)} — not "
                             f"{', '.join(map(repr, wrong)) or 'nothing'}")
        object.__setattr__(self, "when", tuple(dict.fromkeys(Verdict(w) for w in when)))
        try:
            object.__setattr__(self, "adopt", Adopt(self.adopt))
        except ValueError:
            raise ValueError(f"adopt is one of {', '.join(a.value for a in Adopt)}, not {self.adopt!r}") from None
        _seconds(self.every, "every")
        _seconds(self.retry_unfixed_every, "retry_unfixed_every")
        wait = self.wait_seconds
        if isinstance(wait, bool) or not isinstance(wait, (int, float)) or wait < 0:
            raise ValueError(f"wait_seconds is 0 or more, not {wait!r}")
        object.__setattr__(self, "wait_seconds", float(wait))

    @property
    def every_seconds(self) -> Optional[float]:
        return _seconds(self.every, "every")

    @property
    def retry_unfixed_seconds(self) -> Optional[float]:
        return _seconds(self.retry_unfixed_every, "retry_unfixed_every")


@dataclass(frozen=True)
class Rules:
    """How a group of pages is read. Every argument is keyword-only and optional.

    - `core`: the field keys that matter (as the map names them, numbers included — `"title"`, `"text_3"`) and the
      areas that matter (`Area.LABEL` · `HEADER` · `HEADING` · `ACTION` · `PAGER` · `RENDERING`). With a core, only
      those make a unit `degraded` or `stale`; the rest is still found and given apart (`outside_core`). Problems about
      the records themselves and the response always count. A map with none of the core field keys is read as if
      there were no core. Empty: everything counts.
    - `fields`: `FieldRules` — which fields are on. Default: as each map has them.
    - `rebuild`: `RebuildRules` — None (default): never rebuild.
    - `spares`: read with the page's spare maps when the current one does not fit. `pagination`: read the map's
      pager. `list_headers`: give the list headers. `thresholds`: the verdict's thresholds (`Thresholds(...)`)."""

    core: Tuple[Union[str, Area], ...] = field(default=(), kw_only=True)
    fields: FieldRules = field(default_factory=FieldRules, kw_only=True)
    rebuild: Optional[RebuildRules] = field(default=None, kw_only=True)
    spares: bool = field(default=settings.SPARES, kw_only=True)
    pagination: bool = field(default=settings.PAGINATION, kw_only=True)
    list_headers: bool = field(default=settings.LIST_HEADERS, kw_only=True)
    thresholds: Optional[Thresholds] = field(default=None, kw_only=True)

    def __post_init__(self) -> None:
        core = (self.core,) if isinstance(self.core, str) else tuple(self.core or ())
        for item in core:
            if isinstance(item, Area):
                if item not in CORE_AREAS:
                    raise ValueError(f"core takes the areas {', '.join(a.value for a in sorted(CORE_AREAS))} — "
                                     f"{item.value} always counts")
            elif not isinstance(item, str) or not item.strip():
                raise ValueError(f"core takes field keys (text) and Area constants, not {item!r}")
        kept: List[Union[str, Area]] = []
        for item in core:                                   # a key and an area of the same name are both kept
            if not any(type(item) is type(k) and item == k for k in kept):
                kept.append(item)
        object.__setattr__(self, "core", tuple(kept))
        if self.fields is None:
            object.__setattr__(self, "fields", FieldRules())
        elif not isinstance(self.fields, FieldRules):
            raise TypeError(f"fields is FieldRules(...), not {type(self.fields).__name__}")
        if self.rebuild is not None and not isinstance(self.rebuild, RebuildRules):
            raise TypeError(f"rebuild is RebuildRules(...) or None, not {type(self.rebuild).__name__}")
        for name in ("spares", "pagination", "list_headers"):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"{name} is True or False, not {getattr(self, name)!r}")
        thresholds_of(self.thresholds)

    @property
    def core_spec(self) -> Optional[Core]:
        """The core for the verdict, or None when no core was given."""
        if not self.core:
            return None
        return Core(frozenset(k for k in self.core if not isinstance(k, Area)),
                    frozenset(k for k in self.core if isinstance(k, Area)))

    def switches(self) -> bool:
        """Whether these rules change any field of the map."""
        return self.fields.switches()


# ── turning fields on and off (the server's and the extension's map rules, applied on the SDK's copy) ────────────

def map_rules(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """The map's own rules (`meta.rules`); what cannot be read turns nothing off."""
    given = (raw.get("meta") or {}).get("rules")
    given = given if isinstance(given, Mapping) else {}
    small = given.get("small_images")
    return {"small_images": SmallImages(small) if small in SMALL_SIZES else SmallImages.NONE,
            "constant_fields": given.get("constant_fields") is True,
            "action_fields": given.get("action_fields") is True,
            "hidden_fields": given.get("hidden_fields") is True}


def _rules_now(raw: Mapping[str, Any], rules: Rules) -> Dict[str, Any]:
    out = map_rules(raw)
    for name in RULE_ORDER:
        if getattr(rules.fields, name) is not None:
            out[name] = getattr(rules.fields, name)
    return out


def _field_reason(rules: Mapping[str, Any], fact: Mapping[str, Any], part: Mapping[str, Any]) -> Optional[str]:
    size = fact.get("size")
    if isinstance(size, str) and size in SMALL_SIZES[rules["small_images"]]:
        return "small_images"
    if rules["constant_fields"] and fact.get("same_in_all") is True:
        return "constant_fields"
    if rules["hidden_fields"] and part.get("is_hidden") is True and part.get("key") != MAIN_LINK_KEY:
        return "hidden_fields"
    return None


def _action_reason(rules: Mapping[str, Any]) -> Optional[str]:
    return "action_fields" if rules["action_fields"] else None


def _switch(part: Mapping[str, Any], reason: Optional[str], rules: Rules, action: bool) -> Dict[str, Any]:
    key = part.get("key")
    if key in rules.fields.off:
        return {**part, "off": True, "switched_by": BY_FIELDS_OFF}
    if key in rules.fields.on:
        return {**{k: v for k, v in part.items() if k != "off"}, "switched_by": BY_FIELDS_ON,
                **({"off": False} if action else {})}
    by = part.get("switched_by")
    if by == BY_USER:
        return dict(part)
    if reason is not None:
        return {**part, "off": True, "switched_by": reason}
    if by in RULE_ORDER:
        rest = {k: v for k, v in part.items() if k not in ("switched_by", "off")}
        return {**rest, "off": False} if action else rest
    return dict(part)


def _entry(entry: Mapping[str, Any], fact_of: Mapping[str, Any], now: Mapping[str, Any],
           rules: Rules) -> Dict[str, Any]:
    out = dict(entry)
    out["fields"] = [_switch(f, _field_reason(now, fact_of.get(f.get("key") or "") or {}, f), rules, False)
                     if isinstance(f, Mapping) else f for f in entry.get("fields") or []]
    if "actions" in entry:
        out["actions"] = [_switch(a, _action_reason(now), rules, True) if isinstance(a, Mapping) else a
                          for a in entry.get("actions") or []]
    return out


def switch_fields(raw: Mapping[str, Any], rules: Optional[Rules]) -> Mapping[str, Any]:
    """The map with its fields turned on and off by `rules`, as the extension's map rules do: a rule that matches a
    field's scan facts (an image's `size`, `same_in_all`, `is_hidden`; every action for `action_fields`) turns it
    off and names itself in `switched_by`; a field a rule turned off comes back on when no rule matches it any more;
    a field the owner switched (`switched_by: user`) is left as it is; `FieldRules(off=…, on=…)` go first. The map
    itself is left as it is; with nothing to change it is given back unchanged."""
    if rules is None or not rules.switches():
        return raw
    now = _rules_now(raw, rules)
    baselines = ((raw.get("meta") or {}).get("baseline") or {}).get("units") or {}

    def facts(entry_id: Any) -> Mapping[str, Any]:
        b = baselines.get(entry_id) if isinstance(baselines, Mapping) else None
        return (b.get("fields") or {}) if isinstance(b, Mapping) else {}

    extract = dict(raw.get("extract") or {})
    extract["lists"] = [dict(lst, sets=[_entry(s, facts(s.get("set_id")), now, rules) if isinstance(s, Mapping) else s
                                        for s in lst.get("sets") or []]) if isinstance(lst, Mapping) else lst
                        for lst in extract.get("lists") or []]
    extract["records"] = [_entry(rec, facts(rec.get("record_id")), now, rules) if isinstance(rec, Mapping) else rec
                          for rec in extract.get("records") or []]
    return dict(raw, extract=extract)


def off_by(part: Mapping[str, Any]) -> Optional[str]:
    """Why a field is off: None (on), `"map"` (its owner, or a map with no reason written), `"rule:<name>"`, or
    `"fields_off"` (`FieldRules(off=…)`)."""
    if not part.get("off"):
        return None
    by = part.get("switched_by")
    if by in RULE_ORDER:
        return f"rule:{by}"
    if by == BY_FIELDS_OFF:
        return BY_FIELDS_OFF
    return "map"


def core_keys(raw: Mapping[str, Any]) -> FrozenSet[str]:
    """Every live field key of the map — to tell which core field keys a map has at all."""
    keys = set()
    for lst in (raw.get("extract") or {}).get("lists") or []:
        for s in (lst.get("sets") or []) if isinstance(lst, Mapping) else []:
            keys |= {f.get("key") for f in s.get("fields") or [] if isinstance(f, Mapping) and not f.get("off")}
    for rec in (raw.get("extract") or {}).get("records") or []:
        if isinstance(rec, Mapping):
            keys |= {f.get("key") for f in rec.get("fields") or [] if isinstance(f, Mapping) and not f.get("off")}
    return frozenset(k for k in keys if isinstance(k, str))


def unused(rules: Rules, keys: List[str]) -> List[str]:
    """The core field keys none of `keys` has."""
    have = set(keys)
    return [k for k in rules.core if not isinstance(k, Area) and k not in have]
