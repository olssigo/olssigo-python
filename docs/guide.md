# Olssigo SDK — guide

Everything the [README](../README.md) leaves out: every argument, result field, problem, reason and event, how a map
is found and rebuilt, paging, and the cache folder.

## Four parts

```
Olssigo(api_key, …)                      the connection: the key, the cache
  .group(id, rules=Rules(…)) → PageSet   the pages of a group, read by your rules     (.pages([page ids]) the same)
      for page in pages: Page            one page: url · hints · scan — before you fetch
          page.read(…) → Reading         the verdict, the rows, the problems, what to try next
              reading.rebuild(…) → RebuildResult    only when your rules turn rebuilding on
      pages.missing(…) · pages.build(…) · pages.build_status(…) → BuildResult     first maps from code
```

Your script fetches, stores and schedules; the SDK never fetches your pages and never runs a loop. Each part asks the server
only for its own job: loading asks for the page list and the map files; reading asks nothing; a rebuild or a first map
asks for itself.

## The connection: `Olssigo`

| Argument | Default | |
|---|---|---|
| `api_key` | required | from the console's API key page. The SDK reads no environment variables |
| `cache` | `~/.olssigo` | another folder, `MemoryCache()` for nothing on disk, or your own store with `get` · `put` · `delete` |
| `base_url` | Olssigo's | another server. Use `https://` — a plain `http://` one beyond this machine logs a warning |
| `transport` | the standard library | your HTTP client: `transport(method, url, headers, body, timeout) -> (status, headers, body)` |
| `timeout` | — | seconds per request |

An argument 0.4 took (`auto_replace=`, `rebuild_every=`, `pages=` …) raises a `TypeError` that names where it went, and
a method 0.4 had (`maps()`, `read()`, `rebuild()` …) an `AttributeError` that does.

One `Olssigo` is safe to share between threads. An `Olssigo`, a `PageSet` and a `Page` can be pickled: another process
gets the settings, the cache and the pages loaded (a `transport` or `cache` of yours must be picklable too —
otherwise a `TypeError` names it). Everything is synchronous; in an async app run loading and the rebuild calls with
`asyncio.to_thread`.

## Loading pages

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

Both give a `PageSet`: iterate it for its `Page`s (newest extraction first), `len()` it, index it. `pages.rules` is
the rules every page is read by; `pages.events` what loading did (`cached_maps` · `map_not_loaded` · `throttled` ·
`map_refreshed` · `page_removed` · `map_too_new`), what a `missing()` learned included. For other rules, load again with them — a process may load as many sets as it likes,
and they share the cache.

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

## Requests to the server and the cache

Making an `Olssigo` asks the server nothing and writes nothing; the first load writes the cache. A target's list —
each line says its group, with the whole group tree — comes 300 pages an answer, without map files; what changed
afterwards comes with a cursor, for every target loaded. Then the map files of the target's pages that are not cached
yet come 100 a request: each page's current map **and its spare maps**, so a read can try the spares with no request.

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

The interval is the server's (`sync_after_seconds` in its answer; `settings.SYNC_INTERVAL_SECONDS` when it says
nothing). It is kept in the cache folder, so every process sharing the folder waits the same, and a new process within
it asks nothing.

A request with no answer or a 5xx is tried again (`SERVER_RETRIES`, waiting `SERVER_RETRY_SECONDS`, doubled each time,
spread at random) when it only reads — the map download too; a build, a rebuild, an adopt or a revert is sent once. A map file
still not downloaded in the end makes its page `no_map` with `map_not_loaded` (`data.cause: "download_failed"`) until
the next load, which asks for the missing files again even within the interval. A 429 when a load starts, with maps
already loaded, is not waited for: the loaded maps are used, with a `throttled` event (`data.retry_after`). A 429 in the
middle of a large list, or on the first run, is waited out as the server says (longer than
`RETRY_AFTER_MAX_SECONDS`: `ServerUnavailable`; the list goes on from where it stopped next time). With no answer at
all and a list in the cache, the cached list is used, with a `cached_maps` event; with nothing cached,
`ServerUnavailable`.

Every request says the newest map file version this SDK reads (`settings.MAP_VERSION_MAX`). A map newer than that
still comes into the cache, but the SDK does not read it: one `map_too_new` event per page, a read of that page uses a
spare this SDK reads, else it is `no_map` — never an exception — and a rebuild of it is `skipped` (`sdk_too_old`).
`pip install -U olssigo` reads it.

