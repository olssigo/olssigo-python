"""Constants for the words the SDK returns (`if page.verdict == Verdict.STALE: ...`).

Each constant is also its text (`Verdict.STALE == "stale"`), so it compares equal to stored strings and serializes as
plain text in JSON and f-strings.
"""

from __future__ import annotations

from enum import Enum

__all__ = ["Verdict", "EventKind", "RebuildStatus", "RebuildReason", "RebuildUnit", "LeftOutReason", "AutoReplace",
           "MapRole", "RobotsState", "PagerKind", "LogLevel", "FetchMode", "UnitKind", "AdviceKind", "ReasonKind"]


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
    RESCAN_LEFT_OUT = "rescan_left_out"
    RESCAN_RESUMED = "rescan_resumed"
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
    NOT_BROKEN = "not_broken"                # every unit reads the captured page — nothing to rebuild (even with force)
    ALREADY_TRIED = "already_tried"          # every unit that does not read was tried lately (`unrepaired_at`) — see
                                             # `result.retry_at`; force=True submits anyway
    BLOCKED = "blocked"                      # the captured page is a block screen (bot protection, sign-in …)
    MAP_CHANGED = "map_changed"              # the server's map of the page changed since maps() — call maps() again
    NO_MAP = "no_map"                        # no map covers the address
    STATUS = "status"                        # the captured page did not answer 200
    OTHER_PAGE = "other_page"                # the captured page is not the map's page
    INTERVAL = "interval"                    # rebuilt within `rebuild_every` (`m.last_rebuild`) — see `result.retry_at`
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


class RebuildUnit(_Text):
    """`result.units[key]`: what a rebuild that fixed only the units that did not read did with each unit."""
    KEPT = "kept"                            # it read the page — the map's unit as it was
    REPAIRED = "repaired"                    # it did not read; the rebuild found it again
    UNREPAIRED = "unrepaired"                # it did not read and the rebuild could not fix it — marked `unrepaired_at`


class LeftOutReason(_Text):
    """`result.left_out[key]`: why the check left a unit's fix out (it stays `unrepaired`)."""
    NOT_READ = "not_read"                    # the fixed unit still does not read the captured page
    KEYS_LOST = "keys_lost"                  # auto_replace=SAME_KEYS and the fix drops a field key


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


class ReasonKind(_Text):
    """`unit.reason_kinds` · `page.reason_kinds`: why a unit is not `ok`, one kind per reason sentence
    (`unit.reasons`), for code — compare these, not the sentences. Reasons of a whole-page verdict (`gone` ·
    `unavailable` · `moved` · `needs_browser` · `no_map`) have no kind: the verdict says it."""
    # stale
    NO_LISTS = "no_lists"                          # no lists matched
    NO_RECORDS = "no_records"                      # no records matched
    RECORD_NOT_FOUND = "record_not_found"          # a single record: not found
    RECORD_MATCHED_MANY = "record_matched_many"    # a single record: matched N
    EVERY_FIELD_EMPTY = "every_field_empty"        # every field empty
    FIELDS_EMPTY = "fields_empty"                  # N of M fields empty
    STRUCTURE_CHANGED = "structure_changed"        # the rows' shape changed and there are fewer
    # degraded
    FEWER_RECORDS = "fewer_records"                # records A -> B
    MORE_RECORDS = "more_records"                  # more records A -> B
    FIELD_MISS = "field_miss"                      # field K miss …
    FIELD_SHAPE = "field_shape"                    # field K shape changed
    FIELD_SAME = "field_same"                      # field K same in all rows
    TEXT_CHANGED = "text_changed"                  # header · label · heading · action K changed
    RENDERING_CHANGED = "rendering_changed"        # rendering changed
    PAGER_GONE = "pager_gone"                      # pager gone
    # blocked
    ROBOTS = "robots"                              # robots.txt now disallows
    SIGN_IN = "sign_in"                            # sign-in now required
    BOT_PROTECTION = "bot_protection"              # bot protection appeared
    HTTP_STATUS = "http_status"                    # http 403 · 429 · 503
    PAGE_SHRANK = "page_shrank"                    # page elements X -> Y
    PAGE_SMALLER_THAN_RECORDS = "page_smaller_than_records"   # page elements Y < records N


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
    UPGRADE = "upgrade"
