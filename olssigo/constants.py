"""Constants for the words the SDK returns (`if page.verdict == Verdict.STALE: ...`).

Each constant is also its text (`Verdict.STALE == "stale"`), so it compares equal to stored strings and serializes as
plain text in JSON and f-strings.
"""

from __future__ import annotations

from enum import Enum

__all__ = ["Verdict", "EventKind", "RebuildStatus", "RebuildReason", "RebuildUnit", "LeftOutReason", "Adopt",
           "BuildStatus", "BuildReason", "MapRole", "RobotsState", "PagerKind", "UnitKind", "ProblemKind", "Area",
           "SmallImages"]


class _Text(str, Enum):
    """A string enum member that is equal to, prints as and formats as its text."""

    def __str__(self) -> str:
        return str(self.value)

    def __format__(self, spec: str) -> str:
        return format(str(self.value), spec)


class Verdict(_Text):
    """`reading.verdict`: one word per read. `OK` and `DEGRADED` mean the data can be used (`reading.usable`)."""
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
    """`event.kind`: what happened (the README's "Events"). A verdict is not an event — `reading.verdict` says it."""
    OTHER_PAGE = "other_page"
    READ_WITHOUT = "read_without"
    VENDOR_SEEN = "vendor_seen"
    LINK_NOT_ADDRESS = "link_not_address"
    CACHED_MAPS = "cached_maps"
    SPARE_USED = "spare_used"
    MAP_REFRESHED = "map_refreshed"
    PAGE_REMOVED = "page_removed"
    REBUILD_SUBMITTED = "rebuild_submitted"
    REBUILD_READY = "rebuild_ready"
    MAP_ADOPTED = "map_adopted"
    REBUILD_REJECTED = "rebuild_rejected"
    REBUILD_SKIPPED = "rebuild_skipped"
    REBUILD_LEFT_OUT = "rebuild_left_out"
    REBUILD_RESUMED = "rebuild_resumed"
    REBUILD_FAILED = "rebuild_failed"
    MAP_REVERTED = "map_reverted"
    VIEWPORT_MISMATCH = "viewport_mismatch"
    REBUILD_UNCHECKED = "rebuild_unchecked"
    MAP_NOT_LOADED = "map_not_loaded"
    THROTTLED = "throttled"
    MAP_TOO_NEW = "map_too_new"
    BUILD = "build"


class RebuildStatus(_Text):
    """`result.status` of `reading.rebuild()` and `result.adopt()`."""
    ADOPTED = "adopted"                      # the rebuilt map is the page's map now
    READY = "ready"                          # it passed the check; `Adopt.NEVER` — `result.adopt()` makes it the map
    REJECTED = "rejected"                    # it did not pass, or would lose a core key — the page keeps its map
    SKIPPED = "skipped"                      # nothing was sent (`result.reason` says why)
    FAILED = "failed"                        # the server could not rebuild it
    PENDING = "pending"                      # still being built — the next `rebuild()` of the page takes it up


class RebuildReason(_Text):
    """`result.reason` · `reading.rebuild_skip.reason`; also the `reason` of `RevertRefused` and of
    `rebuild_skipped` / `rebuild_rejected` events."""
    # rejected: the candidate was not adopted
    CHECK = "check"                          # it does not read the captured screen (ok with records)
    CORE_LOST = "core_lost"                  # `Adopt.IF_CORE_KEPT` and a core key does not carry over
    CANDIDATE_CHANGED = "candidate_changed"  # the map was edited between the check and the adopt, twice
    SDK_TOO_OLD = "sdk_too_old"              # the map is a newer version than this SDK reads — upgrade (also skipped)
    # skipped: nothing was sent (or not adopted, not reverted)
    OFF = "off"                              # `Rules(rebuild=…)` is not given — rebuilding is off
    OFFLINE = "offline"                      # a page read from a map file (`Page.from_map`) has no server to ask
    NOT_BROKEN = "not_broken"                # no unit `RebuildRules.when` names is broken on the captured page
    ALREADY_TRIED = "already_tried"          # every broken unit was tried lately and could not be fixed — see
                                             # `retry_at`; `force=True` sends it anyway
    BLOCKED = "blocked"                      # the page is a block screen, or reads as gone · unavailable · moved
    MAP_CHANGED = "map_changed"              # the server's map of the page changed since it was loaded — `refresh()`
    STATUS = "status"                        # the captured page did not answer 200
    OTHER_PAGE = "other_page"                # the captured page is not the map's page
    INTERVAL = "interval"                    # rebuilt within `RebuildRules.every` — see `retry_at`
    SAME_PAGE = "same_page"                  # the server rebuilt this same screen lately and it was not adopted
    TOO_MANY_NODES = "too_many_nodes"        # the captured page has more nodes than the model takes
    SERVER_OFF = "server_off"                # "Allow the SDK to make and rebuild maps" is off for the account
    NO_CREDITS = "no_credits"                # not enough credits
    BUSY = "busy"                            # no place came free in your account's line — a later run sends it
    SERVER = "server"                        # the server did not answer
    NOT_FOUND = "not_found"                  # the server has no such map
    NOT_SDK_MAP = "not_sdk_map"              # revert: the map was made in the extension, not rebuilt by the SDK
    NO_MAP = "no_map"                        # revert: the page would have no map left
    # failed: the server could not rebuild it
    FAILED = "failed"                        # the server's rebuild failed
    EXPIRED = "expired"                      # the server no longer has the rebuild (asked too late)


