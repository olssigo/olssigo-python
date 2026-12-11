# Olssigo SDK — guide

The details behind the [README](../README.md): every argument, what each field of a result means, the events, how a
map is found and rebuilt, what goes to the server and what the verdict does not notice.

## Inside the scraper you have

A script with its own address list may leave `map=` out: `read(html, url=url)` finds the map by the address among the
maps `maps()` loaded — a convenience for when there is one map on that path (below, "Finding a map by the address").
Load the group those pages are in first.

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
        for m in self.olssigo.maps(group="grp_city"):        # load the group once; the addresses are your maps
            yield scrapy.Request(m.url, self.parse, meta={"map": m.page_id, "page_no": 1})

    def parse(self, response):
        page_no, map_id = response.meta["page_no"], response.meta["map"]
        page = self.olssigo.read(response.body, response.url, map=map_id, page_no=page_no, status=response.status)
        yield from page.records()                            # the units that read (ok · degraded)
        if not page.ok:
            self.logger.warning("%s %s %s", response.url, page.verdict, page.reasons)
        if page.next_page:                                   # the same page's map, the next page number
            yield response.follow(page.next_page, self.parse, meta={"map": map_id, "page_no": page_no + 1})
```

**Playwright** — read the rendered page; when the map no longer fits, rebuild it from the page you have open:

```python
from playwright.sync_api import sync_playwright
from olssigo import AdviceKind, RebuildStatus

with sync_playwright() as p:
    browser = p.chromium.launch()
    tab = browser.new_page()
    tab.goto(url)
    page = olssigo.read(tab.content(), url=tab.url, rendered=True)
    if page.advice and page.advice[0].kind == AdviceKind.RESCAN:
        rebuilt = olssigo.rebuild(tab)                     # one call: collect · submit · check · (adopt)
        if rebuilt.status == RebuildStatus.READY:
            rebuilt = olssigo.adopt(rebuilt)
        if rebuilt.status == RebuildStatus.REPLACED:
            page = olssigo.read(tab.content(), url=tab.url, rendered=True)
    save(page.records())                                   # the units that read (ok · degraded)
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
    save(page.records())                                           # the units that read (ok · degraded)
    if not page.ok:
        log(m.alias or m.page_id, page.verdict, page.reasons)
