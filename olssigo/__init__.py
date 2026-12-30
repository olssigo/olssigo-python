"""Olssigo SDK: read a page you fetched with its Olssigo map, inside the scraper you already have.

    from olssigo import Olssigo, Rules

    olssigo = Olssigo(api_key="olg_...")                       # the connection
    pages = olssigo.group("grp_...", rules=Rules(core=("title", "date")))
    for page in pages:                                         # the pages you scanned
        reading = page.read(fetch(page.url, page.hints))       # your code fetches; the SDK reads
        save(reading.rows())
        for p in reading.problems:
            print(page.name, p.kind, p.field or p.area)

The SDK never fetches your pages and never runs a loop: your code fetches, stores and schedules; the SDK reads the HTML
and says whether the map still fits (`reading.verdict`).
"""

__version__ = "0.6.1"

from olssigo import errors  # noqa: E402

__all__ = ["Olssigo", "Rules", "FieldRules", "RebuildRules", "PageSet", "Page", "Reading", "UnitReading", "Problem",
           "RebuildResult", "BuildResult", "check_robots", "RobotsCheck",
           "RebuildSkip", "LastRebuild", "FetchHints", "ScanFacts", "ScanUnit", "UnitPlace", "Thresholds", "Event",
           "MemoryCache", "DiskCache", "errors",
           "Verdict", "ProblemKind", "Area", "SmallImages", "Adopt", "EventKind", "RebuildStatus", "RebuildReason",
           "BuildStatus", "BuildReason", "RebuildUnit", "LeftOutReason", "MapRole", "RobotsState", "PagerKind",
           "UnitKind"]

_CONSTANTS = ("Verdict", "ProblemKind", "Area", "SmallImages", "Adopt", "EventKind", "RebuildStatus", "RebuildReason",
              "BuildStatus", "BuildReason", "RebuildUnit", "LeftOutReason", "MapRole", "RobotsState", "PagerKind",
              "UnitKind")
_LAZY = {"Olssigo": ("olssigo.client", "Olssigo"),
         "Rules": ("olssigo.rules", "Rules"), "FieldRules": ("olssigo.rules", "FieldRules"),
         "RebuildRules": ("olssigo.rules", "RebuildRules"),
         "PageSet": ("olssigo.pages", "PageSet"), "Page": ("olssigo.pages", "Page"),
         "Reading": ("olssigo.results", "Reading"), "UnitReading": ("olssigo.results", "UnitReading"),
         "RebuildResult": ("olssigo.results", "RebuildResult"), "RebuildSkip": ("olssigo.results", "RebuildSkip"),
         "BuildResult": ("olssigo.results", "BuildResult"),
         "check_robots": ("olssigo.robots", "check_robots"), "RobotsCheck": ("olssigo.robots", "RobotsCheck"),
         "LastRebuild": ("olssigo.results", "LastRebuild"), "Problem": ("olssigo.problems", "Problem"),
         "FetchHints": ("olssigo.plan", "FetchHints"), "ScanFacts": ("olssigo.plan", "ScanFacts"),
         "ScanUnit": ("olssigo.plan", "ScanUnit"), "UnitPlace": ("olssigo.place", "UnitPlace"),
         "Thresholds": ("olssigo.thresholds", "Thresholds"), "Event": ("olssigo.events", "Event"),
         "MemoryCache": ("olssigo.cache", "MemoryCache"), "DiskCache": ("olssigo.cache", "DiskCache"),
         **{name: ("olssigo.constants", name) for name in _CONSTANTS}}


def __getattr__(name: str):
    if name in _LAZY:
        import importlib
        module, attr = _LAZY[name]
        value = getattr(importlib.import_module(module), attr)
        globals()[name] = value
        return value
    from olssigo.moved import NAMES, name_gone
    if name in NAMES:
        raise name_gone(name)
    raise AttributeError(f"module 'olssigo' has no attribute {name!r}")
