"""`olssigo/capture.js`, the script a rebuild runs in the user's browser: it is in the package, carries no
comments, and sets and returns what a rebuild needs."""

from __future__ import annotations

import os
import re
import unittest

from support import PACKAGE

CAPTURE = os.path.join(PACKAGE, "capture.js")


def text() -> str:
    with open(CAPTURE, encoding="utf-8") as handle:
        return handle.read()


class K27Copy(unittest.TestCase):

    def test_K27_the_script_is_in_the_package(self) -> None:
        self.assertTrue(os.path.isfile(CAPTURE))
        self.assertGreater(len(text()), 1000)

    def test_K27_no_comments_and_no_internal_notes(self) -> None:
        body = text()
        self.assertNotRegex(body, r"(?m)^\s*//", "a line comment")
        self.assertNotIn("/*", body, "a block comment")
        self.assertIsNone(re.search("[\uac00-\ud7a3]", body), "Korean text (internal notes) in the shipped copy")
        for inside in ("localstack", "/v1/dev", "TODO"):
            self.assertNotIn(inside, body)

    def test_K27_it_returns_what_rescan_needs(self) -> None:
        body = text()
        for name in ("__OLSSIGO_MAX_NODES__", "__OLSSIGO_SETTLE__", "outerHTML", "navigator.languages"):
            self.assertIn(name, body)

    def test_K27_the_raw_page_comes_back_as_its_structure(self) -> None:
        """Version 2: the page fetched again without cookies is read the way the extension reads it
        — its structure, not its text — and the next-page links come along."""
        body = text()
        self.assertIn("version: 2", body)
        self.assertIn("__OLSSIGO_RAW_SKELETON__.readRaw(new Uint8Array(await __res.arrayBuffer())", body)
        self.assertNotIn("await __res.text()", body, "the raw page's text is read")
        self.assertIn("rel_next:", body)


if __name__ == "__main__":
    unittest.main()
