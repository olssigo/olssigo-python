"""The selectors maps use: a small, fixed subset of CSS with the meaning of the browser's `querySelectorAll`.

Anything outside the subset raises `InvalidSelector`. The selector `:self` is the record itself; callers handle it.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import List, Optional, Tuple

from olssigo.dom import Document, Element

SELF = ":self"

# Grammar, in this order and never empty (whitespace and digits are ASCII only):
#   selector_list := complex (',' complex)*
#   complex       := compound (combinator compound)*        combinator: '>' (child) or whitespace (descendant)
#   compound      := ('*' | tag)? ('.' class)* ('[class*="' stem '"]')* ('[href]')? (':nth-child(' n ')')?
#                    (':nth-last-child(' m ')')?
# Tags are case-insensitive; classes are case-sensitive and compared with the class attribute's tokens; a stem is a
# substring of the raw class attribute; `[href]` means the attribute exists; n >= 1 counts element children from the
# start and m >= 1 from the end. With both, the element matches only among exactly n + m - 1 siblings.
_WS = " \t\n\f\r"
_TAG = re.compile(r"[A-Za-z][A-Za-z0-9-]*")
# An identifier: optional '-', then a letter / '_' / non-ASCII, then letters, digits, '_', '-' or non-ASCII.
_CLASS = re.compile(r"-?(?:[A-Za-z_]|[^\x00-\x7f])(?:[A-Za-z0-9_-]|[^\x00-\x7f])*")
_STEM = re.compile(r'\[class\*="([A-Za-z0-9_-]+)"\]')
_NTH = re.compile(r":nth-child\(([0-9]+)\)")
_NTH_LAST = re.compile(r":nth-last-child\(([0-9]+)\)")


class InvalidSelector(ValueError):
    """The selector is outside the subset maps use; the reader treats it as unreadable."""


class Compound:
    __slots__ = ("tag", "classes", "stems", "href", "nth", "nth_last")

    def __init__(self, tag: Optional[str], classes: Tuple[str, ...], stems: Tuple[str, ...], href: bool,
                 nth: Optional[int], nth_last: Optional[int] = None) -> None:
        self.tag = tag            # lower-case tag, or None for '*' / no tag
        self.classes = classes
        self.stems = stems
        self.href = href
        self.nth = nth
        self.nth_last = nth_last

    def matches(self, e: Element) -> bool:
        if self.tag is not None and e.name != self.tag:
            return False
        if self.classes:
            have = e.classes
            for c in self.classes:
                if c not in have:
                    return False
        if self.stems:
            raw = e.attrs.get("class")
            if raw is None:
                return False
            for s in self.stems:
                if s not in raw:
                    return False
        if self.href and "href" not in e.attrs:
            return False
        if self.nth is not None and e.position != self.nth:
            return False
        if self.nth_last is not None and e.position_from_end != self.nth_last:
            return False
        return True


class Complex:
    """compound (combinator compound)*, matched right to left."""

    __slots__ = ("parts", "joins")

    def __init__(self, parts: List[Compound], joins: List[str]) -> None:
        self.parts = parts        # left to right
        self.joins = joins        # joins[i] sits between parts[i] and parts[i + 1]: '>' or ' '

    def matches(self, e: Element) -> bool:
        return self._match(e, len(self.parts) - 1)

    def _match(self, e: Element, i: int) -> bool:
        if not self.parts[i].matches(e):
            return False
        if i == 0:
            return True
        if self.joins[i - 1] == ">":
            parent = e.parent
            return parent is not None and self._match(parent, i - 1)
        up = e.parent
        while up is not None:
            if self._match(up, i - 1):
                return True
            up = up.parent
        return False


class Selector:
    """A compiled selector list."""

    __slots__ = ("text", "alternatives")

    def __init__(self, text: str, alternatives: List[Complex]) -> None:
        self.text = text
        self.alternatives = alternatives

    def matches(self, e: Element) -> bool:
        for alt in self.alternatives:
            if alt.matches(e):
                return True
        return False

    def select(self, doc: Document, within: Optional[Element] = None) -> List[Element]:
        """`querySelectorAll`: matches in document order; inside `within`, only its descendants.

        The whole selector is matched against the document, so `div > span` inside a `div` still matches when the `div`
        part is that element or its ancestor.
        """
        pool = doc.elements if within is None else doc.descendants(within)
        return [e for e in pool if self.matches(e)]

    def first(self, doc: Document, within: Optional[Element] = None) -> Optional[Element]:
        """`querySelector`: the first match in document order, or None."""
        pool = doc.elements if within is None else doc.descendants(within)
        for e in pool:
            if self.matches(e):
                return e
        return None


def _compound(text: str, at: int) -> Tuple[Compound, int]:
    start = at
    tag: Optional[str] = None
    if at < len(text) and text[at] == "*":
        at += 1
    else:
        m = _TAG.match(text, at)
        if m:
            tag = m.group(0).lower()
            at = m.end()
    classes: List[str] = []
    while at < len(text) and text[at] == ".":
        m = _CLASS.match(text, at + 1)
        if not m:
            raise InvalidSelector(text)
        classes.append(m.group(0))
        at = m.end()
    stems: List[str] = []
    while True:
        m = _STEM.match(text, at)
        if not m:
            break
        stems.append(m.group(1))
        at = m.end()
    href = False
    if text.startswith("[href]", at):
        href = True
        at += len("[href]")
    nth: Optional[int] = None
    m = _NTH.match(text, at)
    if m:
        nth = int(m.group(1))
        if nth < 1:
            raise InvalidSelector(text)
        at = m.end()
    nth_last: Optional[int] = None
    m = _NTH_LAST.match(text, at)
    if m:
        nth_last = int(m.group(1))
        if nth_last < 1:
            raise InvalidSelector(text)
        at = m.end()
    if at == start:
        raise InvalidSelector(text)          # an empty compound
    return Compound(tag, tuple(classes), tuple(stems), href, nth, nth_last), at


def _skip_ws(text: str, at: int) -> int:
    while at < len(text) and text[at] in _WS:
        at += 1
    return at


def _complex(text: str, at: int) -> Tuple[Complex, int]:
    parts: List[Compound] = []
    joins: List[str] = []
    part, at = _compound(text, at)
    parts.append(part)
    while True:
        after = _skip_ws(text, at)
        if after >= len(text) or text[after] == ",":
            return Complex(parts, joins), after
        if text[after] == ">":
            join = ">"
            after = _skip_ws(text, after + 1)
        elif after > at:
            join = " "
        else:
            raise InvalidSelector(text)      # something glued to the compound that is not part of the grammar
        if after >= len(text) or text[after] in ",>":
            raise InvalidSelector(text)      # a combinator with nothing after it, or two in a row
        part, at = _compound(text, after)
        parts.append(part)
        joins.append(join)


@lru_cache(maxsize=4096)
def compile(text: str) -> Selector:
    """Compile a selector list. Raises `InvalidSelector` for anything outside the subset."""
    if not isinstance(text, str):
        raise InvalidSelector(repr(text))
    alternatives: List[Complex] = []
    at = _skip_ws(text, 0)
    if at >= len(text):
        raise InvalidSelector(text)
    while True:
        if at >= len(text) or text[at] in ",>":
            raise InvalidSelector(text)      # a leading combinator, or an empty alternative
        alt, at = _complex(text, at)
        alternatives.append(alt)
        if at >= len(text):
            break
        at = _skip_ws(text, at + 1)          # past ','
    return Selector(text, alternatives)
