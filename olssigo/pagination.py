"""Page addresses from a numbered pager's address pattern (read rule 15)."""

from __future__ import annotations

from typing import Any, List, Mapping, Optional, Tuple, cast


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _http(text: Any) -> bool:
    return isinstance(text, str) and text.lower().startswith(("http://", "https://"))


def _split(address: str) -> Tuple[str, str, List[str]]:
    """(scheme://host, path, query pieces) as text, without the fragment and empty pieces."""
    address = address.split("#", 1)[0]
    head, _, query = address.partition("?")
    at = head.find("/", head.index("://") + 3)
    origin, path = (head, "") if at < 0 else (head[:at], head[at:])
    return origin, path, [p for p in query.split("&") if p]


def page_url(url_pattern: Optional[Mapping[str, Any]], n: Any, url: Optional[str] = None) -> Optional[str]:
    """The address of page `n`, or None when the pattern is unusable.

    Page n's value is `first + (n - 1) * step`. Only the pattern's `{v}` place is changed in `url`, the address being
    read, so a map read on another board's address gives that board's next page. Without an http(s) `url`, the pattern
    itself is filled.
    """
    if not isinstance(url_pattern, Mapping) or not _int(n) or n < 1:
        return None
    pattern: Any = url_pattern
    template, first, step = pattern.get("template"), pattern.get("first"), pattern.get("step")
    if not _http(template):
        return None
    if template.count("{v}") != 1 or not _int(first) or not _int(step) or step < 1:
        return None
    value = str(first + (n - 1) * step)
    filled = template.replace("{v}", value)
    if not _http(url):
        return filled
    origin, path, pieces = _split(cast(str, url))
    _, t_path, t_pieces = _split(template)
    spot = next((p for p in t_pieces if "{v}" in p), None)
    if spot is not None and "{v}" in spot.partition("=")[2]:
        name, mine = spot.partition("=")[0], spot.replace("{v}", value)
        out: List[str] = []
        for piece in pieces:
            if piece.partition("=")[0] != name:
                out.append(piece)
            elif mine not in out:
                out.append(mine)
        if mine not in out:
            out.append(mine)
        return f"{origin}{path}?{'&'.join(out)}"
    if "{v}" in t_path:
        return f"{origin}{t_path.replace('{v}', value)}" + (f"?{'&'.join(pieces)}" if pieces else "")
    return filled
