# Olssigo SDK — guide

The details behind the [README](../README.md): every argument, what each field of a result means, the events, how a
map is found and rebuilt, what goes to the server and what the verdict does not notice.

## Inside the scraper you have

A script with its own address list may leave `map=` out: `read(html, url=url)` finds the map by the address — a
convenience for when there is one map on that path (below, "Finding a map by the address").

**requests** — pass what the response knows; the verdict gets better with it (404 is `gone`, a 403 challenge is
`blocked`, a redirect to the home page is `moved`):

```python
response = requests.get(url, timeout=30)
page = olssigo.read(response.content, url=url, status=response.status_code,
                    headers=dict(response.headers), final_url=response.url)
```

**Scrapy** — one `Olssigo` for the spider; callbacks may share it. The start requests are your maps, and each
request carries its page's Page ID so the next pages are read with the same map:

```python
import scrapy
from olssigo import Olssigo


class BoardSpider(scrapy.Spider):
    name = "board"
    olssigo = Olssigo(api_key="olg_...")

    def start_requests(self):
        for m in self.olssigo.maps():                        # load the maps once; the addresses are your maps
            yield scrapy.Request(m.url, self.parse, meta={"map": m.page_id, "page_no": 1})

    def parse(self, response):
        page_no, map_id = response.meta["page_no"], response.meta["map"]
        page = self.olssigo.read(response.body, response.url, map=map_id, page_no=page_no, status=response.status)
        if not page.ok:
            self.logger.warning("%s %s %s", response.url, page.verdict, page.reasons)
            return
        yield from page.records()
        if page.next_page:                                   # the same page's map, the next page number
            yield response.follow(page.next_page, self.parse, meta={"map": map_id, "page_no": page_no + 1})
```

**Playwright** — read the rendered page; when the map no longer fits, rebuild it from the page you have open:

```python
from playwright.sync_api import sync_playwright
from olssigo import RebuildStatus, Verdict

with sync_playwright() as p:
    browser = p.chromium.launch()
    tab = browser.new_page()
    tab.goto(url)
    page = olssigo.read(tab.content(), url=tab.url, rendered=True)
    if page.verdict == Verdict.STALE:
        rebuilt = olssigo.rebuild(tab)                     # one call: collect · submit · check · (adopt)
        if rebuilt.status == RebuildStatus.REPLACED:
            page = olssigo.read(tab.content(), url=tab.url, rendered=True)
    if page.ok:
        save(page.records())
    browser.close()
```

More in `examples/`: `with_requests.py`, `with_scrapy.py`, `with_maps.py` (addresses from your maps),
`with_playwright.py` (with rebuilding), `events.py`.

## One page's own settings

Most pages take the defaults given to `Olssigo(...)`. A page that needs another value gets a `PageOptions` — by the
page, its Page ID (`pg_…`, from the console or `m.page_id`) or the alias you gave it in the console, never by an
address:

```python
from olssigo import AutoReplace, Olssigo, PageOptions

olssigo = Olssigo(api_key="olg_...", pages=[
    PageOptions("Notices", auto_replace=AutoReplace.ALWAYS),       # an alias
    PageOptions("Board", spares=False, extra={"pages": 3}),        # extra is yours — the SDK never looks inside
])

for m in olssigo.maps(group="grp_city"):                           # only this group's pages
    html = requests.get(m.url, timeout=30).text
    page = olssigo.read(html, m.url, map=m)                        # the page's PageOptions apply by themselves
    pages_to_read = m.options.extra.get("pages", 1)                # your own policy
    if page.ok:
        save(page.records())
```

- The names are fixed: `page` · `url` · `raise_on` · `spares` · `thresholds` · `auto_replace` · `wait` ·
  `extra`. Every name but `page` is given by name; an unknown name is a `TypeError`.
- `url` — the address to fetch the page from: `maps()` gives it as `m.url` (a page saved without its query, an
  address that needs a private value). Without it, `m.url` is the address saved with the page.
- `read` · `rebuild` · `fetch_plan` · `schema` · `map` find the page of the map they use and take its `PageOptions` — also when you read
  another address with `map=`. A map file (`map=dict`) has no page, so no `PageOptions`.
- Two `PageOptions` for one page, or an alias on two pages, is a `ValueError` (it names the Page IDs). A `PageOptions`
  for a page that is not scanned yet is fine — it applies once it is. One that matches no page after `maps()` loaded
  every page is a warning line on the `olssigo` logger (once), not an error — not after `maps(group=…)`, since a group
  need not hold every page.
- An alias can be changed in the console. For a script that runs for a long time without anyone watching, give its
  `PageOptions` the Page ID.
- `olssigo.options(map)` gives a page's `PageOptions`.

Every call that takes a page takes it the same way, as `map`: a line of `maps()`, a Page ID, an alias, a map id, an
address, or a map file (dict — only for the calls that need no server: `read` · `fetch_plan` · `schema` · `map` ·
`capture_script`). Calls about one page take it first (`fetch_plan(map)` · `schema(map)` · `map(map)` ·
`spare_maps(map)` · `options(map)` · `capture_script(map)` · `revert(map)`); `read(html, url, map=…)` and
`rebuild(browser, map=…)` take it by name. `read(html, map=m)` without `url` reads it as fetched from the page's
address.

## Finding a map by the address

