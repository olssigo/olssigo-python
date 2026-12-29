"""What the package may depend on: the standard library, its HTML parser and itself; only the server-side
modules talk to the network, so reading a page never does.
"""

from __future__ import annotations

import ast
import os
import sys
import unittest

from support import PACKAGE

#: The one third-party dependency — the HTML parser (selectolax: an HTML5 parser fast enough for 1 MB in milliseconds).
THIRD_PARTY = {"selectolax"}
#: Modules that open connections. Only the modules in `NETWORK_ALLOWED` may import them.
NETWORK = {"urllib", "http", "socket", "ssl", "requests", "httpx", "aiohttp", "ftplib", "smtplib"}
#: Package modules allowed to use the network.
NETWORK_ALLOWED = {"client.py", "wire.py", "maps.py", "rebuilding.py", "robots.py"}


def modules():
    for base, _dirs, names in os.walk(PACKAGE):
        for name in sorted(names):
            if name.endswith(".py"):
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as handle:
                    yield os.path.relpath(path, PACKAGE), ast.parse(handle.read(), path)


def imported(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                yield node.module.split(".")[0]


class Imports(unittest.TestCase):

    def test_only_stdlib_parser_and_itself(self) -> None:
        allowed = set(sys.stdlib_module_names) | THIRD_PARTY | {"olssigo", "__future__"}
        for rel, tree in modules():
            for name in imported(tree):
                with self.subTest(module=rel, imports=name):
                    self.assertIn(name, allowed, f"{rel} imports {name} — the SDK depends on nothing outside itself")

    def test_reading_has_no_network(self) -> None:
        for rel, tree in modules():
            if os.path.basename(rel) in NETWORK_ALLOWED:
                continue
            for name in imported(tree):
                with self.subTest(module=rel, imports=name):
                    self.assertNotIn(name, NETWORK, f"{rel} imports {name} — only the map client talks to the network")


if __name__ == "__main__":
    unittest.main()
