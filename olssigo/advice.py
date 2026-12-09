"""What to try next after a read (`page.advice`): a list of `Advice`, cheapest first, each with the evidence it rests on
(`why`) and the values to try it with (`data`). Advice is a guess and the verdict stays as it is; the SDK tries nothing
itself — your code fetches. It never suggests a way around a block.

The rules are one shared table, checked case by case in the tests; `advise` is that table as one pure function.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from olssigo.constants import AdviceKind

__all__ = ["Advice", "advise", "challenge_marks", "TEXT"]

#: One sentence per kind, for people (logs, messages).
TEXT: Dict[str, str] = {
    "wait": "The site asked to wait. Try again after retry_after seconds.",
    "slow_down": "Leave more time between requests to this site — at least the map's delay.",
    "retry_later": "The site is not answering properly. Try again later.",
    "render": "Fetch the page with a browser, at the map's window size, and pass rendered=True.",
    "sign_in": "The page needs sign-in now. Fetch it with a signed-in session.",
    "change_network": "Fetch from another network — the proxy set for this page, if there is one.",
    "challenge": "The site showed a human check. Slow down, use a session a person has already verified, or use the "
                 "site's official API.",
    "check_address": "The request ended on another page. Check the address, or whether it now needs sign-in.",
    "remove": "The page is gone. Remove it from your list.",
    "rescan": "The map no longer fits this page. Rescan it in the extension, or call rebuild().",
    "stop": "robots.txt now asks not to fetch this page. Stop fetching it.",
    "scan": "No map covers this address. Scan the page in the extension.",
    "choose_map": "Several maps fit this address. Pass map= to choose one.",
    "load_group": "This page's group is not loaded. Call maps(group=…) with its group.",
    "upgrade": "This map is newer than this SDK reads. Run pip install -U olssigo.",
}

_PLAIN = "read without a browser"
_MARKS = "human-check marks on the page"
_MARK = re.compile("captcha|challenge", re.IGNORECASE)


@dataclass(frozen=True)
class Advice:
    """One thing to try: `kind` (`olssigo.AdviceKind`), `why` (the evidence, sentences for people), `data` (the
    values to try it with — e.g. `retry_after`, `viewport`, `proxy`; None when unknown) and `text` (one sentence for
    people)."""
    kind: AdviceKind
    why: Tuple[str, ...] = ()
    data: Mapping[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return TEXT[self.kind.value]

    def to_dict(self) -> Dict[str, Any]:
        """The advice as plain JSON types."""
        return {"kind": self.kind.value, "text": self.text, "why": list(self.why), "data": dict(self.data)}


def challenge_marks(doc: Any) -> bool:
    """Whether the page looks like a human check: a `script` or `iframe` address, or an element's `id`, `class` or
    `name`, holds "captcha" or "challenge", and the page has an `input`. Only advice uses it, after a `blocked` read —
    sign-in and comment forms of ordinary pages carry such scripts too."""
    named = has_input = False
    for e in doc.elements:
        if e.name == "input":
            has_input = True
        if not named:
            values = [e.attrs.get("id"), e.attrs.get("class"), e.attrs.get("name")]
            if e.name in ("script", "iframe"):
                values.append(e.attrs.get("src"))
            named = any(v and _MARK.search(v) for v in values)
        if named and has_input:
            return True
    return False


def advise(verdict: str, reasons: Iterable[str] = (), *, status: Optional[int] = None,
           retry_after: Optional[float] = None, rendered: bool = False, marks: bool = False,
           vendors: Iterable[str] = (), new_vendors: Iterable[str] = (), hints: Optional[Mapping[str, Any]] = None,
           final_url: Optional[str] = None, map_missing: Optional[str] = None, candidates: Iterable[str] = (),
           group_id: Optional[str] = None) -> List[Advice]:
    """What to try next, cheapest first. `hints` are the map's fetch hints (`viewport`, `locale`, `wait_for`, `delay`,
    `proxy` — the one set for the page, `sign_in`); `map_missing` why there is no map (`several`, `not_loaded`,
    `too_new`, `none`). `status` is part of the evidence but the reasons decide (`http 429` …)."""
    why = tuple(str(r) for r in reasons)
    h: Mapping[str, Any] = hints or {}
    view = {"viewport": h.get("viewport"), "locale": h.get("locale"), "wait_for": h.get("wait_for")}

    def one(kind: str, data: Optional[Mapping[str, Any]] = None, because: Tuple[str, ...] = why) -> Advice:
        return Advice(AdviceKind(kind), because, dict(data or {}))

    if verdict == "gone":
        return [one("remove")]
    if verdict == "unavailable":
        return [one("retry_later", {"retry_after": retry_after})]
    if verdict == "stale":
        return [one("rescan")]
    if verdict == "needs_browser":
        return [one("render", view)]
    if verdict == "moved":
        return [one("check_address", {"final_url": final_url})] + ([one("sign_in")] if h.get("sign_in") is True else [])
    if verdict == "no_map":
        if map_missing == "several":
            return [one("choose_map", {"candidates": list(candidates)})]
        if map_missing == "not_loaded":
            return [one("load_group", {"group_id": group_id})]
        if map_missing == "too_new":
            return [one("upgrade")]
        return [one("scan")] if map_missing == "none" else []
    if verdict != "blocked":
        return []
    if "robots.txt now disallows" in why:
        return [one("stop")]
    if "sign-in now required" in why:
        return [one("sign_in")]
    if "http 429" in why or ("http 503" in why and retry_after is not None):
        return [one("wait", {"retry_after": retry_after}), one("slow_down", {"delay": h.get("delay")})]
    seen, new = list(vendors), list(new_vendors)
    facts = why + ((_PLAIN,) if not rendered else ()) + ((_MARKS,) if marks else ()) + \
        ((f"bot protection now seen: {', '.join(new)}",) if new else ())
    if not rendered:
        second = one("challenge", {"vendors": seen}, facts) if marks else \
            one("change_network", {"proxy": h.get("proxy")}, facts)
        return [one("render", view, facts), second]
    if marks or new:
        return [one("challenge", {"vendors": seen}, facts), one("slow_down", {"delay": h.get("delay")}, facts)]
    return [one("change_network", {"proxy": h.get("proxy")}, facts), one("slow_down", {"delay": h.get("delay")}, facts)]