A page is not identified by its address: it gets its key when you scan it, and its address is the one saved with it
(`m.url`). `read(html, url=url)` without `map=` takes the map whose saved address fits `url` — extra pairs such as
`&page=2` are fine — or the only map on that path. When several of your maps are on the path and none fits better,
none is chosen: the page is `no_map` with their Page IDs in `page.candidates`, and you pass `map=`. Addresses whose
query is an input — a detail page `?id=7`, a search `?q=…`, a session `?sid=…` — are read with `map=` too. A page
scanned with "Save full page addresses" off has no query in its saved address; give the address to fetch in its
`PageOptions(url=...)`.

`map=` takes a line of `maps()`, a Page ID (`pg_…`), a map id, the alias of a page, or a map file.

## Where settings go

| Kind | Where | Which |
|---|---|---|
| **SDK settings** — the connection, the cache and the log, set once | `Olssigo(...)` only | `api_key` · `base_url` · `cache` · `transport` · `timeout` · `log_level` |
| **Defaults** — usually set once, but a page may need another value | `Olssigo(...)` · a page's `PageOptions(...)` · a call | `raise_on` · `spares` · `pagination` · `list_headers` · `thresholds` · `auto_replace` · `wait` |
| **One page** — the address to fetch it from and your own values | `PageOptions(...)` in `Olssigo(pages=[...])` | `url` · `extra` (and the defaults above, for that page) |
| **Facts about this response** | the call only | `status` · `headers` · `final_url` · `rendered` · `page_no` · `map` |

The call's argument wins, then the page's `PageOptions`, then `Olssigo(...)`. Every one is `None` by default, and
`None` means "the value above" — so passing nothing is the usual case:

```python
from olssigo import AutoReplace, Verdict

olssigo = Olssigo(api_key="olg_...", auto_replace=AutoReplace.NEVER, raise_on=())
page = olssigo.read(html, url=url, raise_on=(Verdict.STALE,))   # this page only: stale raises MapStale
```

- `api_key` is required. The SDK reads no environment variables — read your key from wherever you keep it.
- `base_url` — another server (a local stack).
- `cache` — where maps are kept: the folder `~/.olssigo` by default; a folder (`"path"` or a `pathlib.Path`) for
  another; `MemoryCache()` for nothing on disk; or your own object with `get(name)` · `put(name, value)` · `delete(name)` (values
  are JSON). The folder is safe to delete — the next `maps()` downloads again. Below, "Requests to the server".
- `transport` — `fn(method, url, headers, body, timeout) -> (status, headers, body)` for your proxy, certificates or
  HTTP session. Do not follow redirects in it (your key would travel with them). `timeout` — seconds for one answer.
- `log_level` — which events also become lines on the `olssigo` logger: `LogLevel.WARNING` by default, `LogLevel.INFO`
  for more, `LogLevel.ERROR` · `LogLevel.OFF` for fewer (below, "Events").
- `raise_on` — verdicts you want as exceptions.
  `spares` — read with the page's spare maps when the current one no longer fits (default on). `thresholds` — the
  verdict's thresholds, `Thresholds(field_drop=0.7)` with only the ones to change (`record_ratio_low`,
  `record_ratio_high`, `field_drop`, `stale_field_share`, `pager_min_pages`, `field_empty_min_expected`); the defaults are the rule table's, the same as the browser extension's — other values can give another verdict than
  the extension on the same page. `auto_replace` and `wait` are for rebuilding (below).
- Every other value (intervals, limits) is in `olssigo.settings`.

One `Olssigo` is safe to share between threads. `read` · `fetch_plan` · `schema` · `map` · `options` · `capture_script` ask the server
nothing and take no lock, so they are pure computation anywhere — threads, asyncio, other processes. Everything is
synchronous; in an async app run `maps()` and the rebuild calls with `asyncio.to_thread`. An `Olssigo` can be pickled:
another process gets its settings, its cache and the page list it loaded (a `transport` or `cache` of yours must be
picklable too — otherwise a `TypeError` names it).

## Requests to the server

Making an `Olssigo` asks the server nothing and writes nothing; the first `maps()` writes the cache. `maps()` is the
only call that loads. The page list comes whole — each line says its group, with the group tree — from
`GET /v1/sdk/sync` (up to 300 pages an answer, no map files). Then the map files of the pages `maps()` was asked for
(its `group` and subgroups, or every page) that are not cached yet come from `POST /v1/sdk/maps/batch`, 100 a request
(`BATCH_MAPS_MAX`): each page's current map **and its spare maps**, so a read can try the spares with no request.

| Call | Requests |
|---|---|
| `Olssigo(...)` | none |
| `maps()`, the first time | the list (900 pages: one request), then the files (900 pages with two extractions each: 18 requests) |
| `maps()` again | within the interval: none, or only the files of a group not loaded yet. After it: one list request — what changed since (new and edited maps, pages that moved group or got an alias, the tree if it changed) — and the new files of the pages asked for |
| `maps(group="grp_city")` | the same list; the files of that group only (a group id from the console, or `"default"`; subgroups included). A page of another group reads `no_map` with a `map_not_loaded` event until `maps()` is called with its group |
| `read` · `fetch_plan` · `schema` · `map` · `spare_maps` · `options` · `capture_script` | none — they use what `maps()` loaded, in this process or else in the cache folder |
| `rebuild` · `rebuild_result` · `adopt` · `revert` | their own requests. After `adopt` and `revert` the next read uses the new map without `maps()` |

The interval is the server's (`sync_after_seconds` in its answer; `SYNC_INTERVAL_SECONDS` when it says nothing). It is
kept in the cache folder, so every process sharing the folder waits the same, and a new process within it asks nothing.

