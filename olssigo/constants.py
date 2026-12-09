"""Constants for the words the SDK returns (`if page.verdict == Verdict.STALE: ...`).

Each constant is also its text (`Verdict.STALE == "stale"`), so it compares equal to stored strings and serializes as
plain text in JSON and f-strings.
"""

from __future__ import annotations

from enum import Enum

__all__ = ["Verdict", "EventKind", "RebuildStatus", "RebuildReason", "AutoReplace", "MapRole", "RobotsState",
           "PagerKind", "LogLevel", "FetchMode", "UnitKind", "AdviceKind"]


class _Text(str, Enum):
    """A string enum member that is equal to, prints as and formats as its text."""

    def __str__(self) -> str:
        return str(self.value)

    def __format__(self, spec: str) -> str:
        return format(str(self.value), spec)


class Verdict(_Text):
    """`page.verdict`: one word per read. `OK` and `DEGRADED` mean the data is usable (`page.ok`)."""
    OK = "ok"
    DEGRADED = "degraded"
    STALE = "stale"
    BLOCKED = "blocked"
    GONE = "gone"
    UNAVAILABLE = "unavailable"
    MOVED = "moved"
    NEEDS_BROWSER = "needs_browser"
    NO_MAP = "no_map"


class EventKind(_Text):
    """`event.kind`: what happened (see the README's "Events")."""
    DEGRADED = "degraded"
    OTHER_PAGE = "other_page"
    READ_WITHOUT = "read_without"
    VENDOR_SEEN = "vendor_seen"
    LINK_NOT_ADDRESS = "link_not_address"
    CACHED_MAPS = "cached_maps"
    STALE = "stale"
    BLOCKED = "blocked"
    GONE = "gone"
    UNAVAILABLE = "unavailable"
    MOVED = "moved"
    NEEDS_BROWSER = "needs_browser"
    SPARE_USED = "spare_used"
    MAP_REFRESHED = "map_refreshed"
    RESCAN_SUBMITTED = "rescan_submitted"
    RESCAN_READY = "rescan_ready"
    MAP_REPLACED = "map_replaced"
    RESCAN_REJECTED = "rescan_rejected"
    RESCAN_SKIPPED = "rescan_skipped"
    RESCAN_FAILED = "rescan_failed"
    MAP_REVERTED = "map_reverted"
    VIEWPORT_MISMATCH = "viewport_mismatch"
    RESCAN_UNCHECKED = "rescan_unchecked"
    MAP_NOT_LOADED = "map_not_loaded"
    THROTTLED = "throttled"
    MAP_TOO_NEW = "map_too_new"


class RebuildStatus(_Text):
    """`result.status` of `rebuild`, `rebuild_result` and `adopt`."""
    REPLACED = "replaced"
    READY = "ready"
    REJECTED = "rejected"
    SKIPPED = "skipped"
    FAILED = "failed"
    PENDING = "pending"


class RebuildReason(_Text):
    """`result.reason`; also the `reason` of `RevertRefused` and of `rescan_skipped` / `rescan_rejected` events."""
    # rejected: the candidate was not adopted
    CHECK = "check"                          # it does not read the captured screen (ok with records)
    KEYS_CHANGED = "keys_changed"            # auto_replace=SAME_KEYS and a key does not carry over
    CANDIDATE_CHANGED = "candidate_changed"  # the map was edited between the check and the adopt, twice
    SDK_TOO_OLD = "sdk_too_old"              # the map is a newer version than this SDK reads — upgrade (also skipped)
    # skipped: not submitted (or not adopted, not reverted)
    NO_MAP = "no_map"                        # no map covers the address
    STATUS = "status"                        # the captured page did not answer 200
    OTHER_PAGE = "other_page"                # the captured page is not the map's page
    INTERVAL = "interval"                    # this map was submitted moments ago (settings.RESCAN_MIN_SECONDS)
    LIMIT = "limit"                          # the server's daily limit for the page
    SAME_PAGE = "same_page"                  # the server rebuilt this same screen lately and it was not adopted
    TOO_MANY_NODES = "too_many_nodes"        # the captured page has more nodes than the model takes
    RESCANS_OFF = "rescans_off"              # "Allow the SDK to rebuild maps" is off for the account
    NO_CREDITS = "no_credits"                # not enough credits
    SERVER = "server"                        # the server did not answer
    NOT_FOUND = "not_found"                  # the server has no such map
    NOT_SDK_MAP = "not_sdk_map"              # revert: the map was made in the extension
    # failed: the server could not rebuild it
    FAILED = "failed"                        # the server's rebuild failed
    EXPIRED = "expired"                      # the server no longer has the rebuild (asked too late)


class AutoReplace(_Text):
    """`auto_replace`: what happens to a rebuilt map that passed the check. `False` and `True` are accepted too."""
    NEVER = "never"                          # `ready`: you adopt it (`olssigo.adopt(result)`)
    ALWAYS = "always"                        # adopt it
    SAME_KEYS = "same_keys"                  # adopt only when every list and field key carries over


class MapRole(_Text):
    """`page.map_role`: which of the page's maps read it."""
    CURRENT = "current"
    SPARE = "spare"


class RobotsState(_Text):
    """`fetch_plan(map).robots`: what robots.txt said when the page was scanned."""
    ALLOWED = "allowed"
    DISALLOWED = "disallowed"
    UNKNOWN = "unknown"


class PagerKind(_Text):
    """`fetch_plan(map).pager`, `schema(map).units[].pager` and `page.lists[].pagination.kind`."""
    NUMBERED = "numbered"                    # numbered links
    NEXT = "next"                            # previous / next links without numbers
    MORE = "more"                            # a "more" button with no address


class FetchMode(_Text):
    """`fetch_plan(map).mode`: how to fetch the page, from what the scan measured."""
    HTTP = "http"                            # every unit and field was in the plain HTML
    BROWSER = "browser"                      # a unit or a field was not, or the page is rendered by scripts
    UNKNOWN = "unknown"                      # not measured


class UnitKind(_Text):
    """`schema(map).units[].kind` · `page.units[].kind`: a list of records, or one record."""
    LIST = "list"
    RECORD = "record"


class LogLevel(_Text):
    """`Olssigo(log_level=…)`: the lowest event level written to the `olssigo` logger; `OFF` writes nothing. Events
    are returned on each call's result whatever the level."""
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    OFF = "off"


class AdviceKind(_Text):
    """`advice.kind`: what to try next after a read (`page.advice`, cheapest first — see the README's "What to try")."""
    WAIT = "wait"
    SLOW_DOWN = "slow_down"
    RETRY_LATER = "retry_later"
    RENDER = "render"
    SIGN_IN = "sign_in"
    CHANGE_NETWORK = "change_network"
    CHALLENGE = "challenge"
    CHECK_ADDRESS = "check_address"
    REMOVE = "remove"
    RESCAN = "rescan"
    STOP = "stop"
    SCAN = "scan"
    CHOOSE_MAP = "choose_map"
    LOAD_GROUP = "load_group"
    UPGRADE = "upgrade"
