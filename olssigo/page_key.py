"""Which of your pages an address belongs to (the page-key rules P1–P7 shared with the browser extension).

A page key is `{host}{path}#token`, made by the extension; the SDK never makes one. Nothing here touches the network.
"""

from __future__ import annotations

import hashlib
import re
from typing import Any, Iterable, List, Mapping, NamedTuple, Optional, Tuple

from olssigo import urls

__all__ = ["page_base", "is_page_key", "base_of", "pairs", "address_id", "page_params", "on_page", "fits", "find",
           "Found"]

#: How many characters a key's token has, and which.
TOKEN_CHARS = 12
TOKEN_ALPHABET = "abcdefghijklmnopqrstuvwxyz234567"
#: Path parameters cut from a path segment, e.g. `;jsessionid=…`.
PATH_PARAMS = ("jsessionid",)

_TOKEN = re.compile(f"[{TOKEN_ALPHABET}]{{{TOKEN_CHARS}}}")


# ── P1 base ──────────────────────────────────────────────────────────────────────────────────────────────────────────
def page_base(url: Optional[str]) -> Optional[str]:
    """The page's base, `{host}{path}` (P1), or None when the URL is not an http(s) address."""
    parsed = _parse(url)
    return parsed[0] if parsed else None


def _parse(url: Optional[str]) -> Optional[Tuple[str, str]]:
    """`(base, raw query)` of an http(s) URL, or None. The address is read the way a browser reads it, so a hand-typed
    address gives the same base and pairs as the scanned `location.href`."""
    if not isinstance(url, str):
        return None
    u = urls.parse(url)
    if u is None or u.scheme not in ("http", "https") or not u.host:
        return None
    host = u.host[4:] if u.host.startswith("www.") else u.host
    if not host:
        return None
    if u.port:
        host = f"{host}:{u.port}"
    path = "/" + "/".join(_cut_path_params(segment) for segment in u.path)
    return host + (path.rstrip("/") or "/"), u.query or ""


def _cut_path_params(segment: str) -> str:
    """Cut `;<name>=…` up to the next `;` or the segment's end (name case-insensitive)."""
    for name in PATH_PARAMS:
        marker = f";{name}="
        while True:
            at = segment.lower().find(marker)
            if at == -1:
                break
            stop = segment.find(";", at + len(marker))
            segment = segment[:at] + (segment[stop:] if stop != -1 else "")
    return segment


def _is_base(text: str) -> bool:
    """Unchanged by the base rule (a base has no scheme, so both are tried)."""
    return bool(text) and any(page_base(f"{scheme}://{text}") == text for scheme in ("https", "http"))


# ── P2 key ───────────────────────────────────────────────────────────────────────────────────────────────────────────
def is_page_key(text: Any) -> bool:
    """P2: `base#token` with a normalized base. Older map files' keys (`base`, `base?pairs`) do not count."""
    if not isinstance(text, str) or text != text.strip() or text.count("#") != 1:
        return False
    base, _, token = text.partition("#")
    return bool(_TOKEN.fullmatch(token)) and _is_base(base)


def base_of(key: Any) -> Optional[str]:
    """The base of a key (P2), including an older map file's key (`base` or `base?pairs`); None otherwise."""
    if is_page_key(key):
        return key.partition("#")[0]
    if isinstance(key, str) and "#" not in key and key == key.strip():
        base = key.partition("?")[0]
        if _is_base(base):
            return base
    return None


# ── P3 · P5 · P6 ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _pairs_of(query: str) -> List[str]:
    kept = set()
    for piece in query.split("&"):
        if not piece:
            continue
        name, eq, value = piece.partition("=")
        if eq and not value:
            continue
        kept.add(piece)
    return sorted(kept)


def pairs(url: Optional[str]) -> List[str]:
    """P3: the query pairs of an address as text, sorted, without repeats or empty values."""
    parsed = _parse(url)
    return _pairs_of(parsed[1]) if parsed else []


def address_id(url: Optional[str]) -> Optional[str]:
    """P8: the address as the server names it back — the SHA-256 of its base and pairs, the same however it is written.
    None when it is no http(s) address."""
    parsed = _parse(url)
    if parsed is None:
        return None
    return hashlib.sha256("\n".join([parsed[0], *_pairs_of(parsed[1])]).encode("utf-8")).hexdigest()


def page_params(template: Optional[str]) -> List[str]:
    """The query names that hold the page number in a pager's address template — value exactly `{v}`. A saved address
    leaves them out."""
    query = template.partition("?")[2].partition("#")[0] if isinstance(template, str) else ""
    pieces = [piece.partition("=") for piece in query.split("&")]
    return [name for name, _, value in pieces if name and value == "{v}"]


def on_page(key: Any, url: Optional[str]) -> bool:
    """P5: the address's base is the key's base, whatever the query."""
    base = base_of(key)
    return base is not None and page_base(url) == base


def fits(saved: Optional[str], url: Optional[str]) -> bool:
    """P6: the same base, and every pair of the saved address is a pair of the address (extra pairs are ignored)."""
    a, b = _parse(saved), _parse(url)
    if a is None or b is None or a[0] != b[0]:
        return False
    return set(_pairs_of(a[1])) <= set(_pairs_of(b[1]))


# ── P7 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
class Found(NamedTuple):
    """What `find` gives: `page` (None when there is none or several) and `candidates`, most recently extracted
    first."""
    page: Optional[Mapping[str, Any]]
    candidates: List[Mapping[str, Any]]


def _saved_address(page: Mapping[str, Any]) -> Optional[str]:
    """The saved address of a page: its `url`, or for an older key without a url, the key's base and pairs."""
    url = page.get("url")
    if isinstance(url, str) and url:
        return url
    key = page.get("key")
    if isinstance(key, str) and not is_page_key(key) and base_of(key):
        return "https://" + key
    return None


def find(url: Optional[str], pages: Iterable[Mapping[str, Any]]) -> Found:
    """P7: of the pages on the address's path, those whose saved address fits it with the most pairs (all of them
    when none fits). Exactly one left is the page."""
    base = page_base(url)
    if base is None:
        return Found(None, [])
    on_path = [p for p in pages if base_of(p.get("key")) == base]
    fitting = [(p, len(pairs(_saved_address(p)))) for p in on_path if fits(_saved_address(p), url)]
    if fitting:
        most = max(n for _, n in fitting)
        left = [p for p, n in fitting if n == most]
    else:
        left = on_path
    left = sorted(sorted(left, key=lambda p: _code_points(p.get("key") or "")),
                  key=lambda p: p.get("extracted_at") or "", reverse=True)
    return Found(left[0] if len(left) == 1 else None, left)


def _code_points(text: str) -> List[int]:
    return [ord(c) for c in text]