A request with no answer or a 5xx is tried again (`SERVER_RETRIES`, waiting `SERVER_RETRY_SECONDS`, doubled each time)
when it only reads — the map download too, though it is a POST; a rebuild, an adopt or a revert is sent once. A map
file still not downloaded in the end makes its page `no_map` with `map_not_loaded` (`data.cause: "download_failed"`)
until the next `maps()`, which asks for the missing files again even within the interval. A 429 when `maps()` starts, with maps already loaded, is not waited for: the loaded maps are used, with a
`throttled` event (`data.retry_after`), and the list is not asked again before that time. A 429 in the middle of a
large list, or on the first run, is waited out as the server says (longer than `RETRY_AFTER_MAX_SECONDS`:
`ServerUnavailable`; the list goes on from where it stopped next time). With no answer at all and a list in the cache,
the cached list is used, with a `cached_maps` event (`maps().events`); with nothing cached, `ServerUnavailable`.

Every request says the newest map file version this SDK reads (`X-Olssigo-Map-Max`, `settings.MAP_VERSION_MAX`). A map
newer than that still comes into the cache, but the SDK does not read it: `maps().events` has one `map_too_new` per
page, a read of that page uses a spare map this SDK reads, else it is `no_map` — never an exception — and a rebuild of
it is `skipped` (`sdk_too_old`). `pip install -U olssigo` reads it.

