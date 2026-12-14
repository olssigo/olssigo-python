"""Names 0.4 had, and where each went in 0.5 — so an old call fails with the new place in its message."""

from __future__ import annotations

import functools
from typing import Any, Callable, TypeVar

_F = TypeVar("_F", bound=Callable[..., Any])

_LOAD = "load pages with olssigo.group(id, rules=Rules(...)) or olssigo.pages([page ids], rules=Rules(...))"
_LOGGER = ("events go to the olssigo logger at their own level; choose what shows with "
           "logging.getLogger(\"olssigo\").setLevel(…)")
_ADVICE = "a reading says what to try with reading.try_browser · retry_after · should_rebuild"

#: `from olssigo import <name>`
NAMES = {
    "PageOptions": "rules are per group: Rules(...) in olssigo.group(id, rules=…); another address: fetch it and pass "
                   "it to page.read(); some units: page.read(units=…)",
    "AutoReplace": "use Adopt in RebuildRules(adopt=…) — SAME_KEYS is Adopt.IF_CORE_KEPT",
    "FetchPlan": "page.hints is a FetchHints",
    "FetchMode": "page.hints.browser is True, False or None",
    "Schema": "page.scan is a ScanFacts",
    "SchemaUnit": "page.scan.units are ScanUnit",
    "MapLine": _LOAD + " — each gives a PageSet of Page",
    "MapList": _LOAD + " — each gives a PageSet of Page",
    "UnitResult": "reading.units are UnitReading",
    "ReasonKind": "use ProblemKind (reading.problems are Problem)",
    "Advice": _ADVICE,
    "AdviceKind": _ADVICE,
    "LogLevel": _LOGGER,
}

#: `Olssigo(<argument>=…)`
ARGUMENTS = {
    "raise_on": "a verdict is never raised — check reading.verdict",
    "spares": "Rules(spares=…)",
    "pagination": "Rules(pagination=…)",
    "list_headers": "Rules(list_headers=…)",
    "thresholds": "Rules(thresholds=…)",
    "core": "Rules(core=…)",
    "auto_replace": "Rules(rebuild=RebuildRules(adopt=…))",
    "wait": "Rules(rebuild=RebuildRules(wait_seconds=…))",
    "rebuild_every": "Rules(rebuild=RebuildRules(every=…))",
    "retry_unrepaired_every": "Rules(rebuild=RebuildRules(retry_unfixed_every=…))",
    "pages": "one Rules per group: olssigo.group(id, rules=Rules(...))",
    "log_level": _LOGGER,
}

#: `olssigo.<method>(…)`
METHODS = {
    "maps": _LOAD + "; pages.refresh() gets what changed",
    "read": "page.read(html) for a page of olssigo.group(...); a map file: Page.from_map(map).read(html)",
    "rebuild": "reading.rebuild(tab.evaluate(page.capture_script())), with Rules(rebuild=RebuildRules()) on the group",
    "adopt": "result.adopt()",
    "revert": "page.revert()",
    "capture_script": "page.capture_script()",
    "fetch_plan": "page.hints",
    "schema": "page.scan",
    "map": "page.map",
    "spare_maps": "Rules(spares=True) tries the spare maps — there is nothing to call",
    "options": "rules are per group (Rules) — there is nothing to call",
    "rebuild_result": "the next reading.rebuild() takes up an open rebuild — there is nothing to call",
}


def name_gone(name: str) -> ImportError:
    return ImportError(f"olssigo.{name} is gone in 0.5 — {NAMES[name]}")


def method_gone(name: str) -> AttributeError:
    return AttributeError(f"Olssigo.{name}() is gone in 0.5 — {METHODS[name]}")


def arguments_moved(init: _F) -> _F:
    """`Olssigo(...)` with an argument 0.4 took: a `TypeError` naming where it went. The signature stays the one
    `init` has."""
    @functools.wraps(init)
    def checked(self: Any, *args: Any, **kwargs: Any) -> Any:
        for key in kwargs:
            if key in ARGUMENTS:
                raise TypeError(f"Olssigo({key}=…) moved in 0.5 — {ARGUMENTS[key]}")
        return init(self, *args, **kwargs)
    return checked  # type: ignore[return-value]
