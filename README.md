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
2. Open a page you want to read and scan it. Its map is saved to your account. Put it in a group (in the extension or
   on your account page — both copy the group's ID), and give it a name if you like (**Name this page**).
3. Make an API key in the web console ([API key](https://olssigo.com/account/api-key.html)).

Where to find the IDs, what uses credits and which extension settings the SDK follows:
[Use the SDK](https://olssigo.com/docs/sdk.html).

## Quick start

```python
import requests
from olssigo import Olssigo, Rules

olssigo = Olssigo(api_key="olg_...")                         # the connection: your key, where maps are cached
pages = olssigo.group("grp_...", rules=Rules(core=("title", "date")))

for page in pages:                                           # the pages you scanned into the group
    reading = page.read(requests.get(page.url, timeout=30))  # your code fetches; the SDK reads
    save(reading.rows())                                     # only the units that read: safe on any verdict
    if not reading.usable:
        print(page.name or page.id, reading.verdict, [p.text for p in reading.problems])
```

Four things, each with one job:

| | |
|---|---|
| `Olssigo(api_key, …)` | the connection — the key, where maps are cached |
| `Rules(…)` | how a group is read — what matters (`core`), which fields are on, whether a broken map may be rebuilt |
| `olssigo.group(…)` → `PageSet` of `Page` | the pages and their maps. A page gives `url` and `hints` before you fetch |
| `page.read(…)` → `Reading` | the verdict, the rows, the problems, and what to try next |

`page.read()` never calls the server, and the SDK never fetches your pages. A broken page is not an exception: it is `reading.verdict`.

`Olssigo(api_key, cache=…)` — `cache` is where maps are kept (`~/.olssigo` by default, or another folder, or
`MemoryCache()` for nothing on disk). The SDK reads no environment variables: pass the key from wherever you keep
secrets. Every name in this README imports from
`olssigo` (`from olssigo import Verdict, RebuildStatus`), except the errors: `from olssigo.errors import …`.

## Loading pages

```python
pages = olssigo.group("grp_...")            # a group and its subgroups — its ID, or a name only one group has
for page in pages:
    print(page.id, page.name, page.url, page.map_id)
pages.refresh()                              # what changed in the extension — asked once the interval has passed
```

- `olssigo.group("default")` is the group a page is in until you move it. `olssigo.pages(["pg_…", "pg_…"])` loads
  some pages by Page ID.
- The first load downloads the maps and keeps them in `~/.olssigo`. After that, `group()`, `pages()` and `refresh()`
  ask the server only every few minutes (the server says how long), and then only for what changed: new scans,
  rescans, edits, deleted pages, pages moved between groups.
- `pages.find(url)` gives the pages an address is — none, one or several (when two maps share a path). Which one to
  read is your call.
- `Page.from_map(map)` reads with a map file you keep (the JSON, as a `dict`), with no server.
- A `PageSet` is iterated, indexed and `len()`-ed; to look pages up by ID, make your own `{page.id: page}`.

## First maps from code

For a few sites, scan them in the extension: it is easier, and you see what each map holds. For a long list of addresses,
your code can make the maps. First turn on **Allow the SDK to make and rebuild maps** on the console's API key page (off by
default; each map spends credits like a scan).

Start from [`build_from_list.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/build_from_list.py),
the whole script for a txt or csv file. In short, it does this:

```python
from olssigo import BuildReason

urls = ["https://example.com/news", "https://example.com/board?code=notice"]     # your list: a file, a database
pages = olssigo.group("grp_...", rules=Rules(core=("title", "date")))

for url in pages.missing(urls):                          # the addresses with no map, and none being made
    tab.goto(url)                                        # your code opens each one in your browser
    result = pages.build(tab.evaluate(pages.capture_script()), url=url)     # back once the server has taken it
    if result.reason == BuildReason.NO_CREDITS:
        break
for sent in pages.build_status(urls):                    # what became of the ones sent within a day
    print(sent.url, sent.status, sent.credits)
```

- `build()` does not wait for the map. The server makes it, in half a minute or so (in a few minutes when the model has to
  start first), whether your script still runs or not. Run the script again, by hand or every hour: `build_status()` says
  how far it is, and a new map is among the pages loaded.
- To add a site, add a line. An address whose map is there or being made is not opened, and nothing is sent for it. The same
  address in the same group is made once, however many machines send it.
- `result.status` is `pending` (taken) or `skipped` (`result.reason` says why). `build_status()` gives `pending` ·
  `created` · `nothing_found` · `failed`, and the credits spent. What happens to one page is never an exception.
- The server keeps a few of your pages in line at a time. With the line full, `build()` waits for a place.
- An address that does not open is your browser's exception: catch it, or every run stops at that address. Open each one in
  a tab of its own — in Playwright, a tab whose address did not open fails on the next one too.
- Playwright's `evaluate()` has no time limit: a page whose own script never ends holds your loop. `build_from_list.py`
  does all three, with a minute for each page.
- Run the script once the page's list is on the screen. It waits for the page to stop changing, not for a list the page is
  still fetching: with Playwright, `tab.wait_for_load_state("networkidle")` before it.
- `pages.capture_script()` is for `build()` only: besides what a rebuild needs, it asks the site for `robots.txt` and
  scrolls the window to the bottom once and back.
- `check_robots(url)` says whether a site's `robots.txt` disallows an address, before you open it. `build()` does not ask.
- `build()` measures what a scan in the extension measures by default. Two things differ:
  [`page.hints`](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#pagehints).

What each case costs, and every status and reason:
[First maps from code](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#first-maps-from-code).

## Reading

`page.read()` takes what your fetch gave:

```python
reading = page.read(response)                  # a requests · httpx · Scrapy response: body, status, headers, address
reading = page.read(tab)                       # a Playwright sync page or a Selenium driver: the drawn page
reading = page.read(html, url=url, status=200, headers={"Retry-After": "60"}, final_url=url, rendered=False)
```

The keywords (`url` · `status` · `headers` · `final_url` · `rendered` · `page_no` · `units`) work with every form and
override what a response says. The HTML may be text or bytes (bytes are decoded by the page's charset). A browser's
page is read as drawn (`rendered`), so a block screen that replaced a page drawn by scripts is `blocked` too. `url` is
the address you asked for — it defaults to the page's address, so give it for any other (the next pages); `final_url`
is where the fetch ended after redirects (a response says it).

| `reading.` | |
|---|---|
| `verdict` | one word: below |
| `usable` | `True` for `ok` and `degraded`: the data can be used |
| `rows(unit=None, include_broken=False)` | the rows, flat — of the units whose own verdict is `ok` or `degraded`, whatever the page's; `include_broken=True` for every unit's, `unit=` for one |
| `problems` | the problems that gave the verdict — every unit's, in one list — as values (`Problem`: `kind` · `area` · `field` (a field key, or None — `FIELDS_EMPTY` counts several fields, judged over your core) · `before` · `now` (numbers: the scan's and this read's, e.g. the share of records with the field empty; the guide lists them per kind) · `unit` (a unit key) · `text`) |
| `outside_core` | problems found outside your core (`Rules(core=…)`) — not in `problems`, and they give no verdict |
| `units` | one `UnitReading` per unit: `key` · `kind` · `verdict` · `problems` · `records_now` · `records_scan` · `unfixed_since` · `replaces` · `fields` (a dict by field key: `role` · `fill_now` · `fill_scan` …) · `rows()` |
| `try_browser` | a browser may read it: the plain HTML had no records, or the map's lists were not in it |
| `retry_after` | seconds to wait, when the site said so (a 429, a 503 with `Retry-After`, `unavailable`) |
| `should_rebuild` · `rebuild()` | below, "When a map breaks" |
| `next_page` | the next page's address when the map has a pager (None on the last): `page.read(requests.get(reading.next_page), url=reading.next_page, page_no=2)` — pages count from 1 |
| `needs_rescan` | a unit no rebuild could fix does not read: scan the page again in the extension — `problems` name the unit |
| `unfixed` | units a rebuild could not fix (below) |
| `map_role` · `events` · `to_dict()` | `current` or `spare` (which of the page's maps read it) · what happened · JSON |

A row:

```json
{"list_key": "3f9c2a7b1d4e.list_0", "_list": 1, "_list_title": "Notice", "_list_href": null, "_list_name": "Notice",
 "title": "Opening hours change", "date": "2026.11.01", "link": "https://example.com/notice/101"}
```

`list_key` says which unit; the columns starting with `_list` say which box (a list can appear once per section) and
its header; the rest are the map's fields, by their keys — the names you see in the extension, and the keys `core`
and `FieldRules(on=…, off=…)` take (renaming a field in the extension renames its key). Rows carry
no identity: choose your own key — a link column if it is a real address, otherwise columns that do not change.

| Verdict | Meaning | What to do |
|---|---|---|
| `ok` · `degraded` | the map fits (`degraded`: fields went empty, the count changed a lot, or a unit no rebuild could fix does not read) | use the data |
| `stale` | the map no longer fits | rescan it in the extension, or rebuild it (below) |
| `needs_browser` | the HTML does not hold the map's list — scripts draw it, or it comes only with cookies | fetch with a browser (`try_browser`), or with your cookies |
| `blocked` | 403 · 429 · 503, a challenge page, or a page much smaller than the map's | change how you fetch; wait `retry_after` |
| `gone` · `unavailable` | 404 · 410 / 500 · 502 · 504 | remove the page / try later (`retry_after`) |
| `moved` | redirected away from the page | check the address or sign-in |
| `no_map` | this SDK has no map it can read for the page — not downloaded, or newer than it reads | `pages.refresh()`, or upgrade olssigo |

Compare with the constants, not text. Each constant is also its text (`Verdict.STALE == "stale"`), so stored values
compare equally:

| Constant | For | Values |
|---|---|---|
| `Verdict` | `reading.verdict` · `unit.verdict` | `OK` · `DEGRADED` · `STALE` · `NEEDS_BROWSER` · `BLOCKED` · `GONE` · `UNAVAILABLE` · `MOVED` · `NO_MAP` |
| `ProblemKind` · `Area` | `problem.kind` · `problem.area` | e.g. `FIELD_MISS` · `FIELDS_EMPTY` · `NO_RECORDS` · `PAGER_GONE` — every kind is in the guide |
| `RebuildStatus` · `RebuildReason` | `result.status` · `result.reason` · `rebuild_skip.reason` | below |
| `BuildStatus` · `BuildReason` | `result.status` · `result.reason` of `pages.build()` | "First maps from code" |
| `RebuildUnit` · `LeftOutReason` | `result.units[key]` · `result.left_out[key]` | `KEPT` · `FIXED` · `UNFIXED` · `ADDED` · `NOT_READ` · `CORE_LOST` |
| `Adopt` · `SmallImages` | `RebuildRules(adopt=…)` · `FieldRules(small_images=…)` | below |
| `UnitKind` · `EventKind` | `scan.units[].kind` · `event.kind` | `LIST` · `RECORD` · every event in the guide |

Each constant's name is its text in capitals: `RebuildReason.SERVER_OFF == "server_off"`.

## Rules

One `Rules` for a group — a value, so give the same one to several groups.

| `Rules(…)` | Default | |
|---|---|---|
| `core` | `()` | the field keys and areas that matter (below) |
| `fields` | as each map has them | `FieldRules(…)` — which fields are on (below) |
| `rebuild` | `None` — never | `RebuildRules(…)` turns rebuilding on (below) |
| `spares` | on | read with the page's earlier maps when the current one does not fit (sites that switch layouts) |
| `pagination` · `list_headers` | on | read the map's pager · give the list headers — off for one that is wrong |
| `thresholds` | the shared table | the verdict's thresholds (`Thresholds(field_drop=0.7)`) |

### What matters: `core`

Some fields are often empty on a page and that is fine (a status, a view count); others are why you read it. Name the
ones that matter:

```python
from olssigo import Area, Rules

rules = Rules(core=("title", "date", Area.PAGER))     # field keys as the map names them, and areas
```

- Only a core field going empty makes a unit `degraded` (or `stale`). A problem with another field is still found, in
  `reading.outside_core`, and gives no verdict.
- Areas: `Area.LABEL` · `HEADER` · `HEADING` · `ACTION` · `PAGER` · `RENDERING` — a changed label, header, heading or
  button text, a pager that is gone, a page now drawn by scripts. Listed, they count; not listed, they are
  `outside_core`.
- Problems with the records themselves (no list, no records, far fewer, another shape) and with the response always
  count.
- A map with none of the core field keys is read as if there were no core. With no core, everything counts.

### Which fields are on: `FieldRules`

The extension turns fields off by rules (small images, a value the same in every record, button texts, hidden text)
and by hand. `FieldRules` changes that for your reads only — the map on the server stays as it is:

```python
from olssigo import FieldRules, Rules, SmallImages

rules = Rules(fields=FieldRules(small_images=SmallImages.AVATARS, off=("number",), on=("image_2",)))
```

| `FieldRules(…)` | Default | |
|---|---|---|
| `small_images` | the map's | `SmallImages.NONE` (keep every image) · `ICONS` (icon-sized images off) · `AVATARS` (icon- and avatar-sized images off) |
| `constant_fields` | the map's | `True`: fields with one value in every record off · `False`: kept |
| `action_fields` | the map's | `True`: button texts off · `False`: kept |
| `hidden_fields` | the map's | `True`: hidden text off · `False`: kept |
| `on` · `off` | `()` | field keys to turn on or off whatever the rules say |

- The four rules are the extension's, by the same names. `None` (the default) follows the map's rule; a value replaces
  it: it can turn more fields off, or turn a field the map's rule turned off back on.
- `on` · `off` take the field keys of your maps: the names the server gives (`title` · `price` · `date` · `image` ·
  `number` · `text` …, then `image_2` · `text_2` … for the second of a name), or the name you gave a field in the
  extension. `page.scan` lists them (below).
- A key in `on` or `off` that a page's map does not have is simply not there — one `Rules` serves many maps.
- A field the map's owner turned off by hand stays off; turn it on with `on`.
- A field turned back on is in the rows and judged against the scan. A field turned off is in neither.

`page.scan` shows what is on before you read, as your rules turn it, and why a field is off:

```python
for unit in page.scan.units:                       # no request
    for f in unit.fields:
        print(unit.key, f["key"], f["off"], f["off_by"])     # off_by: None · "map" · "rule:small_images" · "fields_off"
```

`off_by` says who turned it off: `None` (it is on), `"map"` (the map's owner, by hand), `"rule:<name>"` (one of the
four rules — the map's, or yours) or `"fields_off"` (your `FieldRules(off=…)`).

### Reading only some units

When a part of a page is of no use to you — a side list, a promo box — read only the units you want. Choose them
from `page.scan` by a rule, not by keys written in your code (a key belongs to one map; a rescan makes new ones):

```python
from olssigo import UnitKind

steady = [u for u in page.scan.units if u.kind == UnitKind.LIST and (u.expected_records or 0) >= 10]
if steady:
    reading = page.read(requests.get(page.url, timeout=30), units=steady)
```

The units not chosen are not read: not in the verdict, the problems or the rows. `units=` takes `page.scan.units`,
`reading.units` or unit keys; a key the map does not read raises `ValueError`.

## When a map breaks

A page reads `stale`: rescan it in the extension (it comes in with the next `refresh()`), or rebuild its map from your
own browser. A rebuild costs credits like a scan, so it is off until your rules turn it on, and runs only when you
call it. The SDK never drives your browser: your code runs the capture script in it and hands the SDK what came back.

```python
from olssigo import Adopt, RebuildRules, Rules

rules = Rules(core=("title", "date"), rebuild=RebuildRules(adopt=Adopt.IF_CORE_KEPT))

for page in olssigo.group("grp_...", rules=rules):
    tab.goto(page.url)
    reading = page.read(tab)                             # a Playwright sync page
    if reading.should_rebuild:                           # rebuilding is on, a unit is broken, not rebuilt lately
        captured = tab.evaluate(page.capture_script())   # your browser runs it; no request to Olssigo
        result = reading.rebuild(captured)
        if result.reading:
            reading = result.reading                     # the captured page, read with the map the page has now
    save(reading.rows())
```

- Two switches, both needed: `RebuildRules` in your rules, and **Allow the SDK to make and rebuild maps** in the console (off
  by default). With only the first, every rebuild is `skipped` with `server_off`.
- `reading.should_rebuild` asks nothing and opens nothing. When it is `False`, `reading.rebuild_skip.reason` says why:
  `off` · `not_broken` · `interval` · `already_tried` · `blocked` · `offline` — the checks made here, before
  anything is sent. `rebuild()` makes the same check first and returns `skipped` without using the capture or
  sending — there is no way to rebuild a page over and over. The server can still turn down a submit: that is
  `skipped` too, with nothing charged, and `result.reason` says why (`server_off` · `no_credits` · `map_changed` —
  the map was edited since it was loaded · `same_page` — this screen was rebuilt lately and not adopted …) — one
  `RebuildReason` for both. A rebuilt map that fails the check is `rejected` (`check` · `core_lost` · …).
- `every` counts from `page.last_rebuild`: this process writes it the moment a rebuild is accepted (so do processes
  sharing the cache folder), and another machine's rebuild arrives with your next load or `refresh()`; within those
  few minutes the server hands a second submit the first one's rebuild, charged once.
- A rebuild left `pending` keeps `should_rebuild` `True` for that page while it reads broken, `every` or not: the
  next `rebuild()` takes it up (for three days) and spends nothing.
- The keys of the units to fix go with the capture. The rebuilt map is checked here, on the screen you captured.

| `RebuildRules(…)` | Default | |
|---|---|---|
| `when` | `(Verdict.STALE,)` | the unit verdicts to rebuild; add `Verdict.DEGRADED` for units whose core fields went empty |
| `adopt` | `Adopt.NEVER` | `NEVER`: `ready` — look, then `result.adopt()`. `ALWAYS`: adopt it. `IF_CORE_KEPT`: `adopted`, using no fix whose unit no longer has a core field key (no core: any field key) — that unit stays as it was, `UNFIXED` (`left_out`: `CORE_LOST`); a map built anew that would lose one is `rejected` (`core_lost`) |
| `every` | one day | a page is rebuilt at most once in this time (a `timedelta` or seconds; `None`: no limit) |
| `retry_unfixed_every` | 30 days | a unit a rebuild could not fix is sent again only after this (`already_tried` until then) |
| `wait_seconds` | `0` | how long `rebuild()` waits; `0` returns `pending`, and the next `rebuild()` of the page — on any machine — takes it up |

**What a rebuild changes.** It fixes only the units that do not read the page you captured; the others stay exactly
as they were. `result.units` says what it did with each: `KEPT`, `FIXED`, or `UNFIXED` — the rebuild could not fix it.
When another unit took an unfixed one's place on the page, the rebuild adds it under a new key: `ADDED`, with
`unit.replaces` naming the old one. `rows()` gives its rows like any other's; code that reads one key by name
(`rows(unit=…)`, `list_key == …`) has to look at the new key.

An unfixed unit is marked (`unit.unfixed_since`, `reading.unfixed`). While it does not read, the page is `degraded`,
not `stale` — the other rows can be used — and `reading.needs_rescan` is `True`, also when an added unit reads in its
place: whether that is the same list is for you to say, with a rescan in the extension. When the old unit reads again,
the page is `ok` again. When no unit reads the page, the map is built anew (`result.units` is `None`).

| `result.` | |
|---|---|
| `status` | `RebuildStatus`: `ADOPTED` · `READY` (adopt it with `result.adopt()`, which returns a new result) · `REJECTED` · `SKIPPED` · `FAILED` · `PENDING` |
| `reason` | why it was rejected or skipped (`RebuildReason`) |
| `reading` | the captured page read with the map the page has after the call — `None` when nothing was captured (a skip, or an open rebuild still running) |
| `charged` · `resumed` | credits were spent by this call · it took up the page's open rebuild |
| `key_changes` · `units` · `left_out` | the keys that change · per unit `KEPT` · `FIXED` · `UNFIXED` · `ADDED` · fixes and added units not used (`NOT_READ`, `CORE_LOST`) |

**When credits are spent.** When the server accepts a rebuild and the model runs, whatever comes of it — like a scan.
Nothing is spent when the call takes up an open rebuild (`resumed`), when it is `skipped` (whatever the reason —
checked here, or turned down by the server), or for `adopt()` and `revert()`. A `failed` rebuild costs what a failed
scan costs. Once a map is adopted, the next `page.read()` uses it —
in this process and every process sharing the cache folder. `page.revert()` undoes a map the SDK rebuilt and returns
the page as it is now; maps made in the extension are refused (`RevertRefused`).

### Capturing the page

`page.capture_script()` is a JavaScript expression (text). Run it in the tab that shows the page, and pass what it
returns — a plain `dict` — to `reading.rebuild()`. Any browser that runs JavaScript works:

| Your browser | `captured =` |
|---|---|
| Playwright (sync) | `tab.evaluate(page.capture_script())` |
| Playwright (async) · Puppeteer (pyppeteer) | `await tab.evaluate(page.capture_script())` — then `await asyncio.to_thread(reading.rebuild, captured)`: a rebuild sends requests |
| Selenium | `driver.execute_script("return " + page.capture_script())` |
| anything else | run the script in the page (it is a promise) and give its result as a `dict` |

- Open the page at `page.hints.viewport` (a `{"width", "height"}` dict) first, so it looks as it did at the scan. The
  script does not resize, scroll or click; captured at another size, the rebuild still goes, with a
  `viewport_mismatch` event.
- What it does in the page: it waits for the page to stop changing (up to 10 seconds), reads each element's tag,
  classes, own text, box, computed style and a few attributes (link, image source, labels), fetches the page's
  address once more without cookies to see what the plain HTML holds, and returns. It leaves nothing behind in the
  page.
- What goes to Olssigo: the nodes it read (each element's tag, classes, own text, box and style — as a scan in the
  extension sends), a skeleton of the plain HTML, and the page's address without its query — never the HTML itself,
  cookies or what is typed in fields. Query parameters that look like secrets (tokens, keys, sessions) are dropped
  from the addresses in the nodes. The page's HTML stays here: the SDK checks the rebuilt map on it.
- Run it only when `reading.should_rebuild` is `True`: `rebuild()` makes the same check and returns `skipped`
  without using what you captured.
- `reading.rebuild()` takes only what the script returned — passing a tab or a driver is a `TypeError`.

Without a browser (requests, Scrapy), rescan the page in the extension instead.

## Before you fetch

A map carries how its page was fetched at the scan. `page.hints` gives them — measured once, in the map maker's
browser, so your address may still be blocked:

```python
hints = page.hints                                 # no request
if hints.browser:                                  # True: a browser · False: plain HTTP will do · None: unknown
    print(hints.viewport, hints.locale, hints.wait_for)
print(hints.delay, hints.robots)                   # seconds between requests (None: none known) · robots.txt then
```

`hints` also has `sign_in`, `antibot`, `proxy` (the one you set for the page), `charset`, `pager`, `grew_on_scroll`
(lists that grew when the scan scrolled — scroll in your browser) and `pages(upto)` (a numbered pager's addresses).
`page.scan` says what reading gives — the units, their fields and columns, the record counts at the scan, where each
unit was on the page — e.g. to make your tables before the first run.

A page that needs a sign-in or other cookies: fetch it with them in your own code and pass what came back —
[Pages that need your cookies](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#pages-that-need-your-cookies).

## Errors

A broken page is a verdict, not an exception. Exceptions are for the connection and wrong arguments:

- `group()` · `pages()` · `refresh()`: `olssigo.errors.KeyRejected` (a wrong or rotated key),
  `ServerUnavailable` (no answer and nothing cached — with a cache, the cached maps and a `cached_maps` event),
  `ServerMismatch` (a server older than this SDK).
- `pages.build()`: `KeyRejected` and `ServerMismatch`; whatever happens to the page is in its result.
- `page.revert()`: `RevertRefused` (`reason`: `not_sdk_map` · `server_off` · `not_found` · `offline`).
- `Page.from_map()` of a map newer than this SDK reads: `UnknownMapVersion`.
- A wrong argument: `ValueError` or `TypeError` — a group that does not exist, a name more than one group has, a
  unit key the map does not read.

All of these live in `olssigo.errors` and are `OlssigoError`s — catch that for every error of the SDK and the service.
`page.read()` and `reading.rebuild()` return; they raise only for wrong arguments.

## Events and logs

What happened during a call is on its result: `reading.events`, `result.events`, `pages.events`. Each event has
`kind` (`EventKind`), `page_id`, `alias` (the page's name), `map_id`, `reasons` and `data`. Every event is also a line
on the `olssigo` logger at its level (`info` · `warning` · `error` — the guide lists them). A page that leaves the list
— its maps deleted in the extension, or moved to a group you did not load — gives `page_removed` once (a warning); a
`Page` you still hold for it reads `no_map`. The SDK sets up no logging:
what shows, and where, is your app's. With none set up, Python prints the warnings to stderr. To choose:

```python
import logging

logging.getLogger("olssigo").setLevel(logging.ERROR)                           # fewer lines
logging.getLogger("olssigo").addHandler(MySlackHandler(level=logging.WARNING))  # alerts
```

## Threads and processes

`page.read()` asks the server nothing and waits on nothing: call it from threads, asyncio or other processes. Only
loading, `missing()`, `build()`, `build_status()` and the rebuild calls send requests. An `Olssigo`, a `PageSet` and a `Page`
may be shared by threads and passed to another process with what they loaded (and the API key — do not pickle them to a file).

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

| | Requests to Olssigo |
|---|---|
| `Olssigo(...)` | none |
| `group()` · `pages()` the first time | the page list (one request per 300 pages), then the map files, 100 a request |
| again, and `refresh()` | none within the interval the server sets; after it, one request for what changed, and the new map files |
| `page.read()` · `hints` · `scan` · `map` · `capture_script()` · `find()` | none |
| `pages.missing()` | none when every address has a map; else one for what was sent within a day, one for what changed, and the new map files. Your addresses are not sent |
| `pages.build()` · `pages.build_status()` | one each |
| `check_robots()` | none — one to the site's `robots.txt`, once a day |
| `reading.rebuild()` · `result.adopt()` · `page.revert()` | their own |

What you read never goes to the server.

## What it does not do

- Fetch pages, sign in, keep cookies, drive a browser, click, scroll or wait. Fetching is yours; the capture script
  runs where your code runs it.
- Get past bot protection, or suggest a way past it.
- Store your data, schedule runs, or make or rebuild a map by itself. Alerts are yours too — through the logger, above.
- Judge a fetch that failed (a timeout, no answer): there is nothing to read — that is your code's to handle.

## Examples

| | |
|---|---|
| [`with_requests.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_requests.py) | a group's pages fetched with requests, read with their maps |
| [`with_playwright.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_playwright.py) | a browser opened as each page's hints say, rebuilding a map that no longer fits |
| [`with_asyncio.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_asyncio.py) | many pages at once with httpx, each site's delay kept |
| [`with_processes.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_processes.py) | fetched pages read in a process pool |
| [`with_scrapy.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_scrapy.py) | a Scrapy spider: start requests from your pages, next pages with the same page |
| [`build_from_list.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/build_from_list.py) | first maps for the addresses of a txt or csv file, with a limit on what one run spends |
| [`fetch_hints.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/fetch_hints.py) | plain HTTP or a browser per page, as its hints say, with each site's delay |
| [`choose_units.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/choose_units.py) | one rule for every page: the units to read chosen from the scan, the tables made first |
| [`events.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/events.py) | events to people (a logging handler) and to your code (`reading.events`) |

## More

Every argument, result field, problem, reason and event, paging, and the cache folder:
[the guide](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md). What changed from 0.4:
[CHANGELOG](https://github.com/olssigo/olssigo-python/blob/main/CHANGELOG.md).

## Support

This repository is a release mirror of the Olssigo SDK. Issues and pull requests are not accepted here. For
questions, bug reports and requests, use [olssigo.com/support](https://olssigo.com/support.html). To report a security
problem, see [SECURITY.md](https://github.com/olssigo/olssigo-python/blob/main/SECURITY.md).

## License

Apache License 2.0. See [LICENSE](https://github.com/olssigo/olssigo-python/blob/main/LICENSE) and [NOTICE](https://github.com/olssigo/olssigo-python/blob/main/NOTICE). Using the Olssigo service (API keys, maps) is
governed by the [Olssigo Terms of Service](https://olssigo.com/terms.html).
