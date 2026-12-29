"""Exceptions. A broken page is a verdict (`reading.verdict`), never an exception: these are about the SDK, your
arguments and the service."""

from __future__ import annotations

from typing import Optional


class OlssigoError(Exception):
    """Base of every SDK error."""
    #: A request the server refused: its status and error code (internal — `result.code` of `pages.build()`).
    _status: Optional[int] = None
    _code: Optional[str] = None


class UnknownMapVersion(OlssigoError):
    """The map file you passed (`Page.from_map(map)`) is newer than this SDK reads. Upgrade the SDK. A loaded page whose
    map is too new reads as `no_map`, with a `map_too_new` event."""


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


class NoCredits(OlssigoError):
    """Not enough credits for a rebuild (it costs the same as a scan)."""


class RevertRefused(OlssigoError):
    """The map was not reverted. `reason` (`olssigo.RebuildReason`): `not_sdk_map` (only maps the SDK rebuilt can be
    reverted), `server_off`, `not_found`, `offline` or `sdk_too_old` (the server takes it only from a newer SDK)."""

    def __init__(self, message: str, reason: Optional[str] = None) -> None:
        super().__init__(message)
        self.reason = reason