```

- The names are fixed: `page` · `url` · `raise_on` · `spares` · `thresholds` · `auto_replace` · `wait` ·
  `rebuild_every` · `retry_unrepaired_every` · `units` · `extra`. Every name but `page` is given by name; an unknown name is a `TypeError`.
- `url` — the address to fetch the page from: `maps()` gives it as `m.url` (a page saved without its query, an
  address that needs a private value). Without it, `m.url` is the address saved with the page.
- `read` · `rebuild` · `fetch_plan` · `schema` · `map` find the page of the map they use and take its `PageOptions` — also when you read
  another address with `map=`. A map file (`map=dict`) has no page, so no `PageOptions`.
- Two `PageOptions` for one page, or an alias on two pages, is a `ValueError` (it names the Page IDs). A `PageOptions`
  for a page that is not scanned yet is fine — it applies once it is. A `PageOptions` that matches none of the maps
  loaded is not used; whether it took is in `m.options`. Only a Page ID loaded with `maps(page_ids=…)` that has no
  map gives a warning line on the `olssigo` logger (once) — a group need not hold every page, so no other one does.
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
(`m.url`). `read(html, url=url)` without `map=` looks only among the maps loaded (below, "Loading maps"): it takes the
map whose saved address fits `url` — extra pairs such as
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
| **Defaults** — usually set once, but a page may need another value | `Olssigo(...)` · a page's `PageOptions(...)` · a call | `raise_on` · `spares` · `pagination` · `list_headers` · `thresholds` · `auto_replace` · `wait` · `rebuild_every` · `retry_unrepaired_every` |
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
  the extension on the same page. `auto_replace`, `wait` and `rebuild_every` are for rebuilding (below).
- Every other value (intervals, limits) is in `olssigo.settings`.

One `Olssigo` is safe to share between threads. `read` · `fetch_plan` · `schema` · `map` · `options` · `capture_script` ask the server
nothing and take no lock, so they are pure computation anywhere — threads, asyncio, other processes. Everything is
synchronous; in an async app run `maps()` and the rebuild calls with `asyncio.to_thread`. An `Olssigo` can be pickled:
another process gets its settings, its cache and the page list it loaded (a `transport` or `cache` of yours must be
picklable too — otherwise a `TypeError` names it).

## Loading maps

`maps()` loads only what you name, and there is no "load everything". Give one of:

- `group=` — a group ID from the console, or `"default"` (where a page is until you move it). The group comes with its
  subgroups. A group name works too when one group alone has it (case aside); a name more than one group has is a
  `ValueError` that names their IDs. Names repeat and change, IDs do not — a script that keeps running is better off
  with the ID (the extension's group menu · **Copy group ID**, or the account page).
- `page_ids=` — a list of Page IDs (`pg_…`). For picking a few maps; for many, put them in a group and load the
  group. A long list goes in requests of 100 (`PAGE_IDS_MAX`), each counted by the server's limit.

Neither, both, an empty list or something that is not a Page ID (an alias, say) is a `ValueError` before anything is
sent; a group that does not exist is a `ValueError` too.

With many maps, split them into groups and load the groups you use. The default group is read by going through your
whole account, so its first load takes long when you have many maps; any other group is read by itself.

A process may load several targets — `maps(group="a")`, then `maps(group="b")`. Reads (`read(html, url)`,
`map="pg_…"`, an alias) look among everything loaded so far, and only there: a page not loaded is `no_map`.

What changed in the extension reaches your script when you call `maps()` again after the interval — one request for
everything loaded, however many targets:

| In the extension | Seen by the next `maps()` |
|---|---|
| a new page scanned into a loaded group | its line and map files come in |
| a page scanned again, or its map edited | the new map is the page's current one (event `map_refreshed`) |
| a page or its maps deleted | its line goes |
| a page moved into a loaded group, or out of it | it comes in, or goes |
| a subgroup moved into or out of a loaded group | that group is loaded again |
| a loaded group deleted | it is dropped; `maps(group=…)` with it is a `ValueError` |

## Requests to the server

Making an `Olssigo` asks the server nothing and writes nothing; the first `maps()` writes the cache. `maps()` is the
only call that loads. A target's list — each line says its group, with the whole group tree — comes from
`GET /v1/sdk/sync` (up to 300 pages an answer, no map files); what changed afterwards comes from the same path with a
cursor, for every target loaded. Then the map files of the target's pages that are not cached yet come from
`POST /v1/sdk/maps/batch`, 100 a request (`BATCH_MAPS_MAX`): each page's current map **and its spare maps**, so a read
can try the spares with no request.

| Call | Requests |
|---|---|
| `Olssigo(...)` | none |
| `maps(group="grp_city")`, the first time | that group's list (900 pages: three requests), then its files (900 pages with two extractions each: 18 requests) |
| `maps(page_ids=[…])`, the first time | one request per 100 Page IDs, then their files |
| `maps(…)` again | within the interval: none, or only missing files. After it: one request — what changed since in everything loaded (new and edited maps, pages that moved group or got an alias, the tree if it changed) — and the new files of the target asked for |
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
holds the page's saved address): `maps/<map id>` per map file and `accounts/<account>/sync` — the targets loaded, their
lines, the cursor, the interval and which map files were written when. A map file never changes once written, so it is downloaded once;
the page list keeps a cursor, so the next `maps()` asks only for what changed. After a list, a map file no page points
at any more (current or spare) is deleted once it is older than `CACHE_KEEP_SECONDS` (a day — another process may have
just written it); a cache of your own is cleaned the same way through its `delete`. A folder from an older SDK is read
again from the server, and the map files it listed are cleaned the same way. Several processes may share the folder,
each loading its own targets: every write goes to a temporary file and is renamed into place, and a process that finds
another's write since it read the folder keeps both sets of targets. A folder that cannot be
written (a read-only file system) is replaced by memory for the run, with one warning line — pass `cache=` a folder
you can write, or `MemoryCache()` to say so. What you read never goes to the server.

## The page

| Field | Meaning |
|---|---|
| `page.verdict` | one word — `ok` · `degraded` · `stale` · `blocked` · `gone` · `unavailable` · `moved` · `needs_browser` · `no_map` (`Verdict`) |
| `page.ok` | **can the data be used** — `True` for `ok` and `degraded` |
| `page.reasons` | why — sentences for people: log them, do not parse them. Tell cases apart in code with `page.verdict` (a constant), `page.reason_kinds` and `page.signals` (numbers) |
| `page.reason_kinds` | the reasons as constants (`ReasonKind`), one per reason of the units, in order, without repeats — empty for a whole-page verdict (below, "Why, as constants") |
| `page.page_id` | the page's Page ID — `None` for a map file and for `no_map` |
| `page.candidates` | when the verdict is `no_map` because several of your maps are on this path: their Page IDs (none is chosen — read with `map=`). Otherwise empty |
| `page.page_key` | the page's key, as `maps()` and the server give it (made when the page was scanned, not from its address) — `None` for `no_map` |
| `page.lists` · `page.single_records` | per unit: `key`, `name`, `verdict`, `reasons`, `reason_kinds`, boxes → rows (`fields`, `actions`), `pagination`, `signals` |
| `page.signals` | per unit key — the scan's numbers next to this read's (see below) |
| `page.next_page` | the next page's address, when the map has a pager |
| `page.map_id` · `page.map_role` | which map read it — `current`, or `spare` (another extraction of the page — `MapRole`) |
| `page.retry_after` | seconds to wait, when the site said so: a 429, a 503 with `Retry-After` (also on `PageBlocked.retry_after`), or `unavailable` |
| `page.advice` | what to try next — `Advice`s, cheapest first, each with `kind` · `why` · `data` · `text`; empty for `ok` and `degraded` (below, "What to try") |
| `page.challenge_marks` | the page looks like a human check (below, "What to try") — only the advice uses it |
| `page.read_units` | the list keys `read(units=…)` read — `None` when every unit was read (below, "Reading only some units") |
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

### Why, as constants

Each reason sentence of a unit has one kind: `unit.reason_kinds` (in `page.units`, and `reason_kinds` on each unit of
`page.lists` · `page.single_records`) is in the same order as its `reasons`; `page.reason_kinds` gathers the units'
kinds without repeats. Compare these in code — the sentences carry numbers and may be worded better later.

| Sentence | `ReasonKind` | Verdict | Meaning |
|---|---|---|---|
| `no lists matched` | `NO_LISTS` | `stale` | the list's selector finds nothing on the page |
| `no records matched` | `NO_RECORDS` | `stale` | the records' selector finds nothing |
| `record not found` | `RECORD_NOT_FOUND` | `stale` | a single record's selector finds nothing |
| `record matched N` | `RECORD_MATCHED_MANY` | `stale` | a single record's selector finds N places |
| `every field empty` | `EVERY_FIELD_EMPTY` | `stale` | records were found, but no field has a value |
| `N of M fields empty` | `FIELDS_EMPTY` | `stale` | most fields that had values at the scan are empty |
| `structure changed` | `STRUCTURE_CHANGED` | `stale` | the rows are built differently, and there are fewer |
| `records A -> B` | `FEWER_RECORDS` | `degraded` | far fewer rows than at the scan |
| `more records A -> B` | `MORE_RECORDS` | `degraded` | far more rows than at the scan |
| `field K miss …` | `FIELD_MISS` | `degraded` | a field is empty more often than at the scan |
| `field K shape changed` | `FIELD_SHAPE` | `degraded` | a field's values look different — numbers for text, much longer or shorter |
| `field K same in all rows` | `FIELD_SAME` | `degraded` | a field that varied has one value in every row |
| `header K changed` · `label …` · `heading …` · `action …` | `TEXT_CHANGED` | `degraded` | a heading, label or button reads differently |
| `rendering changed` | `RENDERING_CHANGED` | `degraded` | the page draws its content another way |
| `pager gone` | `PAGER_GONE` | `degraded` | the links to the next pages are not found |
| `robots.txt now disallows` | `ROBOTS` | `blocked` | the site's robots.txt now disallows the page |
| `sign-in now required` | `SIGN_IN` | `blocked` | the page now asks for a sign-in |
| `bot protection appeared` | `BOT_PROTECTION` | `blocked` | bot protection the map did not have |
| `http N` | `HTTP_STATUS` | `blocked` | the site answered 403, 429 or 503 |
| `page elements X -> Y` | `PAGE_SHRANK` | `blocked` | the page is much smaller than the map's — another screen came |
| `page elements Y < records N` | `PAGE_SMALLER_THAN_RECORDS` | `blocked` | the page has fewer elements than the map has records |

A whole-page verdict (`gone` · `unavailable` · `moved` · `needs_browser` · `no_map`) has reason sentences (`http 404`,
say) but no `reason_kinds` — the verdict says it.

What the kinds can and cannot tell you. Records found but read wrong (`STRUCTURE_CHANGED` · `FIELDS_EMPTY` ·
`EVERY_FIELD_EMPTY` · `RECORD_MATCHED_MANY`) means the map's selectors are off. Nothing found (`NO_LISTS` ·
`NO_RECORDS` · `RECORD_NOT_FOUND`) means the site changed, or that part is not on the page right now, or it was not
drawn yet (it loads on scroll, or late) — the kinds alone cannot tell these three apart. To narrow it down you can
keep your own count in your store, say of runs in a row that found nothing; the longer you wait, the later a real
repair comes.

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
`revert` — with `last_rebuild`, below), `Rebuild` (`rebuild` · `rebuild_result` · `adopt` — with `retry_at` for an
`interval` skip), `FetchPlan`, `Schema`.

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
| `no_map` | `CHOOSE_MAP` (several maps fit), `UPGRADE` (the map is newer than this SDK reads), none when a loaded page's map file could not be downloaded (event `map_not_loaded`), else `SCAN` (load its group or page with `maps()`, or scan it) | `candidates` |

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
| `RebuildReason` | `result.reason` · `RevertRefused.reason` | `CHECK` · `KEYS_CHANGED` · `CANDIDATE_CHANGED` · `SDK_TOO_OLD` · `NO_MAP` · `STATUS` · `OTHER_PAGE` · `INTERVAL` · `NOT_BROKEN` · `ALREADY_TRIED` · `BLOCKED` · `MAP_CHANGED` · `SAME_PAGE` · `TOO_MANY_NODES` · `RESCANS_OFF` · `NO_CREDITS` · `SERVER` · `NOT_FOUND` · `NOT_SDK_MAP` · `FAILED` · `EXPIRED` |
| `RebuildUnit` | `result.units[key]` | `KEPT` · `REPAIRED` · `UNREPAIRED` |
| `LeftOutReason` | `result.left_out[key]` | `NOT_READ` · `KEYS_LOST` |
| `AutoReplace` | `auto_replace` | `NEVER` · `ALWAYS` · `SAME_KEYS` (`False` · `True` are taken too) |
| `MapRole` | `page.map_role` | `CURRENT` · `SPARE` |
| `RobotsState` | `fetch_plan(map).robots` | `ALLOWED` · `DISALLOWED` · `UNKNOWN` |
| `PagerKind` | `fetch_plan(map).pager` · `schema(map).units[].pager` · `page.lists[].pagination.kind` | `NUMBERED` · `NEXT` · `MORE` |
| `FetchMode` | `fetch_plan(map).mode` | `HTTP` · `BROWSER` · `UNKNOWN` |
| `UnitKind` | `schema(map).units[].kind` | `LIST` · `RECORD` |
| `LogLevel` | `Olssigo(log_level=...)` | `INFO` · `WARNING` · `ERROR` · `OFF` |
| `ReasonKind` | `page.reason_kinds` · `unit.reason_kinds` | every kind in the table above (`NO_LISTS` … `PAGE_SMALLER_THAN_RECORDS`) |
| `AdviceKind` | `page.advice[].kind` | `WAIT` · `SLOW_DOWN` · `RETRY_LATER` · `RENDER` · `SIGN_IN` · `CHANGE_NETWORK` · `CHALLENGE` · `CHECK_ADDRESS` · `REMOVE` · `RESCAN` · `STOP` · `SCAN` · `CHOOSE_MAP` · `UPGRADE` |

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
| `map_not_loaded` | the page was loaded but its map file could not be downloaded — `data.cause`: `download_failed` (call `maps()` again) |
| `map_too_new` | the page's map is a newer version than this SDK reads (`data.version` · `data.max`) — upgrade olssigo. Once per page in `maps().events`; a read uses a spare this SDK reads (`map_role: spare`), else is `no_map` |
| `map_refreshed` | `maps()` brought a new current map for the page (`data.previous_map_id` · `data.map_id`) |
| `cached_maps` | the server did not answer; the cache did |
| `throttled` | the server asked to wait (`data.retry_after` seconds); the maps already loaded were used |
| `rescan_submitted` · `rescan_resumed` · `rescan_ready` · `rescan_unchecked` · `rescan_left_out` · `map_replaced` · `rescan_rejected` · `rescan_skipped` · `rescan_failed` · `map_reverted` · `viewport_mismatch` | rebuilding (below) — `rescan_resumed`: an open rebuild was taken up (`data.ticket` · `data.status`); `rescan_left_out`: fixes the check did not use (`data.left_out`) |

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

What happened, whether credits were spent, and what to do next:

| `result.status` · `result.reason` | What happened | Credits | Next |
|---|---|---|---|
| `replaced` | the rebuilt map passed the check and is the page's map now | spent | read again |
| `ready` | it passed the check and was not adopted (`auto_replace=NEVER`) | spent | look at `result.units` and `result.key_changes`, then `olssigo.adopt(result)`. Left, the next `rebuild()` gives it again for three days, with no credits; then the page is rebuilt and charged again (below) |
| `rejected` · `check` | it does not read the screen you captured — a map built anew must read it `ok` with records; a rebuild that fixes some units must leave every `KEPT` unit as it read before | spent | rescan in the extension — the server will not rebuild this same screen for a while |
| `rejected` · `keys_changed` | it passed, but a list, record or field key of the previous map is gone (`auto_replace=SAME_KEYS` — new keys are fine) — the page keeps its map | spent | `result.key_changes` says which; rescan in the extension, or rebuild with another `auto_replace` |
| `rejected` · `candidate_changed` | the page's map was edited in the extension between the check and the adopt, and again after the second check | spent | rebuild again later |
| `rejected` · `sdk_too_old` | the rebuilt map is a newer version than this SDK reads — left on the server | spent | `pip install -U olssigo` |
| `failed` | the server could not rebuild it | the failure cost | rescan in the extension |
| `pending` | not done yet — what `rebuild()` gives at once with `wait=0`, the default | held, spent when it is done | nothing: the next `rebuild()` of the page takes it up, on any machine, for three days (`result.resumed`). Or keep `result.ticket` (JSON) and ask with `olssigo.rebuild_result(ticket, captured=…)` |
| `skipped` · `interval` | the page was rebuilt within `rebuild_every` — nothing captured, nothing sent | none | wait for `result.retry_at`, or `force=True` |
| `skipped` · `not_broken` | every unit reads the captured page — nothing to fix, even with `force=True` | none | to rebuild units that read, choose them: `rebuild(…, units=[…])` |
| `skipped` · `already_tried` | every unit that does not read was marked by a rebuild within `retry_unrepaired_every` (`unrepaired_at`) | none | wait for `result.retry_at`; or scroll to the part and `force=True`; or rescan in the extension |
| `skipped` · `blocked` | the captured page is a block screen (bot protection, sign-in, an access-limited page) — a map of it would map that screen | none | change how the browser fetches (`page.advice`) |
| `skipped` · `map_changed` | the page's map changed on the server since `maps()` — a unit turned off in the extension, or a rescan | none | call `maps()` again, then rebuild |
| `skipped` · `rescans_off` | **Allow the SDK to rebuild maps** is off | none | turn it on in the console's API key page |
| `skipped` · `no_credits` | not enough credits | none | when you have credits again |
| `skipped` · `same_page` | the server rebuilt this same screen lately and it was not adopted | none | rescan in the extension; another screen is taken |
| `skipped` · `status` · `other_page` | the captured page did not answer 200, or is not the map's page | none | check what the browser opened |
| `skipped` · `too_many_nodes` | the page has more nodes than the model takes (checked before sending when the limit is known, else as the server answers) | none | rescan in the extension |
| `skipped` · `no_map` | no loaded map for the page | none | load its group or page with `maps()`, or pass `map=` |
| `skipped` · `sdk_too_old` | the page's map is newer than this SDK reads, or the server takes this rebuild only from a newer SDK | none | `pip install -U olssigo` |
| `skipped` · `server` | the server did not answer | none | try again later |

A rebuild of the page that is under way, or finished a few minutes ago, is handed back instead of a new one
(`result.ticket["deduped"]`) — no second charge. `rebuild_result`, `adopt` and `revert` spend nothing.

A rebuild where the model found none of the units to fix is not `failed`: the map comes back with those units marked
(`ready` or `replaced`, every unit `KEPT` or `UNREPAIRED`), and it costs what a failed scan costs.

**A rebuild that leaves the map as it was.** When credits are spent and the page keeps its map, what happens next:

- `pending` — nothing to keep: the next `rebuild()` of the page takes it up, on any machine, for three days. A script
  that runs less often than that gives `wait`.
- `ready` not adopted, or `rejected` with `keys_changed` · `candidate_changed` · `sdk_too_old` — for three days the
  next `rebuild()` gives the same answer again, with no credits; after that the page is sent, and charged, again once
  `rebuild_every` has passed. Adopt what is `ready`. For `keys_changed`, have a person look and decide; until then
  give the page a long `rebuild_every` in its `PageOptions`.
- `rejected` with `check`, and `failed`, are closed: the next call goes on to `rebuild_every`, and the server does not
  rebuild that same screen again for a while (`same_page`).

`result.key_changes` says which list and field keys carry over; `result.map_id` is the rebuilt map.

- Rebuilding is off until you turn on **Allow the SDK to rebuild maps** on the console's API key page (each rebuild
  spends credits like a scan); while it is off a rebuild is `skipped` with `rescans_off`.
- Only the page's nodes (and its address, viewport, scroll) go to Olssigo — not its HTML. The rebuilt map is checked
  here, on the screen you captured (above, "What a rebuild changes"), then adopted or not by `auto_replace`
  (`AutoReplace`). `wait` is how long `rebuild` waits for the server (default 0: `pending`, taken up by the next
  `rebuild()`).
- The server joins the rebuilt map to the previous one the way the extension does on a rescan — where a list's key
  cannot carry over, `map_replaced` lists the key changes. The server keeps one rebuild per page at a time; how often
  a page is rebuilt is yours to set (`rebuild_every`, below).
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
- Pages that are gone, down, blocked or redirected are never rebuilt — those are not map problems. The SDK reads the
  captured page before sending: a block screen is `skipped` with `blocked`, a 404 · 5xx with `status`, another page
  with `other_page`.

### What a rebuild changes

A rebuild fixes only the units — lists and single records — that do not read the page you captured; the SDK reads it
with the current map first, and sends their keys (nothing of the page's text or data). The units that read stay exactly
as they were. A rebuild adds no unit and removes none: a new part of the page is scanned in the extension. The
exception: when no unit reads the page, the map is built anew, as a rescan would, and its units may differ from the
old ones.

| `result.units[key]` (`RebuildUnit`) | What happened | Next |
|---|---|---|
| `KEPT` | it read the page, and was left as it was | — |
| `REPAIRED` | it did not read the page; the rebuilt one does | read again |
| `UNREPAIRED` | it did not read the page, and the rebuild could not fix it — the map marks it (`unrepaired_at`) | below |

`result.units` is `None` for a map built anew. The check here is per unit: a `KEPT` unit must read the captured page
as it did before; a `REPAIRED` one must read it (`ok` or `degraded`, with records). A fix that does not pass is left
out — the candidate is asked for again without it, with no second run of the model — and the unit stays `UNREPAIRED`:

| `result.left_out[key]` (`LeftOutReason`) | Why the fix was not used |
|---|---|
| `NOT_READ` | the fixed unit still does not read the captured page |
| `KEYS_LOST` | it drops a field key of the previous map, and `auto_replace` is `SAME_KEYS` |

`result.left_out` is empty when every fix was used; the event `rescan_left_out` carries it too. A `KEPT` unit that
reads differently on the candidate fails the whole rebuild (`rejected`, `check`).

What `auto_replace` means for a rebuild that fixes some units:

| `auto_replace` | A rebuild that fixes some units | A map built anew |
|---|---|---|
| `NEVER` (default) | `ready`: look at `result.key_changes` and `result.units`, then `adopt()`. A mark is kept only on a map you adopt | `ready`, the same |
| `SAME_KEYS` | adopts, but uses no fix that drops a field key (`KEYS_LOST`): that unit stays `stale` and is marked | adopts when every list, record and field key of the previous map is still there — new keys are fine; else `rejected` (`keys_changed`) |
| `ALWAYS` | adopts every fix that reads the page | adopts |

To rebuild a marked unit with another `auto_replace`, pass `force=True`, or choose the unit with `units=`.

### What a mark says: `unrepaired_at`

`unrepaired_at` — on `page.units`, `olssigo.schema(m).units` and in the map's baseline — is when a rebuild last could
not fix the unit (a UTC `datetime`, or `None`). It says a rebuild tried and failed to fix it, not that the part is gone
from the page. Three common causes:

- the part was not on the page then — an event banner, "no posts today", a list that fills up later;
- it was not drawn on the screen captured — scroll to it, or wait for it, before `rebuild()`;
- its layout changed more than a rebuild can follow — rescan the page in the extension.

A mark changes no verdict: the unit still reads `stale`. A mark is a record of that rebuild, not the unit's state now:
when the part comes back and the unit reads again, the mark stays — the next rebuild of the page, or a rescan in the
extension, clears it. The state now is `unit.verdict`. While the mark is younger than `retry_unrepaired_every` (30 days by default; `Olssigo(…)` or
a page's `PageOptions(…)`; a `timedelta`, seconds, or `None` for only with `force=True`), a page whose only units
that do not read are marked is not sent (`already_tried`). A unit that newly stops reading is sent at once.

To judge a page by its other units while a marked part is missing, read every unit and judge by the ones with no
mark:

```python
page = olssigo.read(html, map=m)                  # marked units are read too: their rows come back with the part
steady = [u for u in page.units if u.unrepaired_at is None]
verdict = page.verdict_for(steady)                # no steady unit: `stale` — a page for a person to look at
```

Do not leave marked units out with `read(units=…)`: the mark stays after the part comes back, so their rows would
never come back. `units=` is for units you never use, such as a side list.

### Choosing what to rebuild: `units=`

`rebuild(tab, map=m, units=[…])` sends the units you choose as they are — even ones that read the page, or carry a
mark — and leaves the others as they are (`KEPT`). It takes what `read(units=…)` takes (`SchemaUnit`s, `UnitResult`s
or list keys; a single string is a `TypeError`, an empty list or a key the map does not read a `ValueError`). It is the
only way to rebuild a unit that reads the page: `force=True` passes `rebuild_every` and the marks, not `not_broken`.
Choosing every unit builds the map anew. `rebuild_every` still holds, a block screen is still not sent, and the check
and `auto_replace` are the same.

```python
from olssigo import Verdict