Maps are kept in `~/.olssigo` (`settings.CACHE_DIR`), which only you can read (folders 0700, files 0600 — a map file
holds the page's saved address): `maps/<map id>` per map file and `accounts/<account>/sync` — the page list, its cursor,
the interval and which map files were written when. A map file never changes once written, so it is downloaded once;
the page list keeps a cursor, so the next `maps()` asks only for what changed. After a list, a map file no page points
at any more (current or spare) is deleted once it is older than `CACHE_KEEP_SECONDS` (a day — another process may have
just written it); a cache of your own is cleaned the same way through its `delete`. A folder from an older SDK is read
again from the server; files an older layout left are not cleaned (delete the folder if you like). Several processes
may share the folder: every write goes to a temporary file and is renamed into place. A folder that cannot be
written (a read-only file system) is replaced by memory for the run, with one warning line — pass `cache=` a folder
you can write, or `MemoryCache()` to say so. What you read never goes to the server.

## The page

| Field | Meaning |
|---|---|
| `page.verdict` | one word — `ok` · `degraded` · `stale` · `blocked` · `gone` · `unavailable` · `moved` · `needs_browser` · `no_map` (`Verdict`) |
| `page.ok` | **can the data be used** — `True` for `ok` and `degraded` |
| `page.reasons` | why — sentences for people: log them, do not parse them. Tell cases apart in code with `page.verdict` (a constant) and `page.signals` (numbers) |
| `page.page_id` | the page's Page ID — `None` for a map file and for `no_map` |
| `page.candidates` | when the verdict is `no_map` because several of your maps are on this path: their Page IDs (none is chosen — read with `map=`). Otherwise empty |
| `page.page_key` | the page's key, as `maps()` and the server give it (made when the page was scanned, not from its address) — `None` for `no_map` |
| `page.lists` · `page.single_records` | per unit: `key`, `name`, `verdict`, `reasons`, boxes → rows (`fields`, `actions`), `pagination`, `signals` |
| `page.signals` | per unit key — the scan's numbers next to this read's (see below) |
| `page.next_page` | the next page's address, when the map has a pager |
| `page.map_id` · `page.map_role` | which map read it — `current`, or `spare` (another extraction of the page — `MapRole`) |
| `page.retry_after` | seconds to wait, when the site said so: a 429, a 503 with `Retry-After` (also on `PageBlocked.retry_after`), or `unavailable` |
| `page.advice` | what to try next — `Advice`s, cheapest first, each with `kind` · `why` · `data` · `text`; empty for `ok` and `degraded` (below, "What to try") |
| `page.challenge_marks` | the page looks like a human check (below, "What to try") — only the advice uses it |
| `page.to_dict()` · `page.to_json()` | plain JSON (the rows are its `records`) |

### What a map reads

`page.records()` — the rows the map read: flat, each led by `list_key` (the list's key), then the fields, like the
extension's download. By default only the units that read right (`ok` · `degraded`): a page that is `stale` as a whole
still gives the rows of its lists that fit, so you can store those with `page.records()` as usual.
`page.records(all_units=True)` gives every unit's rows (to look into a broken one), `page.records(list_key="…")` one
list's rows. Empty when nothing was read. The JSON's `records` are the same rows. What a map reads is a method — more
ways of reading will sit next to it; the page's state (`verdict` · `ok` · `signals` …) is attributes.

Each field value is text, a list of texts (`many`), a `{"key", "value"}` pair, md text, or `null`.

A record with no value in any field is not a row. A list can also name what its records always have
(`required_kinds` — some of `title`, `link`, `image`): a record with no value in any field of those kinds is not a row,
even if other fields have values — a widget or a promo box that the record selector also catches drops out this way.
One of the kinds is enough. Fields turned off still count here; their values stay out of the row. When every record
caught drops out, the unit reads as `all_empty`.

Rows carry no identity. What makes two rows the same is yours to decide — you know your data: the link column when it
holds a real address, otherwise the columns that never change (number, title, date). Leave out columns that change on
their own, such as view counts, or the same post comes back as a new row:

```python
import hashlib
import json


def key_of(page, row):
    """Yours: the link when it is a real address, else the columns that never change (not view counts)."""
    link = row.get("link")
    stable = link if isinstance(link, str) and link.startswith("http") else json.dumps(
        {k: v for k, v in row.items() if k not in ("list_key", "views")}, sort_keys=True, ensure_ascii=False)
    return page.page_id, row["list_key"], hashlib.sha256(stable.encode("utf-8")).hexdigest()[:16]


for row in page.records():
    upsert(key=key_of(page, row), value=row)
```

What each verdict means:

| Verdict | When | What to do |
|---|---|---|
| `ok` · `degraded` | the map fits (`degraded`: some fields came back empty or the count changed a lot) | use the data |
| `stale` | the map no longer fits the page — also when a list comes back empty. For a page whose list may rightly be empty (no search results, no posts today), look at `page.signals[key]["records"]["now"]` | rescan it in the extension, or `rebuild` |
| `needs_browser` | the plain HTML has no records (the map says so, or the page turned into a script page) | fetch with a browser, `read(..., rendered=True)` |
| `blocked` | 403 · 429 · 503, a challenge page, or a page much smaller than the map's — another screen came instead (a block, check, sign-in or maintenance screen), reasons `page elements 3405 -> 19` or `page elements 19 < records 40` | change how you fetch (`page.retry_after`) — a rescan will not help |
| `gone` | 404 · 410 | the page is gone — tidy it up in your drawer |
| `unavailable` | 500 · 502 · 504 | try again later |
| `moved` | you asked for the map's page and were sent to another (`final_url` — home page, sign-in). Asking for another address that lands on the map's page is not moved | check the address or the sign-in |
| `no_map` | none of your maps covers this address — or several on its path do (`page.candidates`) | scan it in the extension — or pass `map=` |

`page.advice` gives the same in code, cheapest first, with the evidence (below, "What to try").

`gone`, `unavailable` and `moved` are told from the response before the verdict table; then the table decides, the
same as the extension. When your `url` has no map but
`final_url` is a page with one, that map reads it.

**Exceptions** are for the SDK and the service only, all `olssigo.errors.OlssigoError`: `KeyRejected` (wrong or rotated
key — make a new one in the console), `ServerUnavailable` (no answer and nothing cached), `ServerMismatch` (the server
does not take the SDK's requests — a path it does not have, or the first list refused; e.g. a server older than this
SDK, or `base_url` pointing elsewhere; `err.path`), `UnknownMapVersion` (only for a map file you pass to `read(map=…)`
that is newer than this SDK reads — `pip install -U olssigo`), and `ValueError` · `TypeError` for wrong arguments. A verdict you list in `raise_on` raises its exception, carrying the page
(`err.result`): `MapStale` (with `err.units`) · `NeedsBrowser` · `PageBlocked` (with `err.retry_after` for a 429 or a 503 with `Retry-After`) · `PageGone` · `PageUnavailable`
(with `err.retry_after`) · `PageMoved` (`err.final_url`) · `NoMap`.

The result types come from `olssigo` too, for your type hints: `Page` (`read`), `MapList` · `MapLine` (`maps`,
`revert`), `Rebuild` (`rebuild` · `rebuild_result` · `adopt`), `FetchPlan`, `Schema`.

## What to try

The verdict says what happened. `page.advice` says what to try next: a list of `Advice`, cheapest first. Advice is a
guess from what the read saw — read `why` (the evidence) before you follow it. The verdict stays as it is, and the
SDK tries nothing itself: it does not fetch, retry, open a browser or use a proxy. It never suggests a way past a
block (no captcha solving); for a human check it suggests slowing down, a session a person has already verified, or
the site's official API.

| Field | Meaning |
|---|---|
| `kind` | `AdviceKind` |
| `why` | the evidence: the page's reasons, and for a block also `read without a browser` · `human-check marks on the page` · `bot protection now seen: <vendors>` |
| `data` | the values to try it with — fixed per kind, `None` when unknown (below) |
| `text` | one sentence for people (logs, messages) |

The order, by verdict (the first row that applies):

| Verdict · evidence | Advice, in order | `data` |
|---|---|---|
| `ok` · `degraded` | none | |
| `blocked` · `robots.txt now disallows` | `STOP` | |
| `blocked` · `sign-in now required` | `SIGN_IN` | |
| `blocked` · `http 429`, or `http 503` with `Retry-After` | `WAIT` → `SLOW_DOWN` | `retry_after` · `delay` |
| `blocked` · anything else (another page, 403, 503 without `Retry-After`, new bot protection), read from plain HTML | `RENDER` → `CHALLENGE` when the page has human-check marks, else `CHANGE_NETWORK` | `viewport` · `locale` · `wait_for` / `vendors` / `proxy` |
| the same, read with `rendered=True`, with human-check marks or new bot protection | `CHALLENGE` → `SLOW_DOWN` | `vendors` · `delay` |
| the same, read with `rendered=True`, neither | `CHANGE_NETWORK` → `SLOW_DOWN` | `proxy` · `delay` |
| `unavailable` | `RETRY_LATER` | `retry_after` |
| `needs_browser` | `RENDER` | `viewport` · `locale` · `wait_for` |
| `moved` | `CHECK_ADDRESS`, then `SIGN_IN` if the map's page needed sign-in | `final_url` |
| `gone` | `REMOVE` | |
| `stale` | `RESCAN` (rescan in the extension, or `rebuild()`) | |
| `no_map` | `CHOOSE_MAP` (several maps fit), `LOAD_GROUP` (its group is not loaded), `UPGRADE` (the map is newer than this SDK reads), else `SCAN` | `candidates` / `group_id` |

The values come from the map's fetch hints (`fetch_plan(map)` — `viewport`, `locale`, `wait_for`, `delay`, and `proxy`
only when one was set for the page in the extension; otherwise `None`) and from the response (`retry_after` from
`Retry-After`, `final_url`). `vendors` are the bot-protection vendors seen on this page; "new" means the map did not
have them.

**Human-check marks** (`page.challenge_marks`): a `script` or `iframe` address, or an element's `id`, `class` or `name`,
contains `captcha` or `challenge` (any case), and the page has an `input`. The verdict never uses this — sign-in and
comment forms of ordinary pages carry such widgets — and the advice looks at it only after a `blocked` read.

```python
from olssigo import AdviceKind

page = olssigo.read(html, url)
first = page.advice[0] if page.advice else None
if first and first.kind == AdviceKind.RENDER:
    page = olssigo.read(browser_fetch(url, first.data), url, rendered=True)
elif first:
    log(url, first.text, first.why)
```

## Constants

Compare with these instead of typing the words — a typo in a name is an error, a typo in a text is a condition that is
silently never true. Each constant is also its text (`Verdict.STALE == "stale"`; `json.dumps` and f-strings give
`"stale"`), so the page's JSON is plain text and a value read back from your database compares the same way. Arguments
take either (`raise_on=(Verdict.STALE,)` or `("stale",)`).

| Constant | For | Values |
|---|---|---|
| `Verdict` | `page.verdict` · `raise_on` | `OK` · `DEGRADED` · `STALE` · `BLOCKED` · `GONE` · `UNAVAILABLE` · `MOVED` · `NEEDS_BROWSER` · `NO_MAP` |
| `EventKind` | `event.kind` | every kind in the table below (`STALE` … `MAP_REPLACED` … `RESCAN_UNMEASURED`) |
| `RebuildStatus` | `result.status` | `REPLACED` · `READY` · `REJECTED` · `SKIPPED` · `FAILED` · `PENDING` |
| `RebuildReason` | `result.reason` · `RevertRefused.reason` | `CHECK` · `KEYS_CHANGED` · `CANDIDATE_CHANGED` · `SDK_TOO_OLD` · `NO_MAP` · `STATUS` · `OTHER_PAGE` · `INTERVAL` · `LIMIT` · `SAME_PAGE` · `TOO_MANY_NODES` · `RESCANS_OFF` · `NO_CREDITS` · `SERVER` · `NOT_FOUND` · `NOT_SDK_MAP` · `FAILED` · `EXPIRED` |
| `AutoReplace` | `auto_replace` | `NEVER` · `ALWAYS` · `SAME_KEYS` (`False` · `True` are taken too) |
| `MapRole` | `page.map_role` | `CURRENT` · `SPARE` |
| `RobotsState` | `fetch_plan(map).robots` | `ALLOWED` · `DISALLOWED` · `UNKNOWN` |
| `PagerKind` | `fetch_plan(map).pager` · `schema(map).units[].pager` · `page.lists[].pagination.kind` | `NUMBERED` · `NEXT` · `MORE` |
| `FetchMode` | `fetch_plan(map).mode` | `HTTP` · `BROWSER` · `UNKNOWN` |
| `UnitKind` | `schema(map).units[].kind` | `LIST` · `RECORD` |
| `LogLevel` | `Olssigo(log_level=...)` | `INFO` · `WARNING` · `ERROR` · `OFF` |
| `AdviceKind` | `page.advice[].kind` | `WAIT` · `SLOW_DOWN` · `RETRY_LATER` · `RENDER` · `SIGN_IN` · `CHANGE_NETWORK` · `CHALLENGE` · `CHECK_ADDRESS` · `REMOVE` · `RESCAN` · `STOP` · `SCAN` · `CHOOSE_MAP` · `LOAD_GROUP` · `UPGRADE` |

```python
from olssigo import EventKind, Verdict

if page.verdict in (Verdict.GONE, Verdict.MOVED):
    log(page.url, page.verdict)


for event in page.events:                                 # what happened during the read
    if event.kind == EventKind.SPARE_USED:
        log("read with a spare map", event.page_id, event.data["spare_map_id"])
    if event.kind == EventKind.MAP_REPLACED:
        log("rebuilt", event.map_id, event.data["key_changes"])
```

## Events

Events say what happened during a call, always — whatever the verdict and whether it raises. They ride on what the
call returns: `page.events` (a read — its verdict's events, a spare map, a map not loaded) ·
`result.events` (`rebuild` · `rebuild_result` · `adopt`) · `maps().events` (new current maps, the cache answering, the
server asking to wait) · the line
`revert()` returns (`line.events`). A verdict in `raise_on` raises with the page: `err.result.events`. `e.kind` ·
`e.page_id` · `e.alias` (the page — the name to alert by; `None` for a map file) · `e.map_id` · `e.unit` · `e.reasons`
· `e.data`; `e.to_dict()` is JSON for your queue (`page.to_dict()` carries them under `events`), and
`olssigo.options(e.page_id).extra` is where your own values for that page are.

**To tell people**, use the `olssigo` logger: each event is a line on it, at its level in `settings.EVENT_LEVELS` —
`rescan_failed` is an error; the verdicts, `cached_maps`, `throttled`, `map_not_loaded`, `map_too_new`, `map_replaced` (a rebuilt map
may change list keys — your store should know) and rebuilds that did not go through are warnings; `spare_used`, `map_refreshed` and the other
rebuild steps are info — when that level is at or above `log_level` (`WARNING` by default). The line names the page by
its alias, or its Page ID. A script that set up no logging gets one handler to stderr; an app with its own logging gets
none — its configuration decides where the lines go. To send them to Slack or mail, add a handler:

```python
import logging


class Alerts(logging.Handler):
    def emit(self, record):
        log("alert", self.format(record))                   # your chat · mail · pager


logging.getLogger("olssigo").addHandler(Alerts(logging.WARNING))
```

**To act in code**, read `page.events` · `result.events` — the lines and the events are independent: `log_level` only
chooses lines, every event is on the result.

| `kind` | When |
|---|---|
| `stale` · `blocked` · `gone` · `unavailable` · `moved` · `needs_browser` | the verdict |
| `degraded` | some fields came back empty or the count changed a lot — the data is usable |
| `other_page` · `read_without` · `vendor_seen` · `link_not_address` | worth knowing about the read |
| `spare_used` | a spare map read the page (below) |
| `map_not_loaded` | the page is in your list but its map file was not loaded — `data.cause`: `not_in_group` (call `maps()` with its group, `data.group_id`) · `download_failed` (`maps()` could not download it — call it again) |
| `map_too_new` | the page's map is a newer version than this SDK reads (`data.version` · `data.max`) — upgrade olssigo. Once per page in `maps().events`; a read uses a spare this SDK reads (`map_role: spare`), else is `no_map` |
| `map_refreshed` | `maps()` brought a new current map for the page (`data.previous_map_id` · `data.map_id`) |
| `cached_maps` | the server did not answer; the cache did |
| `throttled` | the server asked to wait (`data.retry_after` seconds); the maps already loaded were used |
| `rescan_submitted` · `rescan_ready` · `rescan_unchecked` · `map_replaced` · `rescan_rejected` · `rescan_skipped` · `rescan_failed` · `map_reverted` · `viewport_mismatch` | rebuilding (below) |

"Tell me only when it changed" needs the previous verdict — keep it in your store and compare; every event and page
carries the map id, the unit and the verdict to compare with.

## When a page breaks

`read` does the first steps itself:

1. The current map reads the page — done (`page.map_role` is `current`).
2. It is `stale`: the same HTML is read with the page's **spare maps** — other extractions of the same page, for sites
   that switch layouts (A/B). The newest one that reads `ok` is used (event `spare_used`, `page.map_role: "spare"`).
   Spare files come with `maps()`; the map that fit last is tried first next time. `spares=False` skips this.
3. None fits: `stale` — `read` asks the server nothing. Rescan the page in the extension (the new map comes in with the
   next `maps()`, event `map_refreshed`) — or **rebuild** the map from your own browser. `read` never rebuilds by
   itself (it needs a browser):

```python
from olssigo import RebuildReason, RebuildStatus

result = olssigo.rebuild(tab)              # a Playwright page or a Selenium driver already on the page
if result.status == RebuildStatus.SKIPPED and result.reason == RebuildReason.RESCANS_OFF:
    log("turn on rebuilding in the console's API key page")
elif result.status == RebuildStatus.READY:
    olssigo.adopt(result)                  # checked on your screen — make it the page's map
```

`rebuild` takes a Playwright sync page or a Selenium driver and runs the capture script with it (the SDK imports
neither). Any other browser — async Playwright, a remote browser service — runs the script itself:

```python
script = olssigo.capture_script(m)         # open the page with fetch_plan(m).viewport and .locale
captured = run_in_my_browser(script)       # what the script returns
result = olssigo.rebuild(captured)
```

| `result.status` | |
|---|---|
| `replaced` | the rebuilt map is the page's current map now |
| `ready` | it passed the check and was not adopted (`auto_replace=False`) — `olssigo.adopt(result)` |
| `rejected` | `result.reason`: `check` (it does not read the screen you captured) · `keys_changed` (`auto_replace=AutoReplace.SAME_KEYS`) · `candidate_changed` · `sdk_too_old` (the rebuilt map is a newer version than this SDK reads — left on the server) |
| `skipped` | not submitted — `result.reason`: `no_map` · `status` (the page did not answer 200) · `other_page` · `interval` · `rescans_off` · `limit` · `same_page` · `too_many_nodes` (the page has more nodes than the model takes — checked before sending when the model's limit is known, else as the server answers) · `sdk_too_old` (the page's map is newer than this SDK reads, or the server takes this rebuild only from a newer SDK) · `no_credits` · `server` |
| `failed` | the server could not rebuild it |
| `pending` | not done yet — keep `result.ticket` (JSON) and ask later with `olssigo.rebuild_result(ticket)` |

`result.key_changes` says which list and field keys carry over; `result.map_id` is the rebuilt map.

- Rebuilding is off until you turn on **Allow the SDK to rebuild maps** on the console's API key page (each rebuild
  spends credits like a scan); while it is off a rebuild is `skipped` with `rescans_off`.
- Only the page's nodes (and its address, viewport, scroll) go to Olssigo — not its HTML. The rebuilt map is checked
  here, on the screen you captured (it must read `ok` with records), then adopted or not by `auto_replace`
  (`AutoReplace`): `NEVER` (default) gives `ready`; `ALWAYS` adopts; `SAME_KEYS` adopts only when every list and field
  key carries over (your table's columns stay). `wait` is how long `rebuild` waits for the server (default 0: `pending`, ask in your next run).
- The server joins the rebuilt map to the previous one the way the extension does on a rescan — where a list's key
  cannot carry over, `map_replaced` lists the key changes. The server keeps one rebuild per page at a time and a daily
  limit per page.
- The capture script reads the page as it is when you call it — scroll or click first if the records load later. It
  also fetches the page once more without cookies and keeps only its structure (tags, classes, positions, the shape of
  values — no text, no addresses). That structure, its status and the next-page links go with the rebuild, and the
  server measures the rebuilt map from them the way it measures the extension's scans — so `fetch_plan` and the verdict
  work on a rebuilt map like on any map. The SDK measures nothing itself; the adopt carries only the hash of the
  candidate it checked, and the adopted map is the server's candidate as it is.
- The captured page (the rendered HTML) never leaves the SDK: it is the screen the candidate is checked on, kept in the
  process only while its rebuild is `pending` or `ready` (at most `settings.RESCAN_SCREENS_MAX`, the oldest go first).
  In another run, or once it is gone, pass it again with `rebuild_result(ticket, captured=...)`; without it the
  candidate is not checked — it stays `ready` (event `rescan_unchecked`), even with `auto_replace=True`.
- The SDK adopts the candidate it checked: if the map was edited in the extension in between, the new candidate is
  checked again once. A candidate that fails the check is reported to the server as not used, and the server does not
  rebuild that same screen again for a while (`same_page`).
- `olssigo.revert(map)` undoes a map the SDK rebuilt (maps made in the extension are refused: `RevertRefused`) and
  gives the page's line as `maps()` would (a `MapLine`, with `options` and the call's `events`).
- Pages that are gone, down, blocked or redirected are never rebuilt — those are not map problems.

Limits: a page keeps three extractions, so a site with more than three layouts pushes the oldest out. The memory of
which map fit last lives in your process only.

## Paging

The SDK never fetches the next page — your loop does. Pass the page's map (`map=`) and the page number (`page_no=`):
an address you page to may not find the map by itself (two boards on one path tell themselves apart by the query),
and from page 2 on the record counts are not compared with the scan.

When the map has a pager, follow `page.next_page`:

```python
line = olssigo.maps()[0]
url, page_no = line.url, 1
while url and page_no <= 3:
    html = requests.get(url, timeout=30).text
    page = olssigo.read(html, url, map=line, page_no=page_no)
    save(page.records())
    url, page_no = page.next_page, page_no + 1
```

A numbered pager also gives its page addresses before you fetch (up to the last page seen at scan time):

```python
addresses = [p["url"] for p in olssigo.fetch_plan(line).pages()]
```

`kind` is `PagerKind.NUMBERED`, `NEXT` or `MORE`. A `MORE` button has no address: click `next.selector` in a browser
(`page.lists[i].pagination.next.selector`) and read the page again.

When the map has no pager, make the addresses yourself — one line of your code:

```python
for n in range(2, 4):
    url = f"{line.url}?page={n}"
    page = olssigo.read(requests.get(url, timeout=30).text, url, map=line, page_no=n)
```

An address on the map page's path read with `page_no` 2 or more is that page, not another (`other_page`).

When the map caught a wrong pager, turn it off for that page: `PageOptions("Notices", pagination=False)` (or
`pagination=False` on `Olssigo(...)` or one `read`). The read then has no `next_page` and no `lists[].pagination`,
a pager that disappeared is not `degraded`, and `page.read_without` says `"pagination"`.

**Headers.** A list's headers (the title above it, a link in it) come in each row as `_list_title` · `_list_href`
(`_list_title_1` … for more), in `page.lists[i].boxes[j].headers`, and as the list's `name` when the map takes it from
a header. `list_headers=False` leaves them out of the result. The verdict, the rows and how they are grouped
(`_list_key`, when the map tells boxes apart by a header) stay the same; `page.read_without` says `"list_headers"`.

## Before you fetch

A map is a hint, also about fetching: it remembers how its page was fetched when it was scanned. `olssigo.fetch_plan(m)`
gives those fetch hints as a `FetchPlan`, with the conclusion drawn:

| Field | |
|---|---|
| `url` | the address to fetch (`PageOptions.url`, else the saved address) |
| `mode` | `FetchMode.HTTP` when every list was in the plain HTML and no field is known to have been missing from it, `BROWSER` when a list or a field was not (or whether the lists were is unknown and the page is rendered by scripts), else `UNKNOWN` |
| `wait_for` | in a browser, a selector to wait for — a text field filled in every record at scan time |
| `viewport` · `locale` | the screen size and languages of the scan |
| `delay` | seconds between requests to the site — robots.txt's crawl-delay or the delay you set in the extension, the larger |
| `robots` · `sign_in` · `proxy` · `antibot` · `charset` | robots.txt then (`RobotsState`), whether sign-in was needed, the proxy you set, bot protection seen, the encoding |
| `pager` · `pages(upto=None)` | the first pager's `PagerKind`, and a numbered pager's page addresses |
| `grew_on_scroll` | the keys of the lists whose records grew when the scan scrolled to the bottom once |
| `measured_at` · `evidence` | when it was measured, and the measurements behind all this — `evidence["ready"]` per list, with `grew_on_scroll` (`True` · `False` · `None`) |

It was measured once, in the map maker's browser: from your address or region it may differ (a plain request that
worked then may be blocked now). The SDK never fetches with it — your code picks:

