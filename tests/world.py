"""A small world for the rebuild tests — one board page, three layouts and the maps that fit them.

- `v1` — the map-format sample `board.json` (records are `li`), and its HTML.
- `v2` — the same board after a class change: records are `div.row` inside `div.list`. The v1 map finds no record
  (`stale`); the `v2` map (same unit and field keys — a rescan that kept the keys) reads it `ok`.
- `v3` — a redesign whose map has new keys (a rescan that could not keep them).
- `captured(...)` — what the capture script returns in a user's browser (`olssigo/capture.js`).
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

from test_read import URL, board_html, board_map

KEY = "board.example/list#boardaaaaaaa"   # the map-format sample's page key
MAIN = "https://board.example/"


def html_v1(rows: int = 3, **kw: Any) -> str:
    return board_html(rows=rows, **kw)


def html_v2(rows: int = 3, header: str = "Notice") -> str:
    items = "".join(f'<div class="row">{100 + i} <span>2026.11.{i + 1:02d}</span></div>' for i in range(rows))
    return (f'<!doctype html><html><body><section><h2>{header}<span class="blind"> board</span></h2>'
            f'<div class="list">{items}</div><div class="pager"><strong>1</strong><a href="?p=2">2</a>'
            f'<a href="?p=3">3</a></div></section></body></html>')


def html_error(code: int = 404) -> str:
    return f"<!doctype html><html><body><h1>{code}</h1><p>The page could not be shown.</p></body></html>"


def html_challenge() -> str:
    return ('<!doctype html><html><head><script src="/cdn-cgi/challenge-platform/h/b/orchestrate/jsch/v1"></script>'
            '</head><body><p>Checking your browser…</p></body></html>')


def map_v1() -> Dict[str, Any]:
    return board_map()


def map_v2(record_count: int = 3) -> Dict[str, Any]:
    m = board_map()
    s = m["extract"]["lists"][0]["sets"][0]
    s["record_selector"] = "div.row"
    base = m["meta"]["baseline"]["units"]["set_0"]
    base.pop("structure_hash", None)                   # the shape of the new layout — not compared
    base["record_count"] = record_count
    return m


def map_v3() -> Dict[str, Any]:
    m = map_v2()
    lst = m["extract"]["lists"][0]
    lst["key"] = "job_9c1d.list_0"
    lst["sets"][0]["key"] = "job_9c1d.set_0"
    for f in lst["sets"][0]["fields"]:
        f["key"] = "n_" + f["key"]
    base = m["meta"]["baseline"]["units"]["set_0"]
    base["fields"] = {"n_" + k: v for k, v in base["fields"].items()}
    return m


def nodes(count: int = 40) -> List[Dict[str, Any]]:
    return [{"id": i, "tag": "div", "parent_id": i - 1 if i else None, "text": "", "x": 0, "y": i * 10, "w": 100,
             "h": 10} for i in range(count)]


def captured(html: str, *, url: str = URL, status: Optional[int] = 200, viewport: Optional[Dict[str, int]] = None,
             languages: Optional[List[str]] = None, raw: Optional[Dict[str, Any]] = None,
             rel_next: Optional[List[int]] = None, element_count: Optional[int] = None,
             scroll: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """The capture script's answer (version 2) — `html` is the rendered page (it stays in the SDK, the screen a
    candidate is checked on); `raw`, when given, is the page fetched again without cookies as its structure
    (`{status, skeleton, oversize}` — no text); `rel_next` the node numbers of next-page links; `element_count`, when
    given, the size of the rendered page (its body and every element under it)."""
    out = {"version": 2, "url": url, "status": status,
           "viewport": viewport or {"width": 1440, "height": 900},
           "languages": languages or ["ko-KR", "ko", "en-US"],
           "nodes": nodes(), "hidden_nodes": [], "scroll": scroll or {"x": 0, "y": 0},
           "access": {"units": {}}, "html": html, "rel_next": list(rel_next or [])}
    if raw is not None:
        out["raw"] = raw
    if element_count is not None:
        out["element_count"] = element_count
    return out


def bare(m: Dict[str, Any]) -> Dict[str, Any]:
    """A candidate as the server assembles it — the measured places are empty (`page.units`, the baseline's text
    hashes, `meta.measured`); the counts, rates and shape hash are the server's and stay."""
    m = copy.deepcopy(m)
    m["meta"].pop("measured", None)
    for base in m["meta"]["baseline"]["units"].values():
        for group in ("headers", "headings", "actions"):
            base.pop(group, None)
        for f in (base.get("fields") or {}).values():
            f.pop("label_hash", None)
    m["page"]["units"] = {uid: None for uid in m["meta"]["baseline"]["units"]}
    return m


def copy_of(m: Dict[str, Any]) -> Dict[str, Any]:
    return copy.deepcopy(m)


__all__ = ["URL", "KEY", "MAIN", "html_v1", "html_v2", "html_error", "html_challenge", "map_v1", "map_v2", "map_v3",
           "captured", "nodes", "copy_of", "bare"]
