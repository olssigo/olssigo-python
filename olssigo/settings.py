"""SDK defaults. Values that the rule tables shared with the browser extension also state must equal those tables,
so the SDK and the extension give the same verdict on the same page.
"""

from __future__ import annotations

import re

from olssigo.constants import AutoReplace, LogLevel

# ── Verdict ──────────────────────────────────────────────────────────────────────────────────────────────────────
#: Verdict thresholds (shared rule table); other values may disagree with the browser extension on the same page.
REISSUE_THRESHOLDS = {
    "record_ratio_low": 0.5,     # fewer than half the scanned records → degraded
    "record_ratio_high": 2.0,    # shape changed and more than twice the records → degraded
    "field_drop": 0.5,           # a field empties 50 points more often than at scan time → degraded
    "stale_field_share": 0.5,    # half of the judged fields are all empty → stale
    "pager_min_pages": 2,        # a pager that showed page 2+ at scan time and is gone now → degraded
    "field_empty_min_expected": 3,  # no value now where scan share × records read expects this many or more → degraded
    "page_shrink_ratio": 0.05,   # a plain read below this share of the map's raw page size, unit stale → blocked
    "rendered_shrink_ratio": 0.05,  # a rendered read below this share of the map's rendered page size → blocked
}

# ── Reading ──────────────────────────────────────────────────────────────────────────────────────────────────────
#: The newest map file version (`meta.version`) this SDK reads; sent with every request (`X-Olssigo-Map-Max`). A newer
#: map gives `no_map` with a `map_too_new` event (a map file you pass yourself raises `UnknownMapVersion`).
MAP_VERSION_MAX = 4
#: Share of a link column's rows with no real address (`#`, `javascript:…`) above which it is reported.
LINKS_NOT_ADDRESSES_SHARE = 0.5

#: Verdicts a read raises as exceptions by default: none, a broken page is a verdict.
RAISE_ON: tuple = ()
#: On `stale`, read the same HTML with the page's spare maps.
SPARES = True
#: Read the map's pagers (`page.next_page` · `lists[].pagination` · "pager gone"); False reads without them.
PAGINATION = True
#: Give the list headers in the result (`_list_title` columns · `boxes[].headers` · a list name from a header).
LIST_HEADERS = True

# ── Talking to the server ────────────────────────────────────────────────────────────────────────────────────────
#: The Olssigo API (`Olssigo(base_url=)` overrides it; no environment variables are read).
API_URL = "https://api.olssigo.com"
#: Hosts an `http://` `base_url` may name without a warning (the key travels unencrypted only on this machine or a
#: local network): localhost · 127.0.0.1 · ::1, a name with no dot (a container's service name), and names ending in
#: `.localhost` · `.test` · `.invalid`. Matched whole against the lowercased host.
LOCAL_HOSTS = re.compile(r"localhost|127\.0\.0\.1|::1|[^.:]+|.+\.(?:localhost|test|invalid)")
#: Seconds to wait for one server answer.
HTTP_TIMEOUT_SECONDS = 30.0
#: Seconds between two map-file download requests, so a large first load does not exhaust the shared server throttle.
BODY_FETCH_INTERVAL_SECONDS = 0.5
#: Map files asked for in one download request (the server's limit).
BATCH_MAPS_MAX = 100
#: Page IDs asked for in one `maps(page_ids=...)` request (the server's limit, set by the length of an address a
#: gateway takes); a longer list goes in several requests.
PAGE_IDS_MAX = 100
#: Retries of one request after a 429 before raising `ServerUnavailable`.
RATE_LIMIT_RETRIES = 4
#: Seconds of the first wait after a 429 without `Retry-After`; doubles on each further 429.
RATE_LIMIT_BACKOFF_SECONDS = 2.0
#: Longest `Retry-After` in seconds the client sleeps through; a longer one fails at once.
RETRY_AFTER_MAX_SECONDS = 120.0
#: Seconds before `maps()` asks the server for changes again, when the server does not say (`sync_after_seconds`).
#: Kept in the cache folder, so every process sharing it waits the same.
SYNC_INTERVAL_SECONDS = 300.0
#: Share of the wait before the next sync (the server's or the one above) added or taken away at random (0.1 → 0.9 to
#: 1.1 times), so clients that synced at the same moment do not stay in step.
SYNC_JITTER = 0.1
#: Number of map files downloaded at once from which `maps()` logs an info line.
MAPS_DOWNLOAD_LOG_MIN = 10
#: Map cache folder when `cache=` is not given; safe to delete.
CACHE_DIR = "~/.olssigo"
#: Seconds a map file no page points at any more stays in the cache before `maps()` deletes it (another process
#: sharing the folder may have just written it).
CACHE_KEEP_SECONDS = 86400.0
#: Retries of a GET (and of the map download, a read sent as a POST) that got no answer or a 5xx; requests that change
#: something are sent once.
SERVER_RETRIES = 2
#: Seconds before the first GET retry; doubles on each further retry.
SERVER_RETRY_SECONDS = 1.0
#: Share of a retry wait added or taken away at random (0.5 → 0.5 to 1.5 times the wait), so clients that failed at
#: the same moment do not all come back at the same moment. A server's `Retry-After` is only lengthened (1 to 1.5
#: times), never shortened.
RETRY_JITTER = 0.5
#: Log level of each event kind.
EVENT_LEVELS = {
    "rescan_failed": "error",
    # map_replaced warns: a rebuilt map may change list keys that your storage code depends on
    **{kind: "warning" for kind in ("stale", "blocked", "gone", "unavailable", "moved", "needs_browser", "degraded",
                                     "cached_maps", "rescan_rejected", "rescan_skipped", "rescan_unchecked",
                                     "viewport_mismatch", "link_not_address", "other_page", "map_replaced",
                                     "map_not_loaded", "throttled", "map_too_new", "rescan_left_out")},
    **{kind: "info" for kind in ("spare_used", "map_refreshed", "rescan_submitted", "rescan_resumed", "rescan_ready",
                                  "map_reverted", "read_without", "vendor_seen")},
}

