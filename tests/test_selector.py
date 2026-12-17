"""`:nth-last-child` counts every element sibling, as a browser does — scripts and hidden elements too."""

from __future__ import annotations

import unittest

from olssigo.dom import Text, parse
from olssigo.selector import InvalidSelector, compile

PAGE = ("<html><body>"
        "<ul><li><span>A</span></li><script>x()</script><li hidden><span>H</span></li><li><span>B</span></li></ul>"
        "<ul><li><span>C</span></li><li><span>D</span></li></ul>"
        "<ul><li><span>E</span></li></ul>"
        "</body></html>")


def texts(selector: str) -> list:
    doc = parse(PAGE)
    return ["".join(c.data for c in e.children if isinstance(c, Text)) for e in compile(selector).select(doc)]


class NthLastChild(unittest.TestCase):
    def test_from_the_end(self) -> None:
        self.assertEqual(texts("li:nth-last-child(1) > span"), ["B", "D", "E"])

    def test_both_ends_pin_the_sibling_count(self) -> None:
        # Four element children in the first list (the script and the hidden item count), two in the second,
        # one in the third.
        self.assertEqual(texts("li:nth-child(1):nth-last-child(4) > span"), ["A"])
        self.assertEqual(texts("li:nth-child(1):nth-last-child(2) > span"), ["C"])
        self.assertEqual(texts("li:nth-child(1):nth-last-child(1) > span"), ["E"])
        self.assertEqual(texts("li:nth-child(1):nth-last-child(3) > span"), [])

    def test_the_root_is_its_only_child(self) -> None:
        doc = parse(PAGE)
        self.assertEqual([e.name for e in compile("html:nth-last-child(1)").select(doc)], ["html"])

    def test_outside_the_grammar(self) -> None:
        for bad in ("li:nth-last-child(0)", "li:nth-last-child(1):nth-last-child(1)",
                    "li:nth-last-child(2):nth-child(1)", "li:nth-last-child( 1 )", "li:nth-last-of-type(1)"):
            with self.subTest(bad), self.assertRaises(InvalidSelector):
                compile(bad)


if __name__ == "__main__":
    unittest.main()