page = olssigo.read(tab.content(), map=m, rendered=True)
thin = [u for u in page.units                     # still read, but their titles are going empty
        if u.verdict == Verdict.DEGRADED
        and any(f["role"] == "title" and (f["fill_now"] or 0) < 0.5 for f in u.fields.values())]
if thin:
    result = olssigo.rebuild(tab, map=m, units=thin)
```

### Picking up an open rebuild

Before anything else — the interval, `units=` — `rebuild()` looks at `m.last_rebuild.id`: the page's last rebuild,
submitted from this or any machine. If it is still open (not adopted, declined, failed or expired), the call asks for
its state once instead of submitting again, spends nothing, and sets `result.resumed` (event `rescan_resumed`):

| The open rebuild | `rebuild()` gives |
|---|---|
| still running | `pending` again — a browser is not captured |
| done, for the map the page has | the rebuilt map, checked on the page as it is now (a browser is captured only then; a capture you passed is used) and adopted per `auto_replace` |
| done, but the captured page is a block screen, another status or another page | `skipped` (`blocked` · `status` · `other_page`), left open for the next call |
| failed | `failed`, once |
| expired (three days), declined, or made for a map the page no longer has | closed — the call goes on as usual |

Closed means adopted, failed, rejected by the check, reverted or expired; the SDK keeps that in the cache, so a closed
rebuild costs no request. `force=True` skips this and submits a new one. `rebuild_result(ticket, captured=…)` still
works for code that keeps tickets.

### How often: `rebuild_every`

A page is rebuilt at most once per `rebuild_every` — one day by default (`Olssigo(rebuild_every=…)`, or one page's
`PageOptions(rebuild_every=…)`; a `timedelta`, seconds, or `None` for no limit; `0` on a page lets it be rebuilt any
time). The check is made right after the map is found and an open rebuild is looked at (above), before anything is
captured: within the interval `rebuild()` returns `skipped` with `interval` and `result.retry_at` (a UTC `datetime`),
with no credits — and no request, unless the page had an open rebuild, whose state is asked for once. `force=True`
rebuilds anyway. `rebuild_result(ticket)` for a rebuild already sent is never held back.

It counts from `m.last_rebuild` (`None`, or `.at` — a UTC `datetime` — and `.id`, the rebuild): the last time the server **accepted** a rebuild of
the page, from any machine, whatever came of it — adopted, rejected or failed. When it changes and who sees it:

- A rebuild of yours is accepted (or one under way is handed back): written into the cache at once — this process,
  and every process sharing the cache folder, sees it before the next `rebuild()`.
- Another machine's rebuild: seen on your next `maps()` after the sync interval (a few minutes). Two machines that
  rebuild the same page inside those minutes both send — the server hands the second one the first one's rebuild while
  it is under way or for a few minutes after it finished, so it is charged once.
- A rebuild the server did not accept (`skipped`) changes nothing: the next try is not held back.

**Pages that repeat.** A page that shows a part only at times — an event banner, "no posts today", a list that fills
up in the morning — reads `stale` while the part is missing, and a rebuild then has nothing to find. That rebuild marks
the unit, and the page is not sent again for it for `retry_unrepaired_every` (30 days). Say a script runs every hour
over 1,000 maps and 50 of them are like that: each of the 50 is rebuilt once, then not again for 30 days — 50
rebuilds a month, where a loop with no interval and no marks would send up to 50 × 24 = 1,200 a day. With
`auto_replace=NEVER` the mark is kept only on a map you adopt.

Limits: a page keeps three extractions, so a site with more than three layouts pushes the oldest out. The memory of
which map fit last lives in your process only.

## Paging

The SDK never fetches the next page — your loop does. Pass the page's map (`map=`) and the page number (`page_no=`):
an address you page to may not find the map by itself (two boards on one path tell themselves apart by the query),
and from page 2 on the record counts are not compared with the scan.

When the map has a pager, follow `page.next_page`:

```python
line = olssigo.maps(group="grp_city")[0]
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