# ── Rebuilding a map ──────────────────────────────────────────────────────────────────────────────────────────
#: Seconds `rebuild` leaves between two rebuilds of one page by default (`Olssigo(rebuild_every=…)`): a day. Counted
#: from the page's `last_rebuild`, which the server gives every machine, so it holds across machines and processes.
REBUILD_EVERY_SECONDS = 24 * 60 * 60
#: Seconds before `rebuild` tries again units a rebuild could not fix (`unrepaired_at` —
#: `Olssigo(retry_unrepaired_every=…)`): thirty days. Within it a page whose only units that do not read are such units
#: is `skipped` (`already_tried`).
RETRY_UNREPAIRED_EVERY_SECONDS = 30 * 24 * 60 * 60
#: Seconds `rebuild` waits for the server by default; 0 asks once and may return `pending`.
RESCAN_WAIT_SECONDS = 0.0
#: Seconds between two polls while `rebuild` waits.
RESCAN_POLL_SECONDS = 3.0
#: A capture taken this many window heights or more down the page (an infinite list grown by scrolling) sends no
#: rendered page size with a rebuild (same as the browser extension).
SCROLLED_FAR_SCREENS = 2
#: Captured screens kept in one client for rebuilds not finished yet (`ready` · `pending`); past it the oldest go —
#: those rebuilds go on with `rebuild_result(ticket, captured=…)`.
RESCAN_SCREENS_MAX = 20
#: What to do with a rebuilt map that passed the check (`olssigo.AutoReplace`).
AUTO_REPLACE = AutoReplace.NEVER
#: Lowest level the SDK writes to the `olssigo` logger.
LOG_LEVEL = LogLevel.WARNING
#: Node limit of the capture script when the server does not report the model's own limit.
CAPTURE_NODE_LIMIT = 90000
#: Limit on hidden nodes the capture script collects (same as the browser extension).
CAPTURE_HIDDEN_NODE_LIMIT = 10000
#: Query parameter names (whole name or one of its words) the capture script strips from collected addresses.
SENSITIVE_QUERY_NAMES = ("token", "key", "sig", "signature", "auth", "code", "session")
#: Seconds the capture script waits for the page to settle before it collects anyway.
CAPTURE_WAIT_SECONDS = 10.0
#: Seconds between two checks while the capture script waits.
CAPTURE_POLL_SECONDS = 0.1
#: Seconds the capture script waits for its cookie-less refetch of the page before giving up.
CAPTURE_RAW_TIMEOUT_SECONDS = 15.0
#: Largest cookie-less page in bytes whose structure is sent; for a larger one the server's measurement is `partial`.
CAPTURE_RAW_MAX_BYTES = 4 * 1024 * 1024
#: Most elements in the cookie-less page's structure (same as the browser extension); past it none is sent.
CAPTURE_RAW_MAX_ELEMENTS = 200000
#: Shape of a Page ID (`pg_` and 32 lowercase hex); anything else given as a page is treated as an alias.
PAGE_ID = re.compile(r"pg_[0-9a-f]{32}")
