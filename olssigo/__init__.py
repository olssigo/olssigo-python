"""Olssigo SDK: read a page you fetched with its Olssigo map, inside the scraper you already have.

    from olssigo import Olssigo

    olssigo = Olssigo(api_key="olg_...")
    for m in olssigo.maps():                     # your pages — m.page_id · m.url · m.options
        html = fetch(m.url)                      # your code fetches
        page = olssigo.read(html, m.url, map=m)  # read with that page's map
        if page.ok:                              # or: page.verdict == Verdict.STALE … (olssigo.Verdict)
            save(page.records())

The SDK never fetches and never runs a loop: your code fetches, stores and schedules; the SDK reads the HTML and
says whether the map still fits (`page.verdict`).
"""

__version__ = "0.4.0"

from olssigo import errors  # noqa: E402

__all__ = ["Olssigo", "PageOptions", "Thresholds", "FetchPlan", "Schema", "Page", "MapLine", "MapList", "Rebuild",
           "errors", "Event", "Advice", "MemoryCache", "DiskCache",
           "Verdict", "EventKind", "RebuildStatus", "RebuildReason", "RebuildUnit", "LeftOutReason",
           "AutoReplace", "MapRole", "RobotsState", "PagerKind", "LogLevel", "FetchMode", "UnitKind", "AdviceKind",
           "ReasonKind", "UnitPlace"]

# Imported on first use, so `import olssigo` stays cheap.
_LAZY = {"Olssigo": ("olssigo.client", "Olssigo"), "PageOptions": ("olssigo.options", "PageOptions"),
         "Thresholds": ("olssigo.thresholds", "Thresholds"), "FetchPlan": ("olssigo.plan", "FetchPlan"),
         "Schema": ("olssigo.plan", "Schema"), "UnitPlace": ("olssigo.place", "UnitPlace"),
         "Page": ("olssigo.results", "Page"), "Rebuild": ("olssigo.results", "Rebuild"),
         "MapLine": ("olssigo.client", "MapLine"), "MapList": ("olssigo.client", "MapList"),
         "Event": ("olssigo.events", "Event"), "Advice": ("olssigo.advice", "Advice"),
         "MemoryCache": ("olssigo.cache", "MemoryCache"), "DiskCache": ("olssigo.cache", "DiskCache"),
         **{name: ("olssigo.constants", name) for name in ("Verdict", "EventKind", "RebuildStatus", "RebuildReason",
                                                           "RebuildUnit", "LeftOutReason", "AutoReplace", "MapRole",
                                                           "RobotsState", "PagerKind", "LogLevel", "FetchMode",
                                                           "UnitKind", "AdviceKind", "ReasonKind")}}


def __getattr__(name: str):
    if name in _LAZY:
        import importlib
        module, attr = _LAZY[name]
        value = getattr(importlib.import_module(module), attr)
        globals()[name] = value
        return value
    raise AttributeError(f"module 'olssigo' has no attribute {name!r}")
