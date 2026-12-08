"""Measurements the verdict compares with the map's baseline: value shape, text hashes and record shape hash.
Each follows a rule table shared with the browser extension.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from typing import Dict, Iterable, List, Optional, Sequence

from olssigo.dom import Element, Text
from olssigo.text import WHITESPACE, collapse

# ── value shape ─────────────────────────────────────────────────────────────────────────────────────────────────────

DIGITS_MOST_MIN = 0.5
LENGTH_SHORT_MAX = 20
LENGTH_MID_MAX = 100
MIN_VALUES = 3
#: Fewest values to say "every row has the same value" (also the table's `constant_min_count`).
CONSTANT_MIN_COUNT = 3

_WS = frozenset(WHITESPACE)


def _median(values: List[float]) -> float:
    values = sorted(values)
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


def value_shape(values: Iterable[str]) -> Optional[Dict[str, str]]:
    """`{digits: none|some|most, length: short|mid|long}` of a field's values, or None with too few values."""
    lengths: List[float] = []
    digits: List[float] = []
    for value in values:
        if not isinstance(value, str):
            continue
        text = collapse(value)
        if not text:
            continue
        chars = [c for c in text if c not in _WS]
        lengths.append(len(chars))
        digits.append(sum(1 for c in chars if c.isdecimal()) / len(chars))
    if len(lengths) < MIN_VALUES:
        return None
    d = _median(digits)
    n = _median(lengths)
    return {
        "digits": "none" if d == 0 else "most" if d >= DIGITS_MOST_MIN else "some",
        "length": "short" if n <= LENGTH_SHORT_MAX else "mid" if n <= LENGTH_MID_MAX else "long",
    }


# ── text hashes ─────────────────────────────────────────────────────────────────────────────────────────────────────

#: Unicode White_Space — the text-hash table's own set (not JavaScript's `\s`: U+0085 in, U+FEFF out).
HASH_WHITESPACE = ("\u0009\u000a\u000b\u000c\u000d \u0085        "
                   "         　")
_HASH_RUNS = re.compile(f"[{HASH_WHITESPACE}]+")


def _h12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def normalize_for_hash(text: str) -> str:
    """NFKC → full case folding → whitespace runs to one space → trimmed."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return _HASH_RUNS.sub(" ", folded).strip(" ")


def text_hash(text: Optional[str]) -> Optional[str]:
    """The hash of a place's text — None when the normalized text is empty (no hash at all)."""
    if text is None:
        return None
    normalized = normalize_for_hash(text)
    return _h12(normalized) if normalized else None


#: The place's text is cut after this many UTF-16 code units (the collector's limit for a node's text).
PLACE_TEXT_MAX = 300


def place_text(element: Element) -> str:
    """An element's own text: its direct text nodes, each followed by one space, whitespace collapsed, trimmed, cut at
    `PLACE_TEXT_MAX` UTF-16 code units without splitting a surrogate pair."""
    text = collapse("".join(c.data + " " for c in element.children if isinstance(c, Text)))
    units = text.encode("utf-16-le", "surrogatepass")
    if len(units) <= PLACE_TEXT_MAX * 2:
        return text
    cut = PLACE_TEXT_MAX
    last = int.from_bytes(units[(cut - 1) * 2:cut * 2], "little")
    if 0xD800 <= last <= 0xDBFF:
        cut -= 1
    return units[:cut * 2].decode("utf-16-le", "replace")


def box_hash(identity: Optional[str]) -> Optional[str]:
    """The hash of a box identity — the raw text, not normalized. None when the identity is empty."""
    return _h12(identity) if identity else None


# ── stable classes ──────────────────────────────────────────────────────────────────────────────────────────────────

_BUILD_HASH = (re.compile(r"(?:css|sc|jsx|emotion)-[A-Za-z0-9]{4,}$"), re.compile(r"__[A-Za-z0-9]{4,}$"),
               re.compile(r"[0-9a-fA-F]{8,}"))
_STATE = re.compile(r"(?:is|has)-(?:active|selected|open|hidden)$")


def stable_class(name: str) -> bool:
    """A class name trusted as part of a record's shape."""
    if not (2 <= len(name) <= 29):
        return False
    first = name[0]
    if not unicodedata.category(first).startswith("L") or 0x80 <= ord(first) <= 0xBF:
        return False
    for ch in name[1:]:
        cat = unicodedata.category(ch)
        if 0x80 <= ord(ch) <= 0xBF:
            return False
        if not (cat.startswith("L") or cat in ("Nd", "Mn", "Mc") or ch in "_-"):
            return False
    if any(p.search(name) for p in _BUILD_HASH):
        return False
    return not _STATE.match(name)


# ── record shape hash ───────────────────────────────────────────────────────────────────────────────────────────────

#: Elements left out of the shape with everything inside (the collector skips them).
SHAPE_SKIP = frozenset({"script", "style", "noscript", "template", "meta", "link", "head", "iframe"})
SHAPE_DEPTH = 3
SHAPE_CLASSES = 12


def shape_tokens(root: Element) -> List[str]:
    out: List[str] = []

    def visit(e: Element, depth: int) -> None:
        if e.name in SHAPE_SKIP:
            return
        classes = sorted({c for c in e.classes[:SHAPE_CLASSES] if stable_class(c)})
        out.append(f"{depth}{e.name}" + "".join("." + c for c in classes))
        if depth < SHAPE_DEPTH:
            for child in e.children:
                if isinstance(child, Element):
                    visit(child, depth + 1)

    visit(root, 0)
    return out


def shape_hash(root: Element) -> str:
    return _h12("|".join(shape_tokens(root)))


def majority_hash(roots: Sequence[Element]) -> Optional[str]:
    """The most common shape of several roots; on a tie the first root's (document order)."""
    if not roots:
        return None
    hashes = [shape_hash(r) for r in roots]
    counts = Counter(hashes)
    best = max(counts.values())
    return next(h for h in hashes if counts[h] == best)