`grew_on_scroll` — per list, `evidence["ready"][i]["grew_on_scroll"]` — is an observation from the scan: the window was scrolled to the
bottom once and more of that list's records appeared. The HTML you fetch may hold only the first batch; whether to
scroll is up to your code. `False` means none appeared then, not that the page never loads more; `None` when it was not
measured (page checks off, an older map). It does not change `mode`.

```python
plan = olssigo.fetch_plan(m)
if plan.mode == FetchMode.HTTP:
    html = requests.get(plan.url, timeout=30).text
else:
    tab.set_viewport_size(plan.viewport or {"width": 1440, "height": 900})
    tab.goto(plan.url)
    html = tab.content()                       # after waiting for plan.wait_for, when there is one
```

`olssigo.schema(m)` says what reading with the map gives, to make your tables first: per unit `list_key`, `kind`
(`UnitKind`), `name`, `fields` (`key` · `type` · `attr` · `many` · `pair`), `columns` — the keys of a row of
`page.records()`, in order (a list with several layouts gives each row only its own layout's fields; `columns` holds
them all) — the counts seen at scan time, and the pager.

`olssigo.maps()` loads and lists your pages with a map (`page_id` · `url` · `alias` · `page_key` · `map_id` · `group`
with `maps(group=…)` · `options`). `olssigo.map(m)` gives a page's map file itself (the JSON the server keeps — to look
at its selectors, or to debug), `None` when there is no such map; `olssigo.spare_maps(m)` its spare maps, newest first.
Each is a copy. `fetch_plan` · `schema` · `map` · `spare_maps` send no request.

