"""Whether a link value is a real address, for spotting link columns whose values cannot be followed
(`javascript:view(…)`, `#`, the page itself).
"""

from __future__ import annotations

from typing import Any, Optional

from olssigo import urls
from olssigo.text import WHITESPACE


def link_identity(value: Any, page_url: str) -> Optional[str]:
    """The link as an address, or None when the value is not a real link (not http(s), `…#`, the page itself)."""
    if isinstance(value, list):
        for v in value:
            got = link_identity(v, page_url)
            if got is not None:
                return got
        return None
    if not isinstance(value, str):
        return None
    text = value.strip(WHITESPACE)
    base = urls.parse(page_url)
    u = urls.parse(text, base) if base is not None else None
    if u is None or u.scheme not in ("http", "https"):
        return None
    if u.fragment:
        return text
    if text.endswith("#"):
        return None
    if base is not None and u.origin_path_query() == base.origin_path_query():
        return None
    return text
