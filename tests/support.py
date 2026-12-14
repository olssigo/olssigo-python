"""Shared test helpers — where the project is and the sample maps the tests read pages with."""

from __future__ import annotations

import json
import os
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE = os.path.join(os.path.dirname(HERE), "olssigo")
#: The project folder — the one with README.md and examples/ (the tests' parent, or its parent in the source
#: repository).
PROJECT = next((p for p in (os.path.dirname(HERE), os.path.dirname(os.path.dirname(HERE)))
                if os.path.isfile(os.path.join(p, "README.md"))), os.path.dirname(HERE))
#: The sample maps the tests read pages with.
MAPS = os.path.join(HERE, "maps")
def sample_map(name: str) -> Any:
    """A sample map, by name."""
    with open(os.path.join(MAPS, f"{name}.json"), encoding="utf-8") as handle:
        return json.load(handle)


def texts(problems: Any) -> list:
    """The sentences of a list of problems (`Problem`s, or their JSON)."""
    from olssigo.problems import Problem
    return [Problem.of(p).text for p in problems or ()]


def kinds(problems: Any) -> list:
    """The kinds of a list of problems (`Problem`s, or their JSON) — None for a whole-page problem."""
    from olssigo.problems import Problem
    return [Problem.of(p).kind for p in problems or ()]