## What the verdict does not notice

The verdict compares the page with what the scan saw: counts, how full each field is (half the rows emptying, or a
field only some records had now empty in all of them while the scan says at least three should have it), the
shape of its values, whether a field that differed by row now holds one value, and the text of headers and labels — the
same table as the extension. Breaks that leave all of these as they were read `ok`. We test these on purpose and list
them here:

- **A field that was always filled is empty in some rows** (a few new posts in another template): fewer than half
  the rows is not flagged.
- **A rare field disappears where only one or two values were expected** (a badge on 1 of 20 records): fewer than
  three expected values (`field_empty_min_expected`) cannot be told apart from chance. A field that only thins out is
  not flagged either.
- **Every link or image becomes the same** (`#`, one icon): the scan does not record that links differed by row.
- **Images left as `data:` placeholders** (lazy loading in plain HTML): a placeholder is a value.
- **Two short text columns swap places** (department ↔ author): both are short text, so the shapes match.
- **A date format changes** (`2026-11-25` → `4 hours ago`): the values are still right. They are stored as the page
  shows them, and the verdict does not tell you the format changed.
- **Rows of the same kind appear next to the list** (a "most read" box with the same row markup inside the same
  container): they are counted as records. Fewer than twice the scanned records is not flagged.
- **A whole section disappears from a map that reads the page as one flat list**: the count drops, but less than half.
  A map with one list per section marks that section `stale`.
