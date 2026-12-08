"""Reading text and md from an element, following the field-text and field-md rules shared with the browser extension.
"""

from __future__ import annotations

import re
from typing import AbstractSet, Callable, Iterable, List, Optional, Set

from olssigo.dom import Document, Element, Text, walk_text
from olssigo.selector import InvalidSelector, compile

#: Elements whose text is never read (the extension skips the same tags, so the scan never saw that text either).
NOT_TEXT = frozenset({"script", "style", "noscript", "template", "meta", "link", "head", "iframe"})

#: JavaScript's `\s`, not Python's: U+FEFF is in, U+001C–001F and U+0085 are out.
WHITESPACE = ("\u0009\u000a\u000b\u000c\u000d           "
              "       　﻿")
_RUNS = re.compile(f"[{WHITESPACE}]+")

#: Block elements for md; every other element is inline.
BLOCKS = frozenset({"address", "article", "aside", "blockquote", "caption", "dd", "details", "dialog", "div", "dl",
                    "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
                    "header", "hgroup", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "summary", "table",
                    "tbody", "td", "tfoot", "th", "thead", "tr", "ul"})
_HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}


def collapse(text: str) -> str:
    """Whitespace runs → one U+0020, ends trimmed."""
    return _RUNS.sub(" ", text).strip(" ")


def hidden_elements(doc: Document, element: Element, hidden_parts: Optional[Iterable[str]]) -> Set[int]:
    """The orders of the element's descendants that its `hidden_parts` select (unreadable selectors are skipped)."""
    out: Set[int] = set()
    for text in hidden_parts or ():
        try:
            sel = compile(text)
        except InvalidSelector:
            continue
        for e in sel.select(doc, element):
            out.add(e.order)
    return out


def _skipper(hidden: AbstractSet[int]) -> Callable[[Element], bool]:
    if not hidden:
        return lambda e: e.name in NOT_TEXT
    return lambda e: e.name in NOT_TEXT or e.order in hidden


def raw_text(element: Element, hidden: AbstractSet[int] = frozenset()) -> str:
    """The joined text without collapsing (leaving out `hidden` and never-text elements)."""
    return "".join(walk_text(element, _skipper(hidden)))


def text_of(doc: Document, element: Element, hidden_parts: Optional[Iterable[str]] = None,
            hidden: Optional[Set[int]] = None) -> str:
    """The element's text like `textContent`, without `hidden_parts` and never-text elements, whitespace collapsed.

    If nothing is left after removing the hidden parts, the full text is used. `hidden` (element orders) may be given
    precomputed, since the pager reads many places with one set.
    """
    if hidden is None:
        hidden = hidden_elements(doc, element, hidden_parts)
    if hidden:
        got = collapse(raw_text(element, hidden))
        if got:
            return got
    return collapse(raw_text(element))


# ── md ──────────────────────────────────────────────────────────────────────────────────────────────────────────

class _Md:
    def __init__(self, skip: Callable[[Element], bool], link: Callable[[str], Optional[str]]) -> None:
        self.skip = skip
        self.link = link              # href attribute → absolute http(s) address, or None
        self.blocks: List[str] = []
        self.line: List[str] = []

    def end(self) -> None:
        text = collapse("".join(self.line))
        if text:
            self.blocks.append(text)
        self.line = []

    def visit(self, node) -> None:
        if isinstance(node, Text):
            self.line.append(node.data)
            return
        if self.skip(node):
            return
        name = node.name
        if name == "br":
            self.end()
        elif name == "a" or name == "code":
            self.line.append(self.inline(node))
        elif name in BLOCKS:
            self.end()
            if name in _HEADINGS:
                self._prefixed("#" * _HEADINGS[name] + " ", node)
            elif name == "li":
                self._prefixed("- ", node)
            elif name == "blockquote":
                self._prefixed("> ", node)
            elif name == "pre":
                self._code_block(node)
            else:
                for child in node.children:
                    self.visit(child)
                self.end()
        else:
            for child in node.children:
                self.visit(child)

    def _prefixed(self, prefix: str, node: Element) -> None:
        text = collapse(self.inline(node, top=True))
        if text:
            self.blocks.append(prefix + text)

    def inline(self, node: Element, top: bool = False) -> str:
        """The line text of an element (`a` and `code` keep their md marks)."""
        if not top:
            if node.name == "a":
                inner = self._inline_children(node)
                text = collapse(inner)
                href = node.attrs.get("href")
                url = self.link(href) if text and href is not None else None
                return f"[{text}]({url})" if url else inner
            if node.name == "code":
                inner = self._inline_children(node)
                text = collapse(inner)
                return f"`{text}`" if text else inner
        return self._inline_children(node)

    def _inline_children(self, node: Element) -> str:
        parts: List[str] = []
        for child in node.children:
            if isinstance(child, Text):
                parts.append(child.data)
            elif self.skip(child):
                continue
            elif child.name == "br":
                parts.append(" ")
            elif child.name in ("a", "code"):
                parts.append(self.inline(child))
            elif child.name in BLOCKS:
                parts.append(" " + self.inline(child, top=True) + " ")
            else:
                parts.append(self._inline_children(child))
        return "".join(parts)

    def _code_block(self, node: Element) -> None:
        raw = self._pre_text(node)
        lines = raw.split("\n")
        while lines and not collapse(lines[0]):
            lines.pop(0)
        while lines and not collapse(lines[-1]):
            lines.pop()
        if lines:
            self.blocks.append("```\n" + "\n".join(lines) + "\n```")

    def _pre_text(self, node: Element) -> str:
        parts: List[str] = []
        for child in node.children:
            if isinstance(child, Text):
                parts.append(child.data)
            elif self.skip(child):
                continue
            elif child.name == "br":
                parts.append("\n")
            else:
                parts.append(self._pre_text(child))
        return "".join(parts)


def _md(element: Element, skip: Callable[[Element], bool], link: Callable[[str], Optional[str]]) -> str:
    reader = _Md(skip, link)
    reader.visit(element)
    reader.end()
    return "\n\n".join(reader.blocks)


def md_of(doc: Document, element: Element, hidden_parts: Optional[Iterable[str]],
          link: Callable[[str], Optional[str]]) -> Optional[str]:
    """The element as md, or None when there is no text. `link(href)` gives the absolute http(s) address or None."""
    hidden = hidden_elements(doc, element, hidden_parts)
    if hidden:
        got = _md(element, _skipper(hidden), link)
        if got:
            return got
    got = _md(element, _skipper(set()), link)
    return got or None