`olssigo.maps(group=…)` (or `page_ids=…`) loads and lists those pages with a map (`page_id` · `url` · `alias` ·
`page_key` · `map_id` · `group` · `options`). `olssigo.map(m)` gives a page's map file itself (the JSON the server keeps — to look
at its selectors, or to debug), `None` when there is no such map; `olssigo.spare_maps(m)` its spare maps, newest first.
Each is a copy. `fetch_plan` · `schema` · `map` · `spare_maps` send no request.

## Reading only some units

`read(html, map=m, units=…)` reads only the units given; the others are left out of everything the read gives. It is
for units of no use to you at all — a side list, a promo box. A part that comes and goes is read, not left out (above,
"What a mark says"). Choose
them before reading from `olssigo.schema(m)`, by a rule that holds for every map — not by keys written in your code.

| `SchemaUnit` | What it is | To choose by |
|---|---|---|
| `list_key` | the unit's key in this map | what you pass — take it from here, do not write it down |
| `kind` | `UnitKind.LIST` or `RECORD` (a single record) | lists only, or the single records only |
| `name` | the list's name (renamed in the extension, else its header) | a name your rule knows |
| `fields` | per field `key` · `type` · `role` · `fill_scan` · `hidden_scan` · `same_in_all` · `image_size` | a unit with a title (`role`), filled in most records (`fill_scan`) |
| `expected_records` · `expected_boxes` | records and boxes at the scan | units big enough to matter |
| `pager` · `has_headers` · `actions` | its pager, whether it has header places, its action keys | lists that page, or that carry headers |
| `place` | where it was at the scan (`width_share` · `in_first_screen` …; `None` in older maps) | the main column, not a side bar |
| `columns` | the keys of its rows, in order | your table's columns |
| `unrepaired_at` | when a rebuild last could not fix it (UTC `datetime`; `None` when none) — above, "What a mark says" | not for choosing: a marked unit's part may come back — judge with `page.verdict_for()` instead |

