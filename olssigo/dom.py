"""HTML to a small read-only tree, parsed once by an HTML5 parser the way a browser with scripting on parses it.

Each element keeps its document-order position, so "is inside" and "comes before" are integer comparisons.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, List, Optional, Union, cast

from selectolax.lexbor import LexborHTMLParser


class Text:
    """A text node (CDATA in SVG/MathML reads as text too)."""

    __slots__ = ("data",)

    def __init__(self, data: str) -> None:
        self.data = data


class Element:
    """An element. `order` is its index in document order; `end` is the order of its last descendant."""

    __slots__ = ("tag", "name", "attrs", "children", "parent", "order", "end", "position", "count", "classes")

    def __init__(self, tag: str, attrs: Dict[str, str], parent: Optional["Element"]) -> None:
        self.tag = tag                     # local name as parsed (SVG keeps its case: foreignObject)
        self.name = tag.lower()            # for tag selectors and the tag lists of the reading rules
        self.attrs = attrs
        self.children: List[Union["Element", Text]] = []
        self.parent = parent
        self.order = 0
        self.end = 0
        self.position = 1                  # 1-based index among the parent's element children (:nth-child)
        self.count = 0                     # how many element children this element has
        cls = attrs.get("class")
        # class tokens split on ASCII whitespace, as the browser's classList does
        self.classes = cls.split() if cls else []

    def get(self, name: str) -> Optional[str]:
        return self.attrs.get(name)

    def contains(self, other: "Element") -> bool:
        """`other` is a descendant of this element (not the element itself)."""
        return self.order < other.order <= self.end

    @property
    def position_from_end(self) -> int:
        """1-based index from the end among the parent's element children (:nth-last-child)."""
        parent = self.parent
        return 1 if parent is None else parent.count - self.position + 1

    def elements(self) -> List["Element"]:
        """Element children in order."""
        return [c for c in self.children if isinstance(c, Element)]

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{self.tag} #{self.order}>"


class Document:
    """The parsed page: `elements` in document order (`elements[e.order] is e`) and the root element."""

    __slots__ = ("root", "elements")

    def __init__(self, root: Element, elements: List[Element]) -> None:
        self.root = root
        self.elements = elements

    def descendants(self, element: Element) -> List[Element]:
        """The element's descendants in document order (the element itself excluded)."""
        return self.elements[element.order + 1:element.end + 1]

    def all(self) -> List[Element]:
        return self.elements

    def first(self, name: str) -> Optional[Element]:
        for e in self.elements:
            if e.name == name:
                return e
        return None


def _attrs(node) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for key, value in node.attributes.items():
        if key not in out:                 # a repeated attribute keeps its first value, as browsers do
            out[key] = "" if value is None else value
    return out


def parse(html: str) -> Document:
    """Parse HTML text into a Document."""
    tree = LexborHTMLParser(html, scripting=True)
    top = cast(Any, tree.root)
    elements: List[Element] = []
    root = Element(top.tag or "html", _attrs(top), None)
    root.order = 0
    elements.append(root)
    # Iterative walk: broken pages can nest thousands deep.
    stack = [(top.child, root, 0)]
    while stack:
        node, parent, position = stack.pop()
        while node is not None:
            tag = node.tag
            if tag == "-text" or tag == "-cdata":
                parent.children.append(Text(node.text_content or ""))
            elif tag and not tag.startswith("-") and not tag.startswith("_"):
                element = Element(tag, _attrs(node), parent)
                position += 1
                element.position = position
                parent.count = position
                element.order = len(elements)
                elements.append(element)
                parent.children.append(element)
                stack.append((node.next, parent, position))
                node, parent, position = node.child, element, 0
                continue
            node = node.next
    # Walk back from the end so each element's last child already has its `end`.
    for element in reversed(elements):
        last = element.order
        for child in reversed(element.children):
            if isinstance(child, Element):
                last = child.end
                break
        element.end = last
    return Document(root, elements)


def walk_text(element: Element, skip) -> Iterator[str]:
    """Text under `element` in document order, leaving out every element (the element itself too) where `skip` is
    true, with everything inside it."""
    if skip(element):
        return
    stack: List[Iterator] = [iter(element.children)]
    while stack:
        for child in stack[-1]:
            if isinstance(child, Text):
                yield child.data
            elif not skip(child):
                stack.append(iter(child.children))
                break
        else:
            stack.pop()
