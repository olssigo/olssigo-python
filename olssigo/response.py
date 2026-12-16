"""Telling the response apart before the verdict: `gone`, `unavailable` or `moved` is not a map problem.

403, 429 and 503 are left to the verdict (`blocked`). Unknown values tell nothing.
"""

from __future__ import annotations

from typing import List, Optional, Tuple, cast

from olssigo.page_key import base_of, fits, is_page_key, page_base

#: The words this layer gives, first that applies wins.
ORDER = ("gone", "unavailable", "moved")
GONE_STATUS = (404, 410)
UNAVAILABLE_STATUS = (500, 502, 504)


def classify(status: Optional[int], url: Optional[str], final_url: Optional[str],
             map_key: Optional[str], map_url: Optional[str] = None) -> Tuple[Optional[str], List[str]]:
    """(word, reasons); word is None when the response says nothing and the verdict decides."""
    if status in GONE_STATUS:
        return "gone", [f"http {status}"]
    if status in UNAVAILABLE_STATUS:
        return "unavailable", [f"http {status}"]
    if moved(url, final_url, map_key, map_url):
        return "moved", [f"moved to {page_base(final_url) or final_url}"]
    return None, []


def map_address(map_key: Optional[str], map_url: Optional[str]) -> Optional[str]:
    """The address of the map's page: its saved address, or for an older map file's key, that key's base and pairs."""
    if is_page_key(map_key):
        return map_url or None
    if base_of(map_key) is not None:
        return "https://" + cast(str, map_key)
    return None


def moved(url: Optional[str], final_url: Optional[str], map_key: Optional[str],
          map_url: Optional[str] = None) -> bool:
    """Redirected to an address that fits neither the requested one nor the map's page. A browser's own address
    (`about:blank`, `chrome-error://`) is not a web address it was sent to — unknown."""
    mine = map_address(map_key, map_url)
    if not final_url or not url or mine is None or page_base(url) is None:
        return False                                   # unknown, so whether it was redirected away is unknown too
    if not final_url.lower().startswith(("http://", "https://")):
        return False
    return not fits(url, final_url) and not fits(mine, final_url)
