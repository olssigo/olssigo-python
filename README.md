# olssigo

Read a page with its map, inside the scraper you already have.

You make a map of a page with the Olssigo browser extension. The map is a hint for reading that page — where its
lists and fields are, and how the page looked when it was scanned. Your code fetches the page; the SDK reads it with
the map and tells you whether the map still fits.

> Alpha. The result format may change before 1.0.

```
pip install olssigo
```

Python 3.10+. One dependency: an HTML5 parser (selectolax).

## Before you start

1. Install the Olssigo browser extension and sign in ([getting started](https://olssigo.com/docs/getting-started.html)).
2. Open a page you want to read and scan it. Its map is saved to your account. Give the page a name (**Name this page**
   in the extension's dashboard), or put it in a group (in the extension, or on your account page, which also copies
   the group's ID) — your script can then name it.
3. Make an API key in the web console ([API key](https://olssigo.com/account/api-key.html)).

Without any map, `maps()` is empty and every read is `no_map`. Where to find the IDs, what uses credits and which
extension settings the SDK follows: [Use the SDK](https://olssigo.com/docs/sdk.html).

## Quick start

```python
import requests
from olssigo import Olssigo

olssigo = Olssigo(api_key="olg_...")

for m in olssigo.maps():                         # your pages, with their maps
    html = requests.get(m.url, timeout=30).text  # your code fetches
    page = olssigo.read(html, m.url, map=m)      # the SDK reads
    if page.ok:
        save(page.records())
    else:
        print(m.alias or m.page_id, page.verdict, page.reasons)
```

- `maps()` downloads your page list and maps and keeps them in `~/.olssigo`. It asks the server again only every few
  minutes (the server says how long), and then only for what changed.
- `read()` never calls the server and never fetches the page. It reads with what `maps()` loaded.
- A broken page is not an exception. It is `page.verdict`.

## The words

| | |
|---|---|
| map | the hint for reading one page — where its lists and fields are, the counts and shapes seen at the scan, how the page was fetched. Nothing read from the page is in it |
| page | one address you scanned: its Page ID (`pg_…`), its name (the SDK calls it its alias), the group it is in. `maps()` gives one line per page (`m`) |
| current map · spare maps | each scan is an extraction. The newest is the page's map; the earlier ones are kept as spares, tried when a site switches between layouts |
| unit · `list_key` | what a map reads: a list of rows, or a single record. Every row says which with `list_key`; `page.units` gives what a read found of each |
| box | a list can appear several times on a page (one per section, say). `_list` numbers the box, `_list_title` is its header |
| verdict | whether the map still fits this HTML — `page.verdict` |

## Reading

```python
page = olssigo.read(html, url, map=m,
                    status=response.status_code,        # optional: what your fetch knows
                    headers=dict(response.headers),
                    final_url=response.url,
                    rendered=False)                      # True if the HTML came from a browser
```

Pass `rendered=True` when a browser fetched the HTML: the page is then measured against the map's rendered page, so a
block screen that replaced a page drawn by scripts is `blocked` too (with `False` it is measured against the raw HTML).

Say which map in one of two ways:

- `map=` — a line of `maps()`, a Page ID (`pg_…`), a page alias or a map file (`dict`). The usual way: the address may
  then be left out (`olssigo.read(html, map=m)` reads at the page's address).
- the address alone (`url=`) — for a script with its own address list. The map is found by the address; if several
  fit that path, none is chosen: the verdict is `no_map` and `page.candidates` lists them.

A name on two pages raises `ValueError` — give each page its own name, or use its Page ID.

| `page.` | |
|---|---|
| `verdict` | `ok` · `degraded` · `stale` · `blocked` · `gone` · `unavailable` · `moved` · `needs_browser` · `no_map` |
| `ok` | `True` for `ok` and `degraded`: the data can be used |
| `records()` | the rows, flat. Only units that read correctly; `records(all_units=True)` for all, `records(list_key=…)` for one list |
| `next_page` | the next page's address, when the map has a pager. Read it with the same map: `olssigo.read(html, page.next_page, map=m, page_no=2)` ([Paging](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#paging)) |
| `signals` | per unit: the scan's numbers next to this read's (row counts, how full each field is) |
| `units` · `verdict_for()` | the same per unit in one place, and the verdict over the units you keep (below, "Keeping what you need") |
| `reasons` | why, in words. For people; compare `verdict` and `signals` in code |
| `events` | what happened during this read (below) |
| `advice` | what to try next, cheapest first, with the evidence — empty when the data can be used (below, "What to try") |
| `retry_after` | seconds to wait, when the site said so: a 429, a 503 with `Retry-After`, or `unavailable` |
| `page_id` · `map_id` · `to_dict()` | |

A row of `records()`:

```json
{"list_key": "job_7f3a.list_0", "_list": 1, "_list_title": "Notice", "_list_href": null, "_list_name": "Notice",
 "title": "Opening hours change", "date": "2026.11.01", "link": "https://example.com/notice/101"}
```

`list_key` says which list; the columns starting with `_list` say which box and its header; the rest are the map's
fields, under the names the map gives them (rename them in the extension). `olssigo.schema(m)` lists a page's columns
before you read (below, "Before you fetch").

Rows carry no identity. Choose your own key: a link column if it is a real address, otherwise columns that do not
change (number, title, date).

Errors are few. `maps()` raises `olssigo.errors.KeyRejected` for a wrong or rotated key,
`olssigo.errors.ServerUnavailable` when the server does not answer and nothing is cached (with a cache it gives that,
and a `cached_maps` event), and `olssigo.errors.ServerMismatch` when the server does not take the SDK's requests (one
older than this SDK). `read()` raises only for wrong arguments, and for the verdicts you list in `raise_on`. Every
error is an `olssigo.errors.OlssigoError`.

`page.advice` gives the same in code, cheapest first, with the evidence.

| Verdict | Meaning | What to do |
|---|---|---|
| `ok` · `degraded` | the map fits (`degraded`: some fields empty or the count changed a lot) | use the data |
| `stale` | the map no longer fits. An empty list is also `stale`: check `signals[key]["records"]["now"]` | rescan in the extension, or `rebuild()` |
| `needs_browser` | the plain HTML has no records | fetch with a browser, `rendered=True` |
| `blocked` | 403 · 429 · 503, a challenge page, or a page much smaller than the map's (a block, check or sign-in screen) | change how you fetch, see `retry_after` |
| `gone` · `unavailable` | 404 · 410 / 500 · 502 · 504 | remove the page / try later |
| `moved` | redirected away from the map's page | check the address or sign-in |
| `no_map` | no map covers this address, several do, or its group was not loaded (event `map_not_loaded`) | scan it, pass `map=`, or `maps(group=…)` |

Compare with the constants (`Verdict.STALE`), not text. Each constant is also its text, so stored values compare
equally.

## What to try

The verdict says what happened; `page.advice` says what to try next — a list of `Advice`, cheapest first. Each has a
`kind` (`AdviceKind`), `why` (the evidence it rests on — advice is a guess, so read it), `data` (the values to try
it with; `None` when unknown) and `text` (one sentence for people). It is empty when the data can be used. The SDK
tries none of it: your code fetches.

```python
from olssigo import AdviceKind

for a in page.advice:
    if a.kind == AdviceKind.RENDER:        # your browser at a.data["viewport"], waiting for a.data["wait_for"]
        html = browser_fetch(url, a.data)
        page = olssigo.read(html, url, rendered=True)
    elif a.kind == AdviceKind.WAIT:        # a.data["retry_after"] seconds
        schedule_later(url, a.data["retry_after"])
    elif a.kind == AdviceKind.CHALLENGE:   # a person should look
        alert(url, a.text, a.why)
    break                                  # the first is the cheapest
```

| `AdviceKind` | When |
|---|---|
| `WAIT` | the site asked to wait (429, or 503 with `Retry-After`) — `data.retry_after` |
| `SLOW_DOWN` | after a wait or a block — leave at least the map's delay between requests (`data.delay`) |
| `RETRY_LATER` | `unavailable` — `data.retry_after` |
| `RENDER` | `needs_browser`, or a block read from plain HTML — `data.viewport` · `locale` · `wait_for` |
| `SIGN_IN` | the page needs sign-in now |
| `CHANGE_NETWORK` | a block with no sign of a human check — `data.proxy` (the one set for the page, if any) |
| `CHALLENGE` | the page looks like a human check, or bot protection is new — `data.vendors` |
| `CHECK_ADDRESS` | `moved` — `data.final_url` |
| `REMOVE` | `gone` |
| `RESCAN` | `stale` — rescan in the extension, or `rebuild()` |
| `STOP` | robots.txt now disallows the page |
| `SCAN` · `CHOOSE_MAP` · `LOAD_GROUP` · `UPGRADE` | `no_map` — no map (`SCAN`), several (`CHOOSE_MAP`, `data.candidates`), its group not loaded (`LOAD_GROUP`, `data.group_id`), or the map is newer than this SDK reads (`UPGRADE`) |

The full table, with the evidence each row looks at, is in the
[guide](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#what-to-try).

## Keeping what you need, across many pages

The SDK reads what is on in each map; turning a list or a single record on or off is done in the extension. When the
same rule should hold for many pages, choose in your code from the facts the map and the read give — no list keys.

`page.units` holds one entry per unit read: `kind`, `verdict`, `records_now` · `records_scan`, `boxes`, and per
field its `role` (`title` · `value` · `body`) with `fill_now` · `fill_scan` and the other signals. `unit.rows()` gives
its rows. `page.verdict_for(kept)` judges the page by the kept units alone, so a side list you drop may break without
making the page `stale`; a verdict about the whole page (`blocked` on every unit, `gone`, `unavailable`, `moved`,
`needs_browser`, `no_map`) stays, and keeping nothing is `stale`.

```python
from olssigo import UnitKind, Verdict

def wanted(unit):
    """A list with a title field, at least 5 rows this time, titles in 80% of them and, where the map knows, half the
    page's width or more at the scan — your numbers."""
    titles = [k for k, f in unit.fields.items() if f["role"] == "title"]
    wide = unit.place.width_share if unit.place else None
    return (unit.kind == UnitKind.LIST and titles and (unit.records_now or 0) >= 5
            and all((unit.fields[k]["fill_now"] or 0) >= 0.8 for k in titles)
            and (wide is None or wide >= 0.5))

rescan = []
for m in olssigo.maps():
    page = olssigo.read(requests.get(m.url, timeout=30).text, m.url, map=m)
    kept = [unit for unit in page.units if wanted(unit)]
    verdict = page.verdict_for(kept)
    if verdict in (Verdict.OK, Verdict.DEGRADED):
        for unit in kept:
            save(unit.rows())
    elif verdict == Verdict.STALE:
        rescan.append(m)          # rescan in the extension, or rebuild() (below)
```

The numbers are examples — set your own. `olssigo.schema(m)` carries the same facts from the scan before you fetch —
per field `role`, `fill_scan`, `hidden_scan`, `same_in_all` (one value in every record), `image_size` (`icon` ·
`avatar` · `larger`), per unit `expected_records`, `has_headers` and `actions` — to make your tables first:

```python
for m in olssigo.maps():
    for unit in olssigo.schema(m).units:
        if unit.kind == UnitKind.LIST and (unit.expected_records or 0) >= 5 \
                and any(f["role"] == "title" for f in unit.fields):
            keep([f["key"] for f in unit.fields if f["same_in_all"] is not True])     # your table's columns
```

`unit.place` (and `schema(m)`'s, the same) says where the unit was when the page was scanned, in that window: a
rectangle around its records in document pixels (`x` · `y` · `width` · `height`), the document's and the window's
size then, and shares worked out from them (`width_share`, `area_share`, `left_share`, `top_share`,
`in_first_screen`). It is a snapshot from the map maker's browser, not where the unit is now — a responsive page lays
out differently in another window, so look at `window_width` with it. Maps made before it existed give `None`; a new
scan adds it.

`page.units` is a view of `lists`, `single_records` and `signals`; it is not in `page.to_dict()`.
[`examples/keep_by_condition.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/keep_by_condition.py) runs both.

## When a map breaks

`read()` first tries the page's other extractions (spare maps, for sites that switch layouts). If none fits, the page
is `stale`. A map you rescan in the extension comes in with the next `maps()` (event `map_refreshed`).

To rebuild the map from your own browser:

```python
from olssigo import RebuildStatus

result = olssigo.rebuild(tab, map=m)   # a Playwright sync page or a Selenium driver on the page
if result.status == RebuildStatus.READY:
    olssigo.adopt(result)              # checked on your screen; make it the page's map
elif result.status == RebuildStatus.PENDING:
    keep(result.ticket)                # ask later: olssigo.rebuild_result(ticket, captured=tab.content())
```

- Rebuilding costs credits like a scan. Turn it on in the console: **Allow the SDK to rebuild maps**.
- Only the page's nodes go to Olssigo, never its HTML.
- `auto_replace` decides whether a checked map is adopted by itself: `NEVER` (default), `ALWAYS`, or `SAME_KEYS` (only
  if every list and field key stays).
- `rebuild()` is never called by the SDK. You call it when you want it.

`rebuild()` runs the capture script itself on a Playwright sync page or a Selenium driver (and drivers shaped like
one). With any other browser — async Playwright, Puppeteer, a remote browser — run `capture_script(m)` there, with the
window at `fetch_plan(m).viewport`, and pass what it returns:

```python
async def rebuild_from(tab, m):                                         # async Playwright here; any browser works
    captured = await tab.evaluate(olssigo.capture_script(m))            # no request
    return await asyncio.to_thread(olssigo.rebuild, captured, map=m)    # rebuild sends requests: off the loop
```

Without a browser (requests, Scrapy), rescan the page in the extension instead.

## Settings

```python
from olssigo import AutoReplace, LogLevel, Olssigo, PageOptions

olssigo = Olssigo(
    api_key="olg_...",
    log_level=LogLevel.WARNING,
    auto_replace=AutoReplace.SAME_KEYS,
    pages=[
        PageOptions("Notices", spares=False, pagination=False, extra={"max_pages": 3}),   # by alias or Page ID
        PageOptions("pg_3f6c…", url="https://example.com/list?key=…"),  # fetch from this address
    ],
)
pages = olssigo.maps(group="grp_city")   # only this group (and its subgroups)
```

| Argument | Default | |
|---|---|---|
| `api_key` | required | from the console. The SDK reads no environment variables |
| `cache` | `~/.olssigo` | another folder, or `MemoryCache()` for nothing on disk |
| `log_level` | `WARNING` | `INFO` · `WARNING` · `ERROR` · `OFF` |
| `raise_on` | none | verdicts to raise as exceptions, e.g. `(Verdict.STALE,)` |
| `spares` | on | try the page's spare maps when the current one does not fit |
| `pagination` · `list_headers` | on | read the map's pager · give the list headers — off for one that is wrong ([Paging](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#paging)) |
| `auto_replace` | `NEVER` | see above |
| `wait` | `0` | seconds `rebuild()` waits for the server; `0` returns `pending` |
| `base_url` · `transport` · `timeout` · `thresholds` | | another server, your HTTP client, the verdict's thresholds (`Thresholds(...)`) |

`PageOptions` sets the same defaults for one page, plus `url` (where to fetch it) and `extra` (your own values, returned
as `m.options.extra`). A call's argument wins over `PageOptions`, which wins over `Olssigo(...)`.

## Events and logs

What happened during a call is in its result: `page.events`, `result.events` (rebuild), `maps().events`. Each event has
`kind` (`EventKind`), `page_id`, `alias`, `map_id`, `reasons` and `data`.

```python
from olssigo import EventKind

for e in page.events:
    if e.kind == EventKind.SPARE_USED:
        print(e.alias, "read with a spare map")
```

Every event is also a line on the `olssigo` logger at its level. To send alerts, attach a logging handler:

```python
import logging
logging.getLogger("olssigo").addHandler(MySlackHandler(level=logging.WARNING))
```

## Before you fetch

The map carries fetch hints from its scan. `olssigo.fetch_plan(m)` turns them into a plan: `mode` (`FetchMode.HTTP`,
`BROWSER` or `UNKNOWN`), what to wait for, the viewport and language, the delay between requests, robots.txt and the
pager's page addresses (`pages()`). They were measured once in the map maker's browser, so your address may still
be blocked. `olssigo.schema(m)` says what reading gives — e.g. to make your tables before the first run.

```python
from olssigo import FetchMode

plan = olssigo.fetch_plan(m)                     # no request
if plan.mode == FetchMode.BROWSER:
    ...                                          # your browser: plan.viewport, plan.locale, plan.wait_for
if plan.grew_on_scroll:                          # lists that grew when the scan scrolled to the bottom
    ...                                          # their first batch may be all the HTML holds — scroll in your browser
for unit in olssigo.schema(m).units:             # no request
    print(unit.list_key, unit.columns)           # the keys of a row of page.records()
```

[`examples/fetch_plan.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/fetch_plan.py) fetches each page as its plan says, with each site's delay.

## Concurrency

`read()` asks the server nothing and waits on nothing, so call it as it is from threads, asyncio or other processes —
fetch your pages at once, in any order. Only `maps()` and the rebuild calls send requests. One `Olssigo` may be shared
by threads, and passed to another process with what it loaded (and its API key — do not pickle it to a file).

```python
import asyncio

async def run(group):
    lines = await asyncio.to_thread(olssigo.maps, group=group)        # requests to Olssigo: off the event loop
    gate = asyncio.Semaphore(10)                                      # pages fetched at the same time

    async def one(m):
        async with gate:
            response = await asyncio.to_thread(requests.get, m.url, timeout=30)   # or your async HTTP client
        return olssigo.read(response.content, map=m)                  # no request: fine on the loop
    return await asyncio.gather(*(one(m) for m in lines))

results = asyncio.run(run("grp_city"))
```

[`examples/with_asyncio.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_asyncio.py) does the same with httpx, each site's delay included.

In a process pool, give each worker the `Olssigo` once (`ProcessPoolExecutor(initializer=…, initargs=(olssigo,))`):
`pool.map(olssigo.read, …)` pickles it, with everything it loaded, for every page.
[`examples/with_processes.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_processes.py) reads fetched pages that way.

## Requests to the server

| | Requests |
|---|---|
| `Olssigo(...)` | none |
| first `maps()` | the page list (one request per 300 pages), then the map files, 100 a request |
| later `maps()` | none within the interval the server sets; after it, one list request and only the new map files |
| `maps(group=…)` | the same list; map files of that group only |
| `read()` · `fetch_plan()` · `schema()` · `map()` · `spare_maps()` · `options()` · `capture_script()` | none |
| `rebuild()` · `rebuild_result()` · `adopt()` · `revert()` | their own |

What you read never goes to the server.

## What it does not do

- Fetch pages, click, scroll or wait. Fetching is yours.
- Get past bot protection.
- Follow its own advice: `page.advice` says what to try; your code tries it. It never suggests a way past a block.
- Store your data, schedule runs, or send alerts.

## Examples

| | |
|---|---|
| [`with_requests.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_requests.py) | your own address list, fetched with requests; the map found by the address |
| [`with_maps.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_maps.py) | the addresses are your maps in a group; per-page settings, your row keys, a rebuild when stale |
| [`with_asyncio.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_asyncio.py) | many pages at once with httpx and asyncio |
| [`with_processes.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_processes.py) | reading fetched pages in a process pool, the `Olssigo` given to each worker once |
| [`with_scrapy.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_scrapy.py) | a Scrapy spider: start requests from your maps, next pages with the same map |
| [`with_playwright.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_playwright.py) | a browser, opened as each map says, rebuilding a map that no longer fits |
| [`fetch_plan.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/fetch_plan.py) | plain HTTP or a browser per page, with each site's delay |
| [`keep_by_condition.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/keep_by_condition.py) | one condition for every page (a title, enough rows), the verdict over what is kept, the tables from the schema |
| [`events.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/events.py) | events to people (a logging handler) and to your code (`page.events`) |

## More

Every argument, result field and event, how a map is found and rebuilt, the cache folder, and what the verdict does not
notice: [the guide](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md).

## Support

This repository is a release mirror of the Olssigo SDK. Issues and pull requests are not accepted here. For
questions, bug reports and requests, use [olssigo.com/support](https://olssigo.com/support.html). To report a security
problem, see [SECURITY.md](https://github.com/olssigo/olssigo-python/blob/main/SECURITY.md).

## License

Apache License 2.0. See [LICENSE](https://github.com/olssigo/olssigo-python/blob/main/LICENSE) and [NOTICE](https://github.com/olssigo/olssigo-python/blob/main/NOTICE). Using the Olssigo service (API keys, maps) is
governed by the [Olssigo Terms of Service](https://olssigo.com/terms.html).