```python
from olssigo import UnitKind

def steady(unit):
    """Yours: a list with a title field and 10 records or more at the scan."""
    return (unit.kind == UnitKind.LIST and (unit.expected_records or 0) >= 10
            and any(f["role"] == "title" for f in unit.fields))

page = olssigo.read(html, map=m, units=[u for u in olssigo.schema(m).units if steady(u)])
```

- **What is left out.** The units not chosen are not read: not in the verdict, `reasons` · `reason_kinds`, the
  advice, `page.units`, `lists` · `single_records`, `signals`, `next_page` or the rows. A pager or headers of a list
  not chosen are not read either.
- **What they are still used for.** Whether the HTML came whole. When the units read find no record in plain HTML,
  the page would be `needs_browser`; then — and only then — the SDK looks whether another unit of the map has a
  record. If one does, the HTML came whole and the page is `stale`, as a read of every unit says. Nothing else of
  them is used.
- **A whole-page verdict** (`gone` · `unavailable` · `moved` · `blocked` for a 403 · 429 · 503) does not depend on
  the units chosen.
- **What `units` takes:** a list of `SchemaUnit`s, `UnitResult`s or list keys; a key given twice is read once. A
  single string (`units="job_7f3a.list_0"`) or a dict is a `TypeError`; an empty list is a `ValueError` — there is
  no read of nothing; to read every unit, leave `units` out.