- **Different content in the same structure after a rebuild**: when a rebuilt map's list carries the old key, the new
  content goes on under that key. `map_replaced` lists the key changes, so check what the list now holds.
- **Values the page does not show**: a layout that leaves a field out reads `ok` without it.
- **A block screen and a maintenance or error screen**: both are a small page instead of the map's, so both are
  `blocked` — what to do is the same (leave the map alone), but the verdict does not say which.
- **A block screen of a page drawn by scripts, read without `rendered=True`**: plain HTML is measured against the
  map's raw HTML, which for such a page is a small shell, so the block screen does not look smaller and the page reads
  `stale` (or `needs_browser`). Pass `rendered=True` for HTML from a browser. A map scanned before the page sizes were
  kept (or scanned far down an endless list) has no size to compare: a rendered read still catches a screen with
  fewer elements than the scan's records, a plain read does not.
- **Rows that load when you scroll**: the SDK reads the HTML you give it. Scrolling is part of fetching — the fetch
  hints say only what the scan saw (`grew_on_scroll`), and a list whose rows appeared only after a longer wait, or
  that fills existing rows without adding new ones, reads `False`.

The first three are common on pages that did not change at all (news front pages whose posts differ, lazy images), so
they are not alarms. Each unit carries `signals` instead — the scan's numbers next to this read's — and you set your own
thresholds:

```python
for key, s in page.signals.items():
    for field, f in s["fields"].items():                  # None = the scan did not record it, or nothing was read
        if f["fill_scan"] == 1 and f["fill_now"] is not None and f["fill_now"] < 0.8:
            log(f"{key}.{field}: empty in {1 - f['fill_now']:.0%} of rows")
        if f["placeholder_now"] and f["placeholder_now"] > 0.5:
            log(f"{key}.{field}: mostly placeholders — fetch with a browser?")
    counts = s["records"]                                 # {"scan": 20, "now": 18}
```

`signals[key].fields.<field>`: `fill_scan` · `fill_now` (share of rows with a value), `same_now` (every row holds the
same value now — None with fewer than three values), `placeholder_now` (share of `data:` values — link and image
fields), `shape_scan` · `shape_now` (value shape — the same shapes as the browser extension). They never change the verdict
or the events.
