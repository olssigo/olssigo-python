"""SDK defaults. Values that the rule tables shared with the browser extension also state must equal those tables,
so the SDK and the extension give the same verdict on the same page.
"""

from __future__ import annotations

import re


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

#: On `stale`, read the same HTML with the page's spare maps (`Rules(spares=…)`).
SPARES = True
#: Read the map's pagers (`reading.next_page` · `lists[].pagination` · "pager gone") — `Rules(pagination=…)`.
PAGINATION = True
#: Give the list headers in the result (`_list_title` columns · `boxes[].headers` · a list name from a header) —
#: `Rules(list_headers=…)`.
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
#: Seconds between two map-file download requests.
BODY_FETCH_INTERVAL_SECONDS = 0.5
#: Map files asked for in one download request (the server's limit).
BATCH_MAPS_MAX = 100
#: Page IDs asked for in one `olssigo.pages([...])` request (the server's limit, set by the length of an address a
#: gateway takes); a longer list goes in several requests.
PAGE_IDS_MAX = 100
#: Retries of one request after a 429 before raising `ServerUnavailable`.
RATE_LIMIT_RETRIES = 4
#: Seconds of the first wait after a 429 without `Retry-After`; doubles on each further 429.
RATE_LIMIT_BACKOFF_SECONDS = 2.0
#: Longest `Retry-After` in seconds the client sleeps through; a longer one fails at once.
RETRY_AFTER_MAX_SECONDS = 120.0
#: Seconds before loading (`group()` · `pages()` · `refresh()`) asks the server for changes again, when the server
#: does not say (`sync_after_seconds`).
#: Kept in the cache folder, so every process sharing it waits the same.
SYNC_INTERVAL_SECONDS = 300.0
#: Share of the wait before the next sync (the server's or the one above) added or taken away at random (0.1 → 0.9 to
#: 1.1 times), so clients that synced at the same moment do not stay in step.
SYNC_JITTER = 0.1
#: Number of map files downloaded at once from which loading logs an info line.
MAPS_DOWNLOAD_LOG_MIN = 10
#: Map cache folder when `cache=` is not given; safe to delete.
CACHE_DIR = "~/.olssigo"
#: Seconds a map file no page points at any more stays in the cache before loading deletes it (another process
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
    "rebuild_failed": "error",
    # map_adopted warns: a rebuilt map may change list keys that your storage code depends on; page_removed: a page
    # your run reads left the list
    **{kind: "warning" for kind in ("cached_maps", "rebuild_rejected", "rebuild_skipped", "rebuild_unchecked",
                                     "viewport_mismatch", "link_not_address", "other_page", "map_adopted",
                                     "map_not_loaded", "throttled", "map_too_new", "rebuild_left_out", "page_removed",
                                     "build")},
    **{kind: "info" for kind in ("spare_used", "map_refreshed", "rebuild_submitted", "rebuild_resumed", "rebuild_ready",
                                  "map_reverted", "read_without", "vendor_seen")},
}

# ── Rebuilding a map ──────────────────────────────────────────────────────────────────────────────────────────
#: Seconds between two rebuilds of one page by default (`RebuildRules(every=…)`): a day. Counted from the page's
#: `last_rebuild`, which the server gives every machine, so it holds across machines and processes.
REBUILD_EVERY_SECONDS = 24 * 60 * 60
#: Seconds before a rebuild sends again units a rebuild could not fix (`unfixed_since` —
#: `RebuildRules(retry_unfixed_every=…)`): thirty days. Within it a page whose only broken units are such units is
#: `skipped` (`already_tried`).
RETRY_UNFIXED_EVERY_SECONDS = 30 * 24 * 60 * 60
#: Seconds `rebuild()` waits for the server by default (`RebuildRules(wait_seconds=…)`); 0 asks once and may
#: return `pending`.
REBUILD_WAIT_SECONDS = 0.0
#: Seconds between two polls while `rebuild` waits.
REBUILD_POLL_SECONDS = 3.0
#: A capture taken this many window heights or more down the page (an infinite list grown by scrolling) sends no
#: rendered page size with a rebuild (same as the browser extension).
SCROLLED_FAR_SCREENS = 2
#: Captured screens kept in one client for rebuilds not finished yet (`ready` · `pending`); past it the oldest go —
#: the next `rebuild()` of such a page checks the candidate on the capture given to it.
REBUILD_SCREENS_MAX = 20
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

# ── Making a first map ────────────────────────────────────────────────────────────────────────────────────────
#: How many times `pages.build()` asks again for a place when the account's line is full — the server says when, about
#: every 30 seconds. Past it the page is `skipped` (`busy`). Long enough for a model that has to start first.
BUILD_LINE_RETRIES = 15
#: Script addresses of the page the capture script looks at for bot protection (same as the browser extension).
CAPTURE_SCRIPTS_MAX = 200
#: How the capture script of a first map moves the window to the bottom once and back, to see whether more records come
#: (same as the browser extension): milliseconds it watches, tags that are no records, the least it must be able to
#: move, and how long and how closely it puts the window back.
CAPTURE_SCROLL = {
    "ms": 2500, "skipTags": ["script", "style", "iframe", "ins", "link", "noscript", "template"], "minScrollPx": 10,
    "restoreMs": 500, "restoreTries": 3, "restoreSlackPx": 4, "steadyFrames": 2, "frameMs": 50,
}
#: Longest text and address the server takes in the page's facts; a longer one is left out (an address: its query).
FACT_TEXT_MAX_CHARS = 512
FACT_URL_MAX_CHARS = 8192
#: Longest wait between requests taken from a robots.txt `Crawl-delay`, in seconds (same as the browser extension).
CRAWL_DELAY_MAX_SECONDS = 3600

# ── robots.txt (`check_robots`) ───────────────────────────────────────────────────────────────────────────────
#: Seconds to wait for a site's robots.txt.
ROBOTS_TIMEOUT_SECONDS = 15.0
#: Seconds a robots.txt is kept in this process before it is asked for again: a day.
ROBOTS_KEEP_SECONDS = 24 * 60 * 60
#: How much of a robots.txt is read — the first 500 KiB, as search engines do.
ROBOTS_MAX_BYTES = 500 * 1024
#: Redirects followed to a robots.txt.
ROBOTS_REDIRECTS_MAX = 5
#: Longest rule; a longer one is no rule.
ROBOTS_RULE_MAX_CHARS = 2048
#: Shape of a Page ID (`pg_` and 32 lowercase hex); anything else given as a page is treated as an alias.
PAGE_ID = re.compile(r"pg_[0-9a-f]{32}")