Maps are kept in `~/.olssigo` (`settings.CACHE_DIR`), which only you can read (folders 0700, files 0600 — a map file
holds the page's saved address). A map file never changes once written, so it is downloaded once; the page list keeps
a cursor. A map file no page points at any more is deleted once it is older than `CACHE_KEEP_SECONDS` (a day — another
process may have just written it); a cache of your own is cleaned the same way through its `delete`. Several processes
may share the folder, each loading its own targets: every write goes to a temporary file and is renamed into place, and
a process that finds another's write since it read the folder keeps both sets of targets. A folder that cannot be
written is replaced by memory for the run, with one warning line. What you read never goes to the server.

## A page

| `page.` | |
|---|---|
| `id` · `name` · `url` | the Page ID (`pg_…`) · the name you gave it in the extension (None without one) · its saved address |
| `page_key` · `map_id` · `group` | the page's key (made when it was scanned) · its current map · the group it is in |
| `last_rebuild` | `LastRebuild(at, id)` — when the server last accepted a rebuild of it, from any machine; None when never |
| `rules` | the `Rules` it is read by |
| `hints` | `FetchHints` — how it was fetched at the scan (below) |
| `scan` | `ScanFacts` — its units and fields as the scan saw them, on or off as your rules turn them (below) |
| `map` | a copy of its map file — to look at its selectors, or to debug |
| `read(…)` | → `Reading` (below) |
| `capture_script()` · `revert()` | for rebuilding (below) |
| `to_dict()` | `id` · `name` · `url` · `page_key` · `map_id` · `group` · `last_rebuild` |

### `page.hints`

The map remembers how its page was fetched when it was scanned. It was measured once, in the map maker's browser: from
your address or region it may differ (a plain request that worked then may be blocked now). The SDK never fetches
your pages with it — your code picks.

| `FetchHints.` | |
|---|---|
| `browser` | `True` when a list or a field was not in the plain HTML (or that is unknown and the page is drawn by scripts) · `False` when every list was there and no field is known to have been missing · `None` when unknown |
| `wait_for` | in a browser, a selector to wait for — a text field filled in every record at scan time |
| `viewport` · `locale` | the window size and languages of the scan |
| `delay` | seconds between requests to the site — robots.txt's crawl-delay or the delay you set in the extension, the larger |
| `robots` · `sign_in` · `proxy` · `antibot` · `charset` | robots.txt then (`RobotsState`), whether sign-in was needed, the proxy you set for the page, bot protection seen, the encoding |
| `pager` · `pages(upto=None)` | the first pager's `PagerKind`, and a numbered pager's page addresses `[{n, url}]` |
| `grew_on_scroll` | the keys of the lists whose records grew when the scan scrolled to the bottom once |
| `measured_at` · `evidence` | when it was measured, and the measurements behind all this |

`grew_on_scroll` is an observation from the scan: the window was scrolled to the bottom once and more of that list's
records appeared. The HTML you fetch may hold only the first batch; whether to scroll is up to your code. A list not
named either grew no records then or was not measured.

`build()` measures what a scan in the extension measures by default. Two things differ:

- `sign_in` is never `True`. The extension can load the page once more with your cookies when you turn that on; the
  script does not.
- When a page's security policy blocks requests from scripts, `robots` is `RobotsState.UNKNOWN`, and `delay` and what
  the plain HTML shows are unknown (`None`). In Playwright, `new_context(bypass_csp=True)` avoids this.

### `page.scan`

What reading with the map gives, to make your tables or choose units before the first run. `scan.units` holds one
`ScanUnit` per unit the map reads (a unit turned off in the extension is not there):

| `ScanUnit.` | |
|---|---|
| `key` · `kind` · `name` | the unit's key in this map · `UnitKind.LIST` or `RECORD` (a single record) · its name (renamed in the extension, else its header) |
| `fields` | per field a dict: `key` · `type` · `attr` · `many` · `pair` · `off` · `off_by` · `role` · `fill_scan` · `hidden_scan` · `same_in_all` · `image_size` |
| `columns` | the keys of its rows, in order (a list with several layouts gives each row only its own layout's fields; `columns` holds them all) |
| `expected_records` · `expected_boxes` | records and boxes at the scan |
| `pager` · `has_headers` · `actions` | its pager, whether it has header places, its action keys |
| `place` | where it was at the scan (`UnitPlace`, None in older maps) |
| `unfixed_since` | when a rebuild last could not fix it (UTC `datetime`), None when none |
| `link_keys` | its fields that hold links |

In `fields`: `off` and `off_by` say whether a field is turned off and why — None (on), `"map"` (turned off in the
extension by hand), `"rule:small_images"` · `"rule:constant_fields"` · `"rule:action_fields"` · `"rule:hidden_fields"`
(by a rule — the map's, or yours), or `"fields_off"` (`FieldRules(off=…)`). `role` is `title` · `value` · `body`
(None for the record's main link); `fill_scan` · `hidden_scan` the share of records with a value · with a hidden
value at the scan; `same_in_all` whether one value was in every record; `image_size` `icon` · `avatar` · `larger` for
image fields. None where the scan did not say.

`place` is a snapshot from the scan's window, not where the unit is now: a rectangle around its records in document
pixels (`x` · `y` · `width` · `height`), the document's and the window's size then, and the shares worked out from
them (`width_share`, `area_share`, `left_share`, `top_share`, `in_first_screen`). A responsive page lays out
differently in another window, so look at `window_width` with it.

## First maps from code

Pages usually get their first map from a scan in the extension — for a few sites that is easier, and you see what the map
holds as you scan. For a long list of addresses, your code can make them. Turn on **Allow the SDK to make and rebuild
maps** on the console's API key page first (off by default; each map spends credits like a scan).

```python
from olssigo import BuildReason

pages = olssigo.group("grp_...", rules=rules)

for url in pages.missing(urls):                         # urls: your list — a file, a database
    tab.goto(url)                                       # your code opens it, in your browser
    result = pages.build(tab.evaluate(pages.capture_script()), url=url)     # back once the server has taken it
    if result.reason == BuildReason.NO_CREDITS:
        break
for sent in pages.build_status(urls):                   # what became of the ones sent within a day
    print(sent.url, sent.status, sent.credits)
```

Nothing here waits for a map. The server makes it after `build()` is back — in half a minute or so, in a few minutes when the
model has to start first — whether your script still runs or not. Run the script again, by hand or every hour: an address
whose map is being made is neither opened nor sent, `build_status()` says how far it is, and a new map is among the pages
loaded. Adding a site is adding a line to the list.

Opening a page is your browser's, and an address that does not open is its exception: catch it, or the loop stops at that
address on every run. Open each one in a tab of its own — in Playwright, a tab whose address did not open fails on the next
one too. And give the capture script a limit: Playwright's `evaluate()` has none, so a page whose own script never ends
holds the loop. With its asyncio API, `asyncio.wait_for(tab.evaluate(script), 60)` ends the wait.
[`build_from_list.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/build_from_list.py) does all three: it
is the whole script, for a txt or csv file.

### `pages.missing(urls)`

The addresses to open: the set has no page for them, and no map is being made. As you gave them, in your order. An address
given twice comes once, an empty line not at all, and a line that is no address comes back as it is.

- The same address is the same host, path and query pairs. `www.`, `http` or `https`, the pairs' order, empty values and
  the part after `#` make no difference; nor does a page number the page's map knows (`page=2`). Any other pair does
  (`code=notice` and `code=free` are two boards).
- It looks in the group you loaded and its subgroups. A page in another group is missing here.
- An address sent within a day, from any machine, is left out while its map is being made, and when nothing was found on it.
  A line in the log says how many; `build_status()` says which. One that `failed` comes at once again.
- When one has no page, it asks the server before it answers: what was sent to this group within a day, and what changed —
  another machine or the extension may have made it. The set has the new pages then, and `pages.events` gains what it
  learned. With no answer it goes by the pages already loaded.
- Your list is not sent. The server names an address it was given by a fingerprint (SHA-256), and the SDK looks for yours
  among them.

### `pages.capture_script()`

Run it in your browser on the page, as `page.capture_script()` ([Turning rebuilding on](#turning-rebuilding-on)), in a
window of 1440×900 or the like, and give the text (JSON) it returns to `build()`. It collects what a rebuild's script
collects, and what the page is like, for `page.hints`: it asks the site for `robots.txt` once (without cookies), and scrolls
the window to the bottom once and back, to see which lists grow. It leaves nothing behind in the page.

Run it once the list is on the screen. The script waits for the page to stop changing, not for a list the page is still
fetching — a map made before it came does not have it. With Playwright, `tab.wait_for_load_state("networkidle")` before it
is usually enough.

### `pages.build(captured, *, url, force=False)`

It is back once the server has taken the page. `url` is the address you gave your browser — the map is saved with it,
whatever the browser's address became. The map goes into the group you loaded. What is sent is what a scan sends: the page's
elements, a skeleton of its plain HTML (no text) and what the script measured — not the HTML, cookies or their names, or the
text of robots.txt. What happens to one page is never an exception, so the loop goes on; only a wrong key, group or argument
is.

The server keeps a few of an account's pages in line, and leaves one place for a scan in the extension. With the line full,
`build()` waits for a place — half a minute or so, ten minutes at most — and says so in the log once.

| `BuildResult.` | |
|---|---|
| `status` · `reason` | `BuildStatus` · `BuildReason` (when `skipped`) — below |
| `url` | the address you gave |
| `final_url` · `http_status` · `title` | the screen that was open: its address, status and title. Whether it is a sign-in page the SDK does not know — the title tells you |
| `credits` | spent, as the server counts them. 0 when `build()` gave you an earlier one's result. None when not known: still being made, or `skipped` · `server` |
| `code` | with `refused`, the server's error code |
| `events` | the `build` event — not in `to_dict()`, whose values it carries |
| `to_dict()` · `to_json()` | JSON |

| `status` · `reason` | What happened | Credits |
|---|---|---|
| `pending` | taken: the map is being made — by this call, or by an earlier one of any machine. It is made to the end | held, spent when it is done |
| `created` · `nothing_found` | what became of one sent before: its map is there, the set does not know it yet (`pages.refresh()`) · nothing was found on it within a day | 0 |
| `skipped` · `exists` | the set has a page with this address. Nothing sent | none |
| `skipped` · `other_page` · `status` | the browser was on another page (`final_url`) · the page did not answer 200 (`http_status`). Nothing sent | none |
| `skipped` · `blank` | nothing is drawn on the page: it did not finish, or the site shows your browser nothing. Nothing sent | none |
| `skipped` · `too_many_nodes` | the page has more nodes than the model takes | none |
| `skipped` · `refused` | the server did not take this page (`code`: `query_not_saved` — **Save full page addresses** is off in the extension and the address has a query) | none |
| `skipped` · `no_credits` · `server_off` | not enough credits · the console's switch is off | none |
| `skipped` · `busy` | no place came free in your line. Not sent; a later run sends it | none |
| `skipped` · `server` | the server did not answer. It may have taken the page: if it did, the next run's `missing()` leaves the address out, and `build_status()` has it | not known |
| `skipped` · `sdk_too_old` | the server takes this only from a newer SDK | none |

The same address in the same group is made once, however many machines send it: the others are given the same one, for 0
credits. A subgroup is a group of its own: an address sent to a group and to its subgroup at the same time gets two maps.
For a day after it was sent, an address with nothing found gives that answer. `force=True` sends it again within
that day and spends the credits again — for the same page the model gives the same answer, so it helps only when the page
has changed.

### `pages.build_status(urls)`

What became of the addresses of `urls` sent within a day, from any machine: a `BuildResult` for each, in your order, with
`url`, `status` and `credits`. An address not sent within a day has none. It asks the server for what was sent to this
group; your list is not sent. With no answer the result is empty, and the log says so.

| `status` | What happened | Credits |
|---|---|---|
| `pending` | the map is being made | held (`credits` is None) |
| `created` | the map was made. It is in the set after the next load, or after `pages.refresh()` | spent |
| `nothing_found` | no list and no record on the page — no map | what a failed scan costs |
| `failed` | the service could not make it. `missing()` gives the address again | none |

To read the new maps in the same run, wait for them:

```python
while any(sent.status == BuildStatus.PENDING for sent in pages.build_status(urls)):
    time.sleep(30)
pages.refresh()
```

What this means for a list you send every hour:

| Case | What happens | Your code sees | Credits |
|---|---|---|---|
| a sign-in or maintenance screen, and nothing found on it | no map | `pending` · `title` when it is sent, then `nothing_found` | 2 |
| such a screen, and a list or record found on it | a map of that screen | `pending` · `title` when it is sent, then `created` | 10 |
| an address where nothing was found, in the list again and again | left out for a day, then sent again | `nothing_found` | 2 a day |
| the script stopped, or runs twice at once | what was sent is made to the end, and nothing is made twice. Two runs at once open the same pages twice | `pending`, then `created` | once |
| the address of a map you deleted | the group has no map of it, so it is made again. A page moved to another group too, once a day has passed since it was sent | `page_removed` in `pages.events`, then `pending` | 10 |
| an address taken off your list | its map stays | — | 0 |
| the browser landed on another page (`/` → `/main.do`, `/login`) | not made | `skipped` · `other_page` · `final_url` | 0 |
| a blocked or missing page (403 · 404 · 500) | not made | `skipped` · `status` · `http_status` | 0 |
| a page made in the extension, listed under another address | another page: made once. The page's own address is `page.url` | `pending`, then `created` | 10 |
| not enough credits | not made | `skipped` · `no_credits` | 0 |

(2 and 10 are what the standard model costs; [Credits](https://olssigo.com/docs/plans.html) has the current numbers.)

Fields your rules need that a new map does not have: look at `page.scan` after `refresh()`, as the example does.

### `check_robots(url)`

```python
from olssigo import RobotsState, check_robots

check = check_robots(url)                               # before you open the page
if check.state == RobotsState.DISALLOWED:
    print(url, check.rule)                              # "Disallow: /board/"
```

Fetches the site's `robots.txt` and judges the address by it, by the rules for every bot (`User-agent: *`):
`RobotsCheck(state, rule, crawl_delay)`, `crawl_delay` in seconds. The one request the SDK itself sends to a site you
read; your API key does not go with it. A site is asked once a day in a process. One that does not answer, or answers
429 or 5xx, is `UNKNOWN` — never an exception — and is asked again next time. No other function calls it: a page
robots.txt disallows is yours to leave out.

## Reading

`page.read(source, *, url=None, page_no=1, units=None, status=None, headers=None, final_url=None, rendered=None)`

- `source` — the HTML (text, or bytes: decoded by BOM, Content-Type, `<meta charset>`, then UTF-8), or what your fetch
  gave: a requests · httpx · Scrapy response (body, status, headers, final address) or a Playwright sync page ·
  Selenium driver (the drawn page — `rendered`). The SDK tells them apart by their shape and imports none of them. The
  keywords give or override those facts.
- `url` — the address you fetched. Default: the page's (from page 2 on, the response's).
- `page_no` — 2 and up for the next pages (below, "Paging"): their record counts are not compared with the scan.
- `units` — read only these units (below, "Reading only some units").
- `rendered` — the HTML came from a browser, or you know that it is the whole page: its size is compared with the
  map's drawn page, so a block screen that replaced a page drawn by scripts is `blocked` too. With `False` it is
  compared with the raw HTML.

| `reading.` | |
|---|---|
| `verdict` | one word (`Verdict`) — below |
| `usable` | `True` for `ok` and `degraded` |
| `rows(*, unit=None, include_broken=False)` | the rows, flat. By default only the units that read (`ok` · `degraded`) — a page `stale` because of one unit still gives the others' rows. `include_broken=True` for every unit's, `unit=` for one |
| `problems` | the problems that made the verdict, as values (`Problem`, below) — the page's first, then by unit |
| `outside_core` | problems found outside your core — they give no verdict. Empty with no core |
| `needs_rescan` | a unit no rebuild could fix does not read — scan the page again in the extension; `problems` name the unit (below) |
| `unfixed` | the keys of units a rebuild could not fix (below) |
| `units` | one `UnitReading` per unit read (below) |
| `try_browser` | a browser may read it — the plain HTML had no records, or a block screen was read from plain HTML. `False` for a page already read from a browser |
| `retry_after` | seconds to wait, when the site said so: a 429, a 503 with `Retry-After`, or `unavailable` |
| `should_rebuild` · `rebuild_skip` · `rebuild()` | below, "When a map breaks" |
| `next_page` | the next page's address, when the map has a pager |
| `lists` · `single_records` | per unit, as JSON: `key`, `name`, `verdict`, `problems`, `outside_core`, `core`, `unfixed_since`, `replaces`, boxes → rows (`fields`, `actions`), `pagination` |
| `map_id` · `map_role` | which map read it — `current`, or `spare` (`MapRole`) |
| `page_id` · `page_key` · `url` · `page_no` · `same_page` | |
| `vendors_seen` · `challenge_marks` | bot-protection vendors seen on the page · the page looks like a human check |
| `read_without` · `read_units` | what your rules left out (`"pagination"`, `"list_headers"`) · the unit keys read with `units=` (None when every unit was) |
| `events` | what happened during this read |
| `to_dict()` · `to_json()` | plain JSON — `units` is not in it (it repeats `lists` · `single_records`) |

`UnitReading` — one unit of this read: `key` · `kind` · `name` · `verdict` · `problems` · `outside_core` · `core` (the
core fields this unit has) · `records_now` · `records_scan` · `boxes` · `place` · `unfixed_since` · `replaces` (the key
of the unfixed unit this one took the place of, else None) · `fields` · `rows()`. `fields` holds, per field that is on,
its `role` and this read's numbers next to the scan's: `fill_scan` · `fill_now` (share of rows with a value),
`same_now` (every row holds the same value now — None with fewer than three values), `placeholder_now` (share of
`data:` values — link and image fields), `shape_scan` · `shape_now` (the values' shape). They never change the verdict.

### Rows

Each row is led by `list_key` (the unit), then `_list` (which box — a list can appear once per section),
`_list_title` · `_list_href` (its header — `_list_title_1` … for more) and `_list_name`, then the map's fields by the
names the map gives them. Each value is text, a list of texts (`many`), a `{"key", "value"}` pair, md text, or `null`.

A record with no value in any field is not a row. A list can also name what its records always have
(`required_kinds` — some of `title`, `link`, `image`): a record with no value in any field of those kinds is not a row,
even if other fields have values — a widget or a promo box that the record selector also catches drops out this way.
Fields turned off still count here; their values stay out of the row.

Rows carry no identity. What makes two rows the same is yours to decide — the link column when it holds a real
address, otherwise the columns that never change (number, title, date). Leave out columns that change on their own,
such as view counts, or the same post comes back as a new row:

```python
import hashlib
import json


def key_of(page, row):
    """Yours: the link when it is a real address, else the columns that never change (not a count like `number`)."""
    link = row.get("link")
    stable = link if isinstance(link, str) and link.startswith("http") else json.dumps(
        {k: v for k, v in row.items() if k not in ("list_key", "number")}, sort_keys=True, ensure_ascii=False)
    return page.id, row["list_key"], hashlib.sha256(stable.encode("utf-8")).hexdigest()[:16]
```

## Verdicts

| Verdict | When | What to do |
|---|---|---|
| `ok` · `degraded` | the map fits (`degraded`: core fields came back empty, the count changed a lot, or a unit no rebuild could fix does not read — `needs_rescan`) | use the data |
| `stale` | the map no longer fits the page — also when a list comes back empty. For a page whose list may rightly be empty (no search results, no posts today), look at `unit.records_now` | rescan it in the extension, or rebuild it |
| `needs_browser` | a list that was not in the plain HTML at the scan is not in this HTML either (scripts draw it, or it comes only with cookies), or the page turned into a script page — `try_browser` | fetch with a browser, or with [your cookies](#pages-that-need-your-cookies) |
| `blocked` | 403 · 429 · 503, a challenge page, or a page much smaller than the map's — another screen came instead (a block, check, sign-in or maintenance screen) | change how you fetch; wait `retry_after`. A rescan will not help |
| `gone` | 404 · 410 | the page is gone — tidy it up in your drawer |
| `unavailable` | 500 · 502 · 504 | try again later (`retry_after`) |
| `moved` | you asked for the page and were sent to another (`final_url` — home page, sign-in). Asking for another address that lands on the page is not moved | check the address or the sign-in |
| `no_map` | this SDK has no map it reads for the page: its file could not be downloaded (`map_not_loaded`), or it is newer than this SDK reads (`map_too_new`) and no spare is older | `pages.refresh()`, or `pip install -U olssigo` |

`gone`, `unavailable` and `moved` are told from the response first; then the verdict table decides, the same as the
extension. A unit's verdict is the worst of its problems; the page's is the worst of its units'. A unit a rebuild
could not fix makes the page `degraded` at worst while another unit reads —
[Units a rebuild could not fix](#units-a-rebuild-could-not-fix).

## Problems

Each problem is a `Problem` — compare its `kind`, not its `text` (the text carries numbers and may be worded better
later):

| `Problem.` | |
|---|---|
| `kind` | `ProblemKind` — None for a whole-page verdict's problem (`gone` · `unavailable` · `moved` · `needs_browser` · `no_map`) |
| `area` | `Area` — what it is about: `field` · `label` · `header` · `heading` · `action` · `pager` · `rendering` · `records` · `response` |
| `field` | the field key, for a problem with one field |
| `before` · `now` | the scan's value and this read's (below); None when unknown |
| `unit` | the unit key; None for the page's own problems |
| `text` | a sentence for people — log it, do not parse it |

| `ProblemKind` | Text | Verdict | `area` · `before` → `now` |
|---|---|---|---|
| `NO_LISTS` | `no lists matched` | `stale` | records — the list's selector finds nothing |
| `NO_RECORDS` | `no records matched` | `stale` | records — the records' selector finds nothing |
| `RECORD_NOT_FOUND` | `record not found` | `stale` | records — a single record's selector finds nothing |
| `RECORD_MATCHED_MANY` | `record matched N` | `stale` | records — → places found |
| `EVERY_FIELD_EMPTY` | `every field empty` | `stale` | field — records found, no field has a value |
| `FIELDS_EMPTY` | `N of M fields empty` | `stale` | field — fields judged → empty |
| `FEWER_RECORDS` | `records A -> B` | `degraded` | records — scan's records → now |
| `MORE_RECORDS` | `more records A -> B` | `degraded` | records — scan's records → now, and no record is built as at the scan |
| `FIELD_MISS` | `field K miss …` | `degraded` | field — share empty at the scan → now |
| `FIELD_SHAPE` | `field K shape changed` | `degraded` | field — every value looks different (numbers for text, much longer or shorter); one value still like the scan's is enough to pass |
| `FIELD_SAME` | `field K same in all rows` | `degraded` | field — a field that varied has one value in every row, and its values no longer look as at the scan (or that is unknown) |
| `TEXT_CHANGED` | `header K changed` · `label …` · `heading …` · `action …` | `degraded` | header · label (with `field`) · heading · action |
| `RENDERING_CHANGED` | `rendering changed` | `degraded` | rendering — drawn by scripts at the scan (0 · 1) → now |
| `PAGER_GONE` | `pager gone` | `degraded` | pager — the links to the next pages are not found |
| `ROBOTS` | `robots.txt now disallows` | `blocked` | response |
| `SIGN_IN` | `sign-in now required` | `blocked` | response |
| `BOT_PROTECTION` | `bot protection appeared` | `blocked` | response — bot protection the map did not have |
| `HTTP_STATUS` | `http N` | `blocked` | response — → the status |
| `PAGE_SHRANK` | `page elements X -> Y` | `blocked` | response — the scan's elements → now: another screen came |
| `PAGE_SMALLER_THAN_RECORDS` | `page elements Y < records N` | `blocked` | response — the scan's records → the page's elements |

What the kinds can and cannot tell you. Records found but read wrong (`FIELDS_EMPTY` ·
`EVERY_FIELD_EMPTY` · `RECORD_MATCHED_MANY`) means the map's selectors are off. Nothing found (`NO_LISTS` ·
`NO_RECORDS` · `RECORD_NOT_FOUND`) means the site changed, or that part is not on the page right now, or it was not
drawn yet (it loads on scroll, or late) — the kinds alone cannot tell these three apart.

## Rules

| `Rules(…)` | Default | |
|---|---|---|
| `core` | `()` | the field keys and areas that matter |
| `fields` | as each map has them | `FieldRules(…)` — which fields are on (below) |
| `rebuild` | `None` | `RebuildRules(…)` — None: never rebuild |
| `spares` | `True` | read with the page's spare maps when the current one does not fit |
| `pagination` | `True` | read the map's pager — `False` for a pager the map caught wrong (below, "Paging") |
| `list_headers` | `True` | give the list headers — `False` leaves them out of the result |
| `thresholds` | the shared table | `Thresholds(…)` — another value can give another verdict than the extension on the same page |

A `Rules` is frozen: build one and give it to as many groups as you like. A wrong value is a `ValueError` or
`TypeError` when you build it (an area that always counts in `core`, a key in both `on` and `off` of `FieldRules` …).

`Thresholds(…)` takes only the values to change: `record_ratio_low` (fewer records than this share of the scan's →
`degraded`), `record_ratio_high`, `field_drop` (a field empties this much more often than at the scan → `degraded`),
`stale_field_share` (this share of the judged fields all empty → `stale`), `pager_min_pages`,
`field_empty_min_expected`, `page_shrink_ratio` and `rendered_shrink_ratio` (a page this much smaller than the map's
→ `blocked`).

### `core`

- Field keys are the map's own, numbers included (`"title"`, `"text_3"`); areas are `Area.LABEL` · `HEADER` ·
  `HEADING` · `ACTION` · `PAGER` · `RENDERING`. A key and an area are told apart by type: the text `"pager"` is a
  field key.
- A field problem (`FIELD_MISS` · `FIELD_SHAPE` · `FIELD_SAME`) counts when its field is in the core; otherwise it goes
  to `outside_core`. `FIELDS_EMPTY` is counted over the core fields alone.
- A problem of one of the six areas counts when the area is in the core.
- Problems with the records (`records`) and the response (`response`) always count — a list that is gone, records
  that are gone, every value empty, far fewer or more records, a block.
- Each unit applies the core fields it has (`unit.core`). A unit with none of them is judged as if there were no core,
  so one core over hundreds of maps does not blind the maps without those fields.
- A core field turned off by your rules leaves the core.

### Which fields are on: `FieldRules`

```python
from olssigo import FieldRules, Rules, SmallImages

rules = Rules(fields=FieldRules(small_images=SmallImages.AVATARS, constant_fields=True, off=("number",)))
```

| `FieldRules(…)` | Default | |
|---|---|---|
| `small_images` | the map's | `SmallImages.NONE` (keep every image) · `ICONS` (icon-sized off) · `AVATARS` (icon- and avatar-sized off) — by the size at the scan |
| `constant_fields` | the map's | `True` turns off fields with one value in every record; `False` keeps them |
| `action_fields` | the map's | `True` turns off button texts; `False` keeps them |
| `hidden_fields` | the map's | `True` turns off hidden text; `False` keeps it |
| `on` · `off` | `()` | field keys to turn on or off whatever the rules say — the server's names (`title` · `number` · `image_2` …) or the name you gave a field in the extension |

Fields are turned on and off on the SDK's copy of each map, before reading — the map on the server stays as it is.
For each field, in order:

1. `off` turns it off; `on` turns it on.
2. Turned off in the map by one of the map's rules (an image's size, one value in every record, a button text, hidden
   text): with that rule given in your `Rules`, it is judged again by your value — it may come back on; without it, it
   stays off.
3. Turned off in the map by hand: it stays off (turn it on with `on`).
4. On in the map: turned off when a rule you give matches it.

A map with no rules of its own is read as one with every rule off. `small_images` leaves alone an image field whose
size was not measured; `hidden_fields` never turns off the record's main link. A field turned back on is in the rows
and judged against the scan (read only, when the scan has nothing on it); a field turned off is in neither the rows
nor `unit.fields`. A rebuilt map is switched again on its next read. `page.scan` shows the outcome (`off` · `off_by`).

### Reading only some units

`page.read(…, units=[…])` reads only the units given; the others are left out of everything the read gives. It is for
units of no use to you at all — a side list, a promo box. A part that comes and goes is read, not left out: once a
rebuild could not fix it, the page is `degraded` while it is missing, not `stale`, and its rows come back with it.

Choose before reading, from `page.scan.units`, by a rule that holds for every map — not by keys written in your code:

```python
from olssigo import UnitKind


def steady(unit):
    """Yours: a list with a title field and 10 records or more at the scan."""
    return (unit.kind == UnitKind.LIST and (unit.expected_records or 0) >= 10
            and any(f["role"] == "title" and not f["off"] for f in unit.fields))
```

- **What is left out.** The units not chosen are not read: not in the verdict, the problems, `units`, `lists` ·
  `single_records`, `next_page` or the rows.
- **What they are still used for.** Whether the HTML came whole: when the units read find no record in plain HTML,
  a record in another unit means the page is `stale`, not `needs_browser`, as a read of every unit says.
- **A whole-page verdict** (`gone` · `unavailable` · `moved` · `blocked` for a 403 · 429 · 503) does not depend on the
  units chosen.
- **What `units` takes:** `page.scan.units`, `reading.units` or unit keys; a key given twice is read once. A single
  string or a dict is a `TypeError`; an empty list a `ValueError`. A key the map does not read is a `ValueError` that
  names it.
- **Spare maps.** A spare is tried only if it has every unit chosen — no other unit is read in their place.
- **It changes nothing.** The map stays as it is and nothing is sent. `reading.rebuild()` sends the units that do not
  read the captured page, or those you pass to its own `units=`.
- **`reading.read_units`** lists the keys read, so a result kept and looked at later says "not read", not "not there".

## When a map breaks

`page.read()` does the first steps itself:

1. The current map reads the page — done (`reading.map_role` is `current`).
2. It is `stale`: the same HTML is read with the page's **spare maps** — its earlier extractions, for sites that
   switch layouts (A/B). The newest one that reads `ok` is used (event `spare_used`, `map_role: "spare"`), and tried
   first next time. `Rules(spares=False)` skips this.
3. None fits: `stale`. Rescan the page in the extension (the new map comes in with the next `refresh()`, event
   `map_refreshed`) — or rebuild the map from your own browser.

### Turning rebuilding on

```python
from datetime import timedelta

from olssigo import Adopt, RebuildRules, Rules, Verdict

rules = Rules(core=("title", "date"), rebuild=RebuildRules(
    when=(Verdict.STALE, Verdict.DEGRADED),     # units to rebuild: broken, or with core fields gone empty
    adopt=Adopt.IF_CORE_KEPT,                   # adopt a rebuilt map that keeps every core field key
    every=timedelta(days=1),                    # a page at most once a day, counted across machines
    retry_unfixed_every=timedelta(days=30),     # a unit a rebuild could not fix: again after 30 days
    wait_seconds=0,                             # 0: `pending`, taken up by the next rebuild() of the page
))
```

Turn it on in the console too: **Allow the SDK to make and rebuild maps** on the API key page (off by default; each rebuild
spends credits like a scan). While it is off, a rebuild is `skipped` with `server_off`.

`reading.should_rebuild` is `True` when all of these hold — it asks nothing and opens nothing:

- the rules have `rebuild`, and the page came from the server (not `Page.from_map`);
- the verdict is not `blocked` · `gone` · `unavailable` · `moved` · `needs_browser` · `no_map` — those are not map
  problems;
- a unit's verdict is in `when` (or a spare map read the page — the page's own map is the stale one), not all of them
  tried within `retry_unfixed_every` by a rebuild that could not fix them;
- the page was not rebuilt within `every`.

The page's open rebuild — sent from any machine and not finished — makes it `True` too: the next `rebuild()` takes it
up, with no credits. When it is `False`, `reading.rebuild_skip` says why: `RebuildSkip(reason, retry_at)` with
`off` · `offline` · `not_broken` · `interval` (with `retry_at`) · `already_tried` (with `retry_at`) · `blocked`.

`reading.rebuild(captured, *, units=None, force=False)`:

- `captured` is what `page.capture_script()` returned, run by your code in your browser on the page —
  `tab.evaluate(script)` (Playwright, Puppeteer — `await` it when async), `driver.execute_script("return " + script)`
  (Selenium), or any browser that runs JavaScript. The SDK never drives a browser: a tab, a driver or anything but
  the returned `dict` is a `TypeError`; `None` (the script gave back nothing) is a `ValueError`.
- Open the page at `page.hints.viewport` and `locale` first. The script does not resize, scroll or click; another
  window size still goes, with a `viewport_mismatch` event. It waits for the page to settle (up to
  `settings.CAPTURE_WAIT_SECONDS`), reads the elements and fetches the address once without cookies for the plain
  HTML's skeleton, and leaves nothing behind in the page.
- It makes the same check first. Nothing to send: `skipped`, without using the capture or sending — so capture only
  when `should_rebuild` is `True`.
- It reads the captured page with the current map and sends the keys of the units whose verdict is in `when` — none
  (the browser's page reads): `skipped` with `not_broken`.
- `units=` sends the units you choose as they are — even ones that read, or that a rebuild could not fix — and leaves
  the others as they are. It takes what `read(units=…)` takes. It is the only way to rebuild a unit that reads.
- `force=True` passes `every` and `retry_unfixed_every` (not `not_broken`, not a block screen, not the console's
  switch) — for a person who looked at the page.

The capture script reads the page as it is when you call it — scroll or click first if the records load later. Only
the page's nodes (and its address, window, scroll) go to Olssigo, never its HTML; the script also fetches the page once
more without cookies and keeps only its structure (tags, classes, positions, the shape of values — no text), which the
server measures the rebuilt map from the way it measures the extension's scans. The captured HTML stays in the SDK:
it is the screen the rebuilt map is checked on.

### The result

| `RebuildResult.` | |
|---|---|
| `status` | `RebuildStatus` — below |
| `reason` | `RebuildReason` — why it was rejected or skipped |
| `id` | the rebuild's id (`page.last_rebuild.id` while it is open) |
| `reading` | the captured page read with the map the page has after the call — the new map once adopted. None when nothing was captured |
| `charged` | this call spent credits |
| `resumed` | it took up the page's open rebuild |
| `key_changes` | which list and field keys carry over to the rebuilt map |
| `units` · `left_out` | per unit `KEPT` · `FIXED` · `UNFIXED` · `ADDED` (None for a map built anew) · fixes and added units the check did not use: `NOT_READ` · `CORE_LOST` |
| `map_id` · `previous_map_id` · `page_id` · `retry_at` · `events` | |
| `adopt()` | makes a `ready` rebuild the page's map → a new result, `adopted` |
| `to_dict()` · `to_json()` | JSON |

| `status` · `reason` | What happened | Credits | Next |
|---|---|---|---|
| `adopted` | the rebuilt map passed the check and is the page's map now | spent | `result.reading` is read with it |
| `ready` | it passed the check and was not adopted (`Adopt.NEVER`) | spent | look at `result.units` and `result.key_changes`, then `result.adopt()`. Left, a `rebuild()` takes it up again only `every` after it was first answered (none with `every=None`; at once if your rules now adopt), with no credits |
| `rejected` · `check` | it does not read the screen you captured | spent | rescan in the extension — the server will not rebuild this same screen for a while |
| `rejected` · `core_lost` | `Adopt.IF_CORE_KEPT`, and a core field key (no core: any field key), a list or a record would be lost — the page keeps its map, the rebuild is declined | spent | `result.key_changes` says which; a person decides — rescan in the extension. The server will not rebuild this same screen for a while |
| `rejected` · `candidate_changed` | the map was edited in the extension between the check and the adopt, twice | spent | rebuild again later |
| `rejected` · `sdk_too_old` | the rebuilt map is newer than this SDK reads — left on the server | spent | `pip install -U olssigo` |
| `failed` | the server could not rebuild it (`failed` · `expired`) | the failure cost | rescan in the extension |
| `pending` | not done yet — what `rebuild()` gives at once with `wait_seconds=0` | held, spent when it is done | nothing: the next `rebuild()` of the page takes it up, on any machine, for three days |
| `skipped` · `off` · `offline` | rebuilding is not on in the rules · a page from a map file | none | |
| `skipped` · `interval` | the page was rebuilt within `every` — nothing captured, nothing sent | none | wait for `result.retry_at`, or `force=True` |
| `skipped` · `not_broken` | no unit in `when` is broken on the page | none | to rebuild units that read, choose them: `units=` |
| `skipped` · `already_tried` | every broken unit was tried within `retry_unfixed_every` by a rebuild that could not fix it | none | wait for `result.retry_at`; or scroll to the part and `force=True`; or rescan |
| `skipped` · `blocked` | the page reads as a block screen, gone, unavailable, moved or in need of a browser | none | change how the browser fetches |
| `skipped` · `status` · `other_page` | the captured page did not answer 200, or is not the page | none | check what the browser opened |
| `skipped` · `map_changed` | the page's map changed on the server since it was loaded | none | `pages.refresh()`, then rebuild |
| `skipped` · `server_off` | **Allow the SDK to make and rebuild maps** is off | none | turn it on in the console |
| `skipped` · `no_credits` · `same_page` | not enough credits · the server rebuilt this same screen lately and it was not adopted | none | |
| `skipped` · `too_many_nodes` | the page has more nodes than the model takes | none | rescan in the extension |
| `skipped` · `sdk_too_old` · `server` | the page's map is newer than this SDK reads · the server did not answer | none | |
| `skipped` · `busy` | no place came free in your account's line — a few pages at a time, builds and rebuilds together | none | nothing: a later run sends it |

A rebuild of the page under way, or finished a few minutes ago, is handed back instead of a new one — no second
charge (`charged` is `False`). A rebuild where the model found none of the units to fix is not `failed`: the map
comes back with those units `UNFIXED`, and it costs what a failed scan costs. `adopt()` and `revert()` spend nothing.

### What a rebuild changes

A rebuild fixes only the units that do not read the page you captured; the units that read stay exactly as they were.
A new part of the page is not added — scan it in the extension — with two exceptions:

- when it cannot fix a unit and another one now stands in that unit's place on the page, it adds that one, under a new
  key (`ADDED`; `unit.replaces` names the old one). The old unit stays in the map, `UNFIXED`. When an added unit breaks
  in turn, a later rebuild may put another in its place, or take it out once the old one reads again; it takes out only
  what a rebuild added, and nothing you renamed or switched in the extension;
- when no unit reads the page, the map is built anew, as a rescan would, and its units may differ.

The check is per unit: a `KEPT` unit must read the captured page as it did before (else the whole rebuild is
`rejected`, `check`); a `FIXED` or `ADDED` one must read it (`ok` or `degraded`, with records). One that does not pass
is left out — the rebuilt map is asked for again without it, with no second run of the model — and the unit stays
`UNFIXED` (`left_out`: `NOT_READ`, or `CORE_LOST` when it would drop a core field key with `Adopt.IF_CORE_KEPT`).

| `Adopt` | A rebuild that fixes some units | A map built anew |
|---|---|---|
| `NEVER` | `ready`: look, then `result.adopt()` | `ready`, the same |
| `IF_CORE_KEPT` | adopts, but uses no fix that drops a core field key: that unit stays `UNFIXED` | adopts when every core field key (no core: every field key), list and record carries over — new keys are fine; else `rejected` (`core_lost`) |
| `ALWAYS` | adopts every fix that reads the page | adopts; `result.key_changes` and the event `map_adopted` say what changed |

`page.revert()` undoes a map the SDK rebuilt, and gives the page as it is now; maps made in the extension are refused
(`RevertRefused`, `not_sdk_map`).

### Units a rebuild could not fix

`unit.unfixed_since` (on `reading.units` and `page.scan.units`) is when a rebuild last could not fix the unit. It says
a rebuild tried, not that the part is gone. Three common causes:

- the part was not on the page then — an event banner, "no posts today", a list that fills up later;
- it was not drawn on the screen captured — scroll to it, or wait for it, before `rebuild()`;
- its layout changed more than a rebuild can follow — rescan the page in the extension.

Such a unit keeps its own verdict and problems in `reading.units`, and `reading.unfixed` lists it. What the page says:

| The unfixed unit | The unit added in its place | The page |
|---|---|---|
| reads | reads or not | from every unit that counts — the added one does not when it fails to read |
| does not read | reads | `degraded` at best, `needs_rescan` — rows come under the added unit's key |
| does not read | none | `degraded` at best, `needs_rescan` |
| no unit reads | | `stale`, `needs_rescan` |

So a page whose other units read stays usable, and never says `ok` while a part is missing. An added unit was found by
its place alone: it may be the same list redesigned, or another one that moved in. Rescan the page in the extension to
settle it; the map then reads `ok`. A unit without any of your core fields (`Rules(core=…)`), on a page where another
has one, changes neither. The mark stays after the part comes back — the next rebuild of the page, or a rescan, clears
it. While it is younger than `retry_unfixed_every`, a page whose only broken units are marked is not sent
(`already_tried`); a unit that newly breaks is sent at once.

**Pages that repeat.** Say a script runs every hour over 1,000 maps and 50 of them show a part only at times: each of
the 50 is rebuilt once, then not again for 30 days — 50 rebuilds a month, where a loop with no interval and no marks
would send up to 50 × 24 = 1,200 a day.

### The open rebuild and `every`

Before anything is captured, `rebuild()` looks at the page's last rebuild (`page.last_rebuild`), sent from this or
any machine. If it is still open — not adopted, declined, failed or expired — the call asks for its state once instead
of sending again, spends nothing, and sets `result.resumed` (event `rebuild_resumed`):

| The open rebuild | `rebuild()` gives |
|---|---|
| still running | `pending` again — nothing captured |
| done, for the map the page has | the rebuilt map, checked on the page as it is now (captured only then) and adopted per `adopt` — once it was `ready`, only `every` later |
| done, but the captured page is a block screen, another status or another page | `skipped` (`blocked` · `status` · `other_page`), left open |
| failed | `failed`, once |
| expired (three days), declined, or made for a map the page no longer has | closed — the call goes on as usual |

`every` counts from `page.last_rebuild.at`: the last time the server **accepted** a rebuild of the page, whatever came
of it. A rebuild of yours is written into the cache at once, so every process sharing the folder sees it; another
machine's is seen on your next load or `refresh()` after the interval. Two machines that rebuild the same page within
those minutes both send — the server hands the second one the first one's rebuild, so it is charged once. A rebuild
the server did not accept (`skipped`) changes nothing.

Limits: a page keeps three extractions, so a site with more than three layouts pushes the oldest out. The memory of
which map fit last lives in your process only.

## Paging

The SDK never fetches the next page — your loop does. Read the next pages with the same page and the page number
(`page_no`): an address you page to is not the page's own address, and from page 2 on the record counts are not
compared with the scan.

When the map has a pager, follow `reading.next_page`:

```python
url, page_no = page.url, 1
while url and page_no <= 3:
    reading = page.read(requests.get(url, timeout=30), url=url, page_no=page_no)
    save(reading.rows())
    url, page_no = reading.next_page, page_no + 1
```

A numbered pager also gives its page addresses before you fetch (up to the last page seen at scan time):

```python
addresses = [p["url"] for p in page.hints.pages()]
```

`kind` is `PagerKind.NUMBERED`, `NEXT` or `MORE`. A `MORE` button has no address: click `next.selector` in a browser
(`reading.lists[i]["pagination"]["next"]["selector"]`) and read the page again.

When the map has no pager, make the addresses yourself — one line of your code:

```python
for n in range(2, 4):
    url = f"{page.url}?page={n}"
    reading = page.read(requests.get(url, timeout=30), url=url, page_no=n)
```

An address on the page's path read with `page_no` 2 or more is that page, not another (`other_page`).

When the map caught a wrong pager, turn it off: `Rules(pagination=False)`. The read then has no `next_page` and no
`pagination`, a pager that disappeared is not `degraded`, and `reading.read_without` says `"pagination"`.

**Headers.** A list's headers (the title above it, a link in it) come in each row as `_list_title` · `_list_href`, in
`reading.lists[i]["boxes"][j]["headers"]`, and as the list's `name` when the map takes it from a header.
`Rules(list_headers=False)` leaves them out of the result. The verdict, the rows and how they are grouped stay the
same; `reading.read_without` says `"list_headers"`.

## Pages that need your cookies

Some pages show their list only to a visitor with cookies — after a sign-in, or once a region or a branch is chosen.
Scan them in the extension as any page, while you are signed in. In your code the SDK takes no cookies: fetch with
them yourself, and pass what came back.

```python
session = requests.Session()
session.cookies.update(cookies)                    # yours: the SDK never sees them
reading = page.read(session.get(page.url, timeout=30))
```

In a browser, sign in as you do now and pass the tab: `page.read(tab)`.

- **Pass the response or the tab, not only its HTML.** If the site sent you to its sign-in page, the final address
  shows it, and the verdict is `moved`.
- **A sign-in form at the same address is, to the SDK, your page without its list.** It cannot tell a sign-in form
  from another page. A response gives `needs_browser`. A tab usually gives `stale`, with `should_rebuild` `True`: a
  rebuild of that screen finds none of your lists and still costs credits. Whether you are still signed in is for
  your code to check. The same goes for `pages.build()`: a sign-in form at the address you gave costs a scan that found
  nothing — or makes a map of that form, when a list is found on it.
- **A short last page** — fewer than half of the scan's records — gives `needs_browser` too, because a page that
  scripts fill can look the same. `rows()` gives its rows all the same. If you know that the HTML is the whole page,
  pass `rendered=True`.
- **`page.hints` was measured without your cookies.** `browser` can be `True` for a page that a plain request with
  them reads. `sign_in` is usually `None` for such a page, unless **Check with my cookies** was on in the extension
  at the scan.
- **What leaves your machine.** `read()` sends nothing of the page. `capture_script()` runs in your signed-in tab, and
  `rebuild()` or `pages.build()` sends the text it read there to Olssigo, as a scan in the extension does — personal details on the
  screen included, your cookies not. The script also asks for the page once without cookies; that does not sign you
  out.

Whether a site lets you collect what is behind its sign-in is yours to check
([Collecting responsibly](https://olssigo.com/docs/collecting.html#collecting-responsibly)).

## Events

Events say what happened during a call, whatever the verdict. They ride on what the call returns: `reading.events` ·
`result.events` (a rebuild, an adopt or a build) · `pages.events` (loading). A verdict is not an event — `reading.verdict`
says it. `e.kind` · `e.page_id` · `e.alias` (the page's name — `None` for a map file) · `e.map_id` · `e.unit` ·
`e.reasons` · `e.data`; `e.to_dict()` is JSON for your queue.

**To tell people**, use the `olssigo` logger: each event is a line on it at its level in `settings.EVENT_LEVELS`. The
line names the page by its name, or its Page ID. The SDK adds no handler and sets no level — what shows, and where, is
your app's logging (`logging.getLogger("olssigo").setLevel(…)`). With no logging set up, Python prints warnings and
errors to stderr.

```python
import logging


class Alerts(logging.Handler):
    def emit(self, record):
        print("alert", self.format(record))                 # your chat · mail · pager


logging.getLogger("olssigo").addHandler(Alerts(logging.WARNING))
```

**To act in code**, read the events on the results — the logger only chooses lines; every event is on the result.
The events of `page.revert()` go to the logger only.

| `kind` | Level | When |
|---|---|---|
| `other_page` | warning | the address read is not the page's |
| `link_not_address` | warning | a link field holds no address (`javascript:…`) — the value is kept as it is |
| `read_without` · `vendor_seen` | info | your rules left something out · bot protection seen on the page that the map did not have |
| `spare_used` | info | a spare map read the page |
| `map_not_loaded` | warning | the page was loaded but its map file could not be downloaded (`data.cause`) — `pages.refresh()` |
| `map_too_new` | warning | the page's map is newer than this SDK reads (`data.version` · `data.max`) |
| `map_refreshed` | info | loading brought a new current map for the page (`data.previous_map_id` · `data.map_id`) |
| `page_removed` | warning | loading took the page off the list — its maps were deleted or it moved to a group not loaded (`data.reason` `deleted` · `left_group` · `data.page_key` · `data.url`); a `Page` you still hold reads `no_map` |
| `cached_maps` · `throttled` | warning | the server did not answer; the cache did · the server asked to wait (`data.retry_after`); the loaded maps were used |
| `rebuild_submitted` · `rebuild_resumed` · `rebuild_ready` | info | sent · an open rebuild taken up (`data.ticket` · `data.status`) · checked, waiting for `adopt()` |
| `map_adopted` | warning | a rebuilt map is the page's map (`data.key_changes` — your store should know) |
| `rebuild_rejected` · `rebuild_skipped` · `rebuild_left_out` · `rebuild_unchecked` · `viewport_mismatch` | warning | not adopted · not sent (`data.reason`) · fixes not used (`data.left_out`) · not checked · captured at another window size |
| `rebuild_failed` | error | the server could not rebuild it |
| `build` | warning | one `pages.build()` is back — `data` is `result.to_dict()` |
| `map_reverted` | info | `page.revert()` |

"Tell me only when it changed" needs the previous verdict — keep it in your store and compare.

## Constants

Compare with these instead of typing the words — a typo in a name is an error, a typo in a text is a condition that is
silently never true. Each constant is also its text (`Verdict.STALE == "stale"`; `json.dumps` and f-strings give
`"stale"`), so the JSON is plain text and a value read back from your database compares the same way. Arguments take
either.

| Constant | For | Values |
|---|---|---|
| `Verdict` | `reading.verdict` · `unit.verdict` · `RebuildRules(when=…)` | `OK` · `DEGRADED` · `STALE` · `BLOCKED` · `GONE` · `UNAVAILABLE` · `MOVED` · `NEEDS_BROWSER` · `NO_MAP` |
| `ProblemKind` | `problem.kind` | the table above |
| `Area` | `problem.area` · `Rules(core=…)` | `FIELD` · `LABEL` · `HEADER` · `HEADING` · `ACTION` · `PAGER` · `RENDERING` · `RECORDS` · `RESPONSE` |
| `SmallImages` | `FieldRules(small_images=…)` | `NONE` · `ICONS` · `AVATARS` |
| `Adopt` | `RebuildRules(adopt=…)` | `NEVER` · `ALWAYS` · `IF_CORE_KEPT` |
| `RebuildStatus` | `result.status` | `ADOPTED` · `READY` · `REJECTED` · `SKIPPED` · `FAILED` · `PENDING` |
| `RebuildReason` | `result.reason` · `reading.rebuild_skip.reason` · `RevertRefused.reason` | the table above, and for a revert `NOT_SDK_MAP` · `NOT_FOUND` · `NO_MAP` |
| `BuildStatus` | `result.status` of `pages.build()` · `pages.build_status()` | `CREATED` · `NOTHING_FOUND` · `PENDING` · `FAILED` · `SKIPPED` |
| `BuildReason` | `result.reason` of `pages.build()` | `EXISTS` · `OTHER_PAGE` · `STATUS` · `BLANK` · `TOO_MANY_NODES` · `REFUSED` · `NO_CREDITS` · `SERVER_OFF` · `BUSY` · `SERVER` · `SDK_TOO_OLD` |
| `RebuildUnit` · `LeftOutReason` | `result.units[key]` · `result.left_out[key]` | `KEPT` · `FIXED` · `UNFIXED` · `ADDED` · `NOT_READ` · `CORE_LOST` |
| `EventKind` | `event.kind` | the table above |
| `MapRole` | `reading.map_role` | `CURRENT` · `SPARE` |
| `RobotsState` | `hints.robots` · `check_robots(url).state` | `ALLOWED` · `DISALLOWED` · `UNKNOWN` |
| `PagerKind` | `hints.pager` · `scan.units[].pager` | `NUMBERED` · `NEXT` · `MORE` |
| `UnitKind` | `scan.units[].kind` · `reading.units[].kind` | `LIST` · `RECORD` |

## Errors

A broken page is a verdict, never an exception. Every error is an `olssigo.errors.OlssigoError`, except a wrong
argument (`ValueError` · `TypeError`):

| Error | Raised by | When |
|---|---|---|
| `KeyRejected` | loading · `pages.build()` | a wrong or rotated key — make a new one in the console |
| `ServerUnavailable` | loading | no answer and nothing cached |
| `ServerMismatch` | loading · `pages.build()` | the server does not take the SDK's requests (a server older than this SDK, or `base_url` pointing elsewhere; `err.path`) |
| `RevertRefused` | `page.revert()` | `err.reason`: `not_sdk_map` · `server_off` · `not_found` · `offline` · `no_map` · `sdk_too_old` |
| `UnknownMapVersion` | `Page.from_map()` | the map file is newer than this SDK reads |
| `NoCredits` | — | not enough credits (a rebuild returns it as `skipped`, `no_credits`) |

## What the verdict does not notice

The verdict compares the page with what the scan saw: counts, how full each field is, the shape of its values,
whether a field that differed by row now holds one value, and the text of headers and labels — the same table as the
extension. Breaks that leave all of these as they were read `ok`:

- **A field that was always filled is empty in some rows** (a few new posts in another template): fewer than half
  the rows is not flagged.
- **A rare field disappears where only one or two values were expected** (a badge on 1 of 20 records): fewer than
  three expected values (`field_empty_min_expected`) cannot be told apart from chance.
- **Every link or image becomes the same** (`#`, one icon): the scan does not record that links differed by row.
- **Images left as `data:` placeholders** (lazy loading in plain HTML): a placeholder is a value.
- **Two short text columns swap places** (department ↔ author): both are short text, so the shapes match.
- **A date format changes** (`2026-11-25` → `4 hours ago`): the values are still right; they are stored as the page
  shows them.
- **Rows of the same kind appear next to the list** (a "most read" box with the same row markup in the same
  container): they are counted as records. Fewer than twice the scanned records is not flagged.
- **A whole section disappears from a map that reads the page as one flat list**: the count drops, but less than half.
  A map with one list per section marks that section `stale`.
- **Different content in the same structure after a rebuild**: when a rebuilt map's list keeps the old key, the new
  content goes on under it. `map_adopted` lists the key changes.
- **A block screen and a maintenance or error screen**: both are a small page instead of the map's, so both are
  `blocked`.
- **A block screen of a page drawn by scripts, read without `rendered=True`**: plain HTML is measured against the
  map's raw HTML, which for such a page is a small shell, so the block screen does not look smaller. Pass a browser's
  page (`rendered`).
- **Rows that load when you scroll**: the SDK reads the HTML you give it. Scrolling is part of fetching.

The first three are common on pages that did not change at all (news front pages, lazy images), so they are not
alarms. Each unit carries this read's numbers next to the scan's instead (`unit.fields`), and you set your own
thresholds:

```python
for unit in reading.units:
    for key, f in unit.fields.items():                    # None = the scan did not record it, or nothing was read
        if f["fill_scan"] == 1 and f["fill_now"] is not None and f["fill_now"] < 0.8:
            print(f"{unit.key}.{key}: empty in {1 - f['fill_now']:.0%} of rows")
        if f["placeholder_now"] and f["placeholder_now"] > 0.5:
            print(f"{unit.key}.{key}: mostly placeholders — fetch with a browser?")
```