class BuildStatus(_Text):
    """`result.status` of `pages.build()`."""
    CREATED = "created"                      # the map was made — `pages.refresh()` brings it in
    NOTHING_FOUND = "nothing_found"          # no list and no record on the page: no map was made
    PENDING = "pending"                      # taken, being made — `pages.build_status()` tells how far
    FAILED = "failed"                        # the service could not make it — sent again, it runs again
    SKIPPED = "skipped"                      # not sent, or not taken (`result.reason` says why)


class BuildReason(_Text):
    """`result.reason` of a `skipped` `pages.build()`."""
    EXISTS = "exists"                        # the set has a page with this address
    OTHER_PAGE = "other_page"                # the browser was on another page (`result.final_url`)
    STATUS = "status"                        # the page did not answer 200 (`result.http_status`)
    BLANK = "blank"                          # nothing is drawn on the page — it did not finish, or shows nothing
    TOO_MANY_NODES = "too_many_nodes"        # the page has more nodes than the model takes
    REFUSED = "refused"                      # the server did not take this page (`result.code`)
    NO_CREDITS = "no_credits"                # not enough credits
    SERVER_OFF = "server_off"                # "Allow the SDK to make and rebuild maps" is off for the account
    BUSY = "busy"                            # no place came free in your account's line — a later run sends it
    SERVER = "server"                        # the server did not answer
    SDK_TOO_OLD = "sdk_too_old"              # the server takes it only from a newer SDK — upgrade


class RebuildUnit(_Text):
    """`result.units[key]`: what a rebuild that fixed only the broken units did with each unit."""
    KEPT = "kept"                            # it read the page — the map's unit as it was
    FIXED = "fixed"                          # it was broken; the rebuild found it again
    UNFIXED = "unfixed"                      # it was broken and the rebuild could not fix it — `unfixed_since`
    ADDED = "added"                          # new: it took the place of an unfixed one — `unit.replaces`


class LeftOutReason(_Text):
    """`result.left_out[key]`: why the check left a unit's fix out (it stays unfixed), or an added unit."""
    NOT_READ = "not_read"                    # the fixed or added unit does not read the captured page
    CORE_LOST = "core_lost"                  # `Adopt.IF_CORE_KEPT` and the fix drops a core field key


class Adopt(_Text):
    """`RebuildRules(adopt=…)`: what happens to a rebuilt map that passed the check."""
    NEVER = "never"                          # `ready`: you adopt it (`result.adopt()`)
    ALWAYS = "always"                        # adopt it
    IF_CORE_KEPT = "if_core_kept"            # adopt when every core field key carries over (no core: every field
                                             # key); a list or a single record that goes is never adopted


class MapRole(_Text):
    """`reading.map_role`: which of the page's maps read it."""
    CURRENT = "current"
    SPARE = "spare"


class RobotsState(_Text):
    """`page.hints.robots`: what robots.txt said when the page was scanned; `check_robots(url).state`: what it says
    now."""
    ALLOWED = "allowed"
    DISALLOWED = "disallowed"
    UNKNOWN = "unknown"


class PagerKind(_Text):
    """`page.hints.pager`, `page.scan.units[].pager` and `reading.lists[].pagination.kind`."""
    NUMBERED = "numbered"                    # numbered links
    NEXT = "next"                            # previous / next links without numbers
    MORE = "more"                            # a "more" button with no address


class FetchMode(_Text):
    """Internal: how to fetch the page, from what the scan measured (`page.hints.browser` says it as True · False ·
    None)."""
    HTTP = "http"                            # every unit and field was in the plain HTML
    BROWSER = "browser"                      # a unit or a field was not, or the page is rendered by scripts
    UNKNOWN = "unknown"                      # not measured


class UnitKind(_Text):
    """`page.scan.units[].kind` · `reading.units[].kind`: a list of records, or one record."""
    LIST = "list"
    RECORD = "record"


class ProblemKind(_Text):
    """`problem.kind`: what a problem is, for code — compare these, not `problem.text`. A problem of a whole-page
    verdict (`gone` · `unavailable` · `moved` · `needs_browser` · `no_map`) has no kind: the verdict says it."""
    # stale
    NO_LISTS = "no_lists"                          # no lists matched
    NO_RECORDS = "no_records"                      # no records matched
    RECORD_NOT_FOUND = "record_not_found"          # a single record: not found
    RECORD_MATCHED_MANY = "record_matched_many"    # a single record: matched N
    EVERY_FIELD_EMPTY = "every_field_empty"        # every field empty
    FIELDS_EMPTY = "fields_empty"                  # N of M fields empty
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


class Area(_Text):
    """`problem.area`: what a problem is about. `core=` takes field keys and the areas from `LABEL` to `RENDERING`;
    problems about `RECORDS` (the list itself) and `RESPONSE` (status, robots.txt, sign-in, a block screen) always
    count."""
    FIELD = "field"                                # a field's values (`problem.field` says which)
    LABEL = "label"                                # a field's label text
    HEADER = "header"                              # a list's header text
    HEADING = "heading"                            # a heading inside the records
    ACTION = "action"                              # a button's text
    PAGER = "pager"                                # the list's pager
    RENDERING = "rendering"                        # whether the page is drawn by scripts
    RECORDS = "records"                            # the list's records: none, fewer, more, another shape
    RESPONSE = "response"                          # the response: status, robots.txt, sign-in, a block screen


class SmallImages(_Text):
    """`FieldRules(small_images=…)`: which image fields to turn off by their size at the scan — the extension's map
    rule."""
    NONE = "none"                                  # none
    ICONS = "icons"                                # icon size
    AVATARS = "avatars"                            # icon and avatar size


class AdviceKind(_Text):
    """Internal: what to try next after a read, cheapest first — a reading says only `try_browser` of it."""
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