- **A key the map does not read** is a `ValueError` that names it. A unit turned off in the extension is not in
  `schema(m).units` and cannot be chosen.
- **Keys written down break.** `PageOptions(page, units=[…])` keeps a choice for one page (a call's `units=` wins over
  it). A key belongs to one map: if it leaves the map — the unit is turned off in the extension, or a rescan or an
  adopted rebuild makes a map without it — every `read()` of that page raises `ValueError` until the `PageOptions` is
  changed. A rule over `schema(m)` chooses again from whatever the map has, so prefer it.
- **Spare maps.** When the current map is `stale` for the units chosen, a spare is tried only if it has every one of
  them, read with the same keys. A spare that lacks one is skipped — no other unit is read in its place. Which spare
  fitted last is remembered for each choice apart.
- **It changes nothing.** The map stays as it is and nothing is sent. Turning a unit off for good is done in the
  extension. `rebuild()` does not follow it: it sends the units that do not read the page, or those you pass to its own
  `units=`.
- **`page.read_units`** — and `read_units` in the JSON — lists the keys read (`null` when every unit was). A result
  kept and looked at later then says "not read", not "not there".

`page.verdict_for(units)` and `page.records(list_key=…)` narrow a read after it is done, by what this read found
(`records_now`, `fill_now`); `units=` chooses before reading, by what the scan found. They go together: choose with
`schema(m)`, read, then keep by this read's numbers.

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
