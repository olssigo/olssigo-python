# Loading pages

How your code gets its pages and their maps: groups and Page IDs, what is asked of the server and when, the cache, threads
and processes.

[README](../README.md) · [all pages](README.md)

```python
from olssigo import Olssigo, Rules

olssigo = Olssigo(api_key="olg_...")                                      # asks nothing yet
pages = olssigo.group("grp_...", rules=Rules(core=("title", "date")))     # a group, its subgroups, and their maps

for page in pages:
    print(page.id, page.name, page.url, page.map_id)
pages.refresh()                                                           # what changed in the extension
```

## Groups and pages

`olssigo.group(id, rules=…)` and `olssigo.pages(page_ids, rules=…)` load only what you name — there is no "load
everything":

- `group(…)` — a group ID from the console, or `"default"` (where a page is until you move it). The group comes with
  its subgroups. A group name works too when one group alone has it (case aside); a name more than one group has is a
  `ValueError` that names their IDs. Names repeat and change, IDs do not — a script that keeps running is better off
  with the ID (the extension's group menu · **Copy group ID**, or the account page).
- `pages([…])` — a list of Page IDs (`pg_…`). For picking a few pages; for many, put them in a group. A long list goes
  in requests of 100, each counted by the server's limit. A Page ID with no page gives no line.

An empty list, something that is not a Page ID (a page name, say) or a group that does not exist is a `ValueError`
before anything is sent. With many maps, split them into groups and load the groups you use: the default group is read
by going through your whole account, so its first load takes long when you have many maps.

Both give a `PageSet`: iterate it for its `Page`s (newest extraction first), `len()` it, index it; to look pages up by ID,
make your own `{page.id: page}`. `pages.rules` is the rules every page is read by; `pages.events` what loading did
(`cached_maps` · `map_not_loaded` · `throttled` · `map_refreshed` · `page_removed` · `map_too_new`), what a `missing()`
learned included. For other rules, load again with them — a process may load as many sets as it likes, and they share the
cache.

`pages.refresh()` is how what changed in the extension reaches your script — once the interval has passed, with one
request for everything loaded in the process; `pages.events` then says what this refresh did:

| In the extension | Seen by the next load or `refresh()` |
|---|---|
| a new page scanned into a loaded group | its page and map files come in |
| a page scanned again, or its map edited | the new map is the page's current one (event `map_refreshed`) |
| a page or its maps deleted | the page goes (event `page_removed`, `data.reason` `deleted`) |
| a page moved into a loaded group, or out of it | it comes in, or goes (event `page_removed`, `left_group`) |
| a subgroup moved into or out of a loaded group | that group is loaded again |
| a loaded group deleted | it is dropped; loading it again is a `ValueError` |

`pages.find(url)` gives the pages of the set that an address is: of the pages on the address's path, those whose saved
address fits it with the most query pairs (every page on the path when none fits), newest extraction first. None, one
or several — when two maps share a path (two boards told apart by the query), which one to read is your call; the SDK
never picks.

`Page.from_map(map, rules=…, url=…)` is a page read from a map file you keep — the JSON — with no server: no spares,
no rebuild (`rebuild_skip.reason` is `offline`). A map newer than this SDK reads raises `UnknownMapVersion`.

## A page

| `page.` | |
|---|---|
| `id` · `name` · `url` | the Page ID (`pg_…`) · the name you gave it in the extension (None without one) · its saved address |
| `page_key` · `map_id` · `group` | the page's key (made when it was scanned) · its current map · the group it is in |
| `last_rebuild` | `LastRebuild(at, id)` — when the server last accepted a rebuild of it, from any machine; None when never |
| `rules` | the `Rules` it is read by |
| `hints` | `FetchHints` — how it was fetched at the scan ([fetching](fetching.md#pagehints)) |
| `scan` | `ScanFacts` — its lists, single records and fields as the scan saw them, on or off as your rules turn them ([rules](rules.md#what-a-map-has-pagescan)) |
| `map` | a copy of its map file — to look at its selectors, or to debug |
| `read(…)` | → `Reading` ([reading](reading.md)) |
| `capture_script()` · `revert()` | for rebuilding ([when a map breaks](rebuilding.md)) |
| `to_dict()` | `id` · `name` · `url` · `page_key` · `map_id` · `group` · `last_rebuild` |

## Requests to Olssigo

Making an `Olssigo` asks the server nothing. The first load of a group brings its page list, then the map files that are not
cached yet: each page's current map **and its spare maps**, so a read can try the spares with no request.

| Call | Requests |
|---|---|
| `Olssigo(...)` | none |
| `group("grp_...")`, the first time | that group's list (900 pages: three requests), then its files (900 pages with two extractions each: 18 requests) |
| `pages([…])`, the first time | one request per 100 Page IDs, then their files |
| a load again, or `refresh()` | within the interval: none, or only missing files. After it: one request — what changed in everything loaded — and the new files |
| `page.read()` · `hints` · `scan` · `map` · `capture_script()` · `pages.find()` | none |
| `pages.missing([…])` | none when every address has a page. Else one for what was sent to the group within a day, one for what changed in everything loaded, and the new files — even within the interval |
| `pages.capture_script()` | none |
| `pages.build()` | the submit — again about every 30 seconds while your line is full |
| `pages.build_status([…])` | one. The first `refresh()` after it told of a map the set does not have asks at once |
| `check_robots(url)` | none to Olssigo — one to the site's `robots.txt`, once a day for each site |
| `reading.rebuild()` · `result.adopt()` · `page.revert()` | their own. After an adopt or a revert the next read uses the new map without loading again |

The interval is the server's, a few minutes. It is kept in the cache folder, so every process sharing the folder waits the
same, and a new process within it asks nothing.

**When the server does not answer.** A request that only reads is tried again, with growing waits; a build, a rebuild, an
adopt or a revert is sent once. With no answer at all, the cached list is used, with a `cached_maps` event; with nothing
cached, `ServerUnavailable`. A map file that could not be downloaded makes its page `no_map`, with a `map_not_loaded` event,
until the next load asks for it again.

**When the server asks to wait (429).** With maps already loaded, they are used, with a `throttled` event
(`data.retry_after`). On the first run, or in the middle of a large list, the SDK waits as the server says (longer than
`settings.RETRY_AFTER_MAX_SECONDS`: `ServerUnavailable`; the next load goes on from where it stopped).

**A map newer than this SDK reads** comes into the cache but is not read: one `map_too_new` event per page. A read of that
page uses a spare this SDK reads, else it is `no_map` — never an exception — and a rebuild of it is `skipped`
(`sdk_too_old`). `pip install -U olssigo` reads it.

## The cache

Maps are kept in `~/.olssigo`, which only you can read (a map file holds the page's saved address). A map file never changes
once written, so it is downloaded once; one that no page points at any more is deleted after a day. Several processes may
share the folder, each loading its own pages. A folder that cannot be written is replaced by memory for the run, with a
warning line.

`Olssigo(cache=…)` takes another folder, `MemoryCache()` for nothing on disk, or your own store with `get` · `put` ·
`delete`. What you read never goes to the server.

## Many pages at once: threads and processes

`page.read()` asks the server nothing and waits on nothing: call it from threads, asyncio or other processes. Only
loading, `missing()`, `build()`, `build_status()` and the rebuild calls send requests. An `Olssigo`, a `PageSet` and a
`Page` may be shared by threads and passed to another process with what they loaded (and the API key — do not pickle
them to a file).

```python
import asyncio

async def run(group):
    pages = await asyncio.to_thread(olssigo.group, group)           # requests to Olssigo: off the event loop
    gate = asyncio.Semaphore(10)                                    # pages fetched at the same time

    async def one(page):
        async with gate:
            response = await asyncio.to_thread(requests.get, page.url, timeout=30)   # or your async client
        return page.read(response)                                  # no request: fine on the loop
    return await asyncio.gather(*(one(page) for page in pages))

readings = asyncio.run(run("grp_..."))
```

In a process pool, give each worker its pages once (`ProcessPoolExecutor(initializer=…, initargs=(pages,))`), send
the fetched HTML with `status` and `headers`, and send the `Reading` back — it pickles too.

## Everything `Olssigo` takes

| Argument | Default | |
|---|---|---|
| `api_key` | required | from the console's API key page. The SDK reads no environment variables |
| `cache` | `~/.olssigo` | another folder, `MemoryCache()` for nothing on disk, or your own store with `get` · `put` · `delete` |
| `base_url` | Olssigo's | another server. Use `https://` — a plain `http://` one beyond this machine logs a warning |
| `transport` | the standard library | your HTTP client: `transport(method, url, headers, body, timeout) -> (status, headers, body)` |
| `timeout` | — | seconds per request |
