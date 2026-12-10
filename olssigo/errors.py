"""Exceptions. A broken page is a verdict, not an exception: a read raises only for the verdicts named in `raise_on=`,
and the exception carries the page it read (`err.result`). The others are about the SDK or the service."""

from __future__ import annotations

from typing import Any, Optional


class OlssigoError(Exception):
    """Base of every SDK error."""


class ReadError(OlssigoError):
    """A read that should not be used as is. `result` holds the page that was read."""

    def __init__(self, message: str, result: Any = None) -> None:
        super().__init__(message)
        self.result = result


class MapStale(ReadError):
    """The map does not fit the page (verdict `stale`). `units` maps each stale unit key to its reasons."""

    def __init__(self, message: str, result: Any = None, units: Optional[dict] = None) -> None:
        super().__init__(message, result)
        self.units = units or {}


class PageBlocked(ReadError):
    """Fetching the page was blocked (verdict `blocked`). Not a map problem. `retry_after` is in seconds."""

    def __init__(self, message: str, result: Any = None, reason: Optional[str] = None,
                 retry_after: Optional[float] = None) -> None:
        super().__init__(message, result)
        self.reason = reason
        self.retry_after = retry_after


class PageGone(ReadError):
    """The page is gone (404 or 410, verdict `gone`). Not a map problem."""

    def __init__(self, message: str, result: Any = None, reason: Optional[str] = None) -> None:
        super().__init__(message, result)
        self.reason = reason


class PageUnavailable(ReadError):
    """The site failed (500, 502 or 504, verdict `unavailable`). Try again later. A 503 is `PageBlocked`."""

    def __init__(self, message: str, result: Any = None, reason: Optional[str] = None,
                 retry_after: Optional[float] = None) -> None:
        super().__init__(message, result)
        self.reason = reason
        self.retry_after = retry_after


class PageMoved(ReadError):
    """The request was redirected away from the map's page, e.g. to a sign-in (verdict `moved`). `final_url` is
    where it ended."""

    def __init__(self, message: str, result: Any = None, final_url: Optional[str] = None) -> None:
        super().__init__(message, result)
        self.final_url = final_url


class NoMap(ReadError):
    """None of your maps covers this address (verdict `no_map`). Raised only with `raise_on=("no_map",)`."""


class NeedsBrowser(ReadError):
    """The plain HTML has no records for this map: fetch the page with a browser and pass `rendered=True`."""


class UnknownMapVersion(OlssigoError):
    """The map file you passed (`read(map=dict)`) is newer than this SDK reads. Upgrade the SDK. A map from `maps()`
    that is too new is `no_map` with a `map_too_new` event instead."""


class KeyRejected(OlssigoError):
    """The API key was rejected (wrong or rotated)."""


class ServerUnavailable(OlssigoError):
    """The map server did not answer and there is no cache to answer from."""


class ServerMismatch(OlssigoError):
    """The server does not answer the SDK's requests — it may be older than this SDK (or `base_url` is another
    server). `path` is the request it did not take."""

    def __init__(self, path: str, what: str = "") -> None:
        super().__init__(f"This server does not answer the SDK's requests ({what + ' ' if what else ''}for {path}) "
                         "— it may be older than this SDK.")
        self.path = path


class RescanRefused(OlssigoError):
    """A rebuild was not submitted. `reason` is an `olssigo.RebuildReason` (`status`, `other_page`, `interval`,
    `not_broken`, `already_tried`, `blocked`, `map_changed`, `same_page`, `too_many_nodes`, `rescans_off`,
    `sdk_too_old`, `not_found`); `retry_at` (UTC `datetime`) when it may be tried again, if known. `Olssigo.rebuild`
    returns these as `skipped` instead."""

    def __init__(self, message: str, reason: str, retry_at: Any = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.retry_at = retry_at


class NoCredits(OlssigoError):
    """Not enough credits for a rebuild (it costs the same as a scan)."""


class RevertRefused(OlssigoError):
    """The map was not reverted. `reason`: `not_sdk_map` (only maps the SDK rebuilt can be reverted), `rescans_off`,
    `not_found`, `no_map` or `sdk_too_old` (the server takes it only from a newer SDK)."""

    def __init__(self, message: str, reason: Optional[str] = None) -> None:
        super().__init__(message)
        self.reason = reason
