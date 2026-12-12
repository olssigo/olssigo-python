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
   in the extension's dashboard), or put it in a group (in the extension or on your account page — both copy the
   group's ID) — your script can then name it.
3. Make an API key in the web console ([API key](https://olssigo.com/account/api-key.html)).

Without any map, `maps(group="default")` is empty and every read is `no_map`. Where to find the IDs, what uses credits and which
extension settings the SDK follows: [Use the SDK](https://olssigo.com/docs/sdk.html).

## Quick start

```python
import requests
from olssigo import Olssigo

olssigo = Olssigo(api_key="olg_...")

for m in olssigo.maps(group="grp_city"):         # a group's pages, with their maps
    html = requests.get(m.url, timeout=30).text  # your code fetches
    page = olssigo.read(html, map=m)             # the SDK reads, with that page's map
    save(page.records())                         # the rows of the units that read — one broken unit costs no others
    if not page.ok:
        print(m.alias or m.page_id, page.verdict, page.reasons)
```

- `maps(group=…)` downloads the maps of one group (a group ID or name from the console, or `"default"`) and keeps them in
  `~/.olssigo`. Called again, it asks the server only every few minutes (the server says how long), and then only for
  what changed.
- `read()` never calls the server and never fetches the page. It reads with what `maps()` loaded.
- A broken page is not an exception. It is `page.verdict`.

## Loading maps

`maps()` loads only what you name — there is no "load everything":

- `maps(group="grp_city")` — a group and its subgroups. `"default"` is the group a page is in until you move it. A
  group name works too (`maps(group="ko-gov")`) when one group alone has it, case aside; names can repeat under
  different groups and can be renamed, so a script that keeps running is better off with the ID.
- `maps(page_ids=["pg_…", "pg_…"])` — some pages, by Page ID. For picking a few maps; for many, put them in a group
  and load the group.

With many maps, split them into groups and load the groups you use. The default group is read by going through your
whole account, so its first load takes long when you have many maps.

A process may load several groups or lists of pages; each read looks among everything loaded so far. Calling `maps()`
again is how you learn what changed in the extension — new scans, rescans, edits, deleted pages and pages moved
between groups — once the interval has passed, with one request for everything loaded.

Reading by address (`read(html, url)` without `map=`) is a convenience: the map is found among the maps loaded. If
several fit that path, none is chosen (`no_map`, with `page.candidates`). A page that was not loaded is `no_map`.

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
- the address alone (`url=`) — for a script with its own address list. The map is found by the address among the
  maps loaded; if several fit that path, none is chosen: the verdict is `no_map` and `page.candidates` lists them.

A name on two pages raises `ValueError` — give each page its own name, or use its Page ID.

| `page.` | |
|---|---|
| `verdict` | `ok` · `degraded` · `stale` · `blocked` · `gone` · `unavailable` · `moved` · `needs_browser` · `no_map` |
| `ok` | `True` for `ok` and `degraded`: the data can be used |
| `records()` | the rows, flat. Only units that read correctly; `records(all_units=True)` for all, `records(list_key=…)` for one list |
| `next_page` | the next page's address, when the map has a pager. Read it with the same map: `olssigo.read(html, page.next_page, map=m, page_no=2)` ([Paging](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#paging)) |
| `signals` | per unit: the scan's numbers next to this read's (row counts, how full each field is) |
| `units` · `verdict_for()` | the same per unit in one place, and the verdict over the units you keep (below, "Keeping what you need") |
| `read_units` | the list keys `read(units=…)` read — `None` when every unit was read (below, "Reading only some units") |
| `reasons` · `reason_kinds` | why, in words for people, and the same as constants for code (`ReasonKind`, one per reason). A whole-page verdict (`gone` · `unavailable` · `moved` · `needs_browser` · `no_map`) has reasons but no `reason_kinds` |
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
error is an `olssigo.errors.OlssigoError`, except a wrong argument: `ValueError` or `TypeError` — `maps()` without
`group=` or `page_ids=`, with a group that does not exist, or with a name more than one group has, is a `ValueError`.

`page.advice` gives the same in code, cheapest first, with the evidence.

| Verdict | Meaning | What to do |
|---|---|---|
| `ok` · `degraded` | the map fits (`degraded`: some fields empty or the count changed a lot) | use the data |
| `stale` | the map no longer fits. An empty list is also `stale`: check `signals[key]["records"]["now"]` | rescan in the extension, or `rebuild()` |
| `needs_browser` | the plain HTML has no records | fetch with a browser, `rendered=True` |
| `blocked` | 403 · 429 · 503, a challenge page, or a page much smaller than the map's (a block, check or sign-in screen) | change how you fetch, see `retry_after` |
| `gone` · `unavailable` | 404 · 410 / 500 · 502 · 504 | remove the page / try later |
| `moved` | redirected away from the map's page | check the address or sign-in |
| `no_map` | no loaded map covers this address, or several do | load its group or page with `maps()`, scan it, or pass `map=` |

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
| `SCAN` · `CHOOSE_MAP` · `UPGRADE` | `no_map` — no loaded map (`SCAN`: load its group or page, or scan it), several (`CHOOSE_MAP`, `data.candidates`), or the map is newer than this SDK reads (`UPGRADE`) |

The full table, with the evidence each row looks at, is in the
[guide](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#what-to-try).

## Keeping what you need, across many pages

The SDK reads what is on in each map; turning a list or a single record on or off is done in the extension. When the
same rule should hold for many pages, choose in your code from the facts the map and the read give — no list keys
written down. This section keeps units after reading them; the next one chooses before.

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
for m in olssigo.maps(group="grp_city"):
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
for m in olssigo.maps(group="grp_city"):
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
[`examples/keep_by_condition.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/keep_by_condition.py) runs both, with the next section.

## Reading only some units

When some units of a page are of no use to you at all — a side list, a promo box — read only the ones you want.
Choose them from `olssigo.schema(m)` before reading, by a rule, and pass them as `units=`:

```python
from olssigo import UnitKind

for m in olssigo.maps(group="grp_city"):
    steady = [u for u in olssigo.schema(m).units                         # no request
              if u.kind == UnitKind.LIST and (u.expected_records or 0) >= 10]
    if not steady:
        continue
    page = olssigo.read(requests.get(m.url, timeout=30).text, map=m, units=steady)
    save(page.records())                             # the chosen units that read (ok · degraded)
    if not page.ok:
        print(m.alias or m.page_id, page.verdict, page.reasons)
```

- The units not chosen are not read: they are not in the verdict, the reasons, the advice, `page.units`, `signals` or
  the rows, so one of them breaking does not make the page `stale`. They are used for one thing only — whether the
  HTML came whole: when the units read find nothing in plain HTML, a record in another unit means the page is
  `stale`, not `needs_browser`, as a read of every unit says.
- `units` takes `SchemaUnit`s, `UnitResult`s or list keys. A single string, or an empty list, is an error
  (`TypeError` · `ValueError`) — there is no read of nothing.
- A key the map does not read raises `ValueError`, naming the key. A unit turned off in the extension is not in
  `schema(m).units` and cannot be chosen.
- **Choose by a rule, not by keys in your code.** Keys belong to one map. `PageOptions("Notices", units=[…])` keeps a
  choice for one page, but if a key in it leaves the map — the unit is turned off in the extension, or a rescan makes
  a new map without it — every `read()` of that page raises `ValueError` until you change it. A rule over
  `schema(m)` picks again from whatever the map has.
- It is not turning units off: the map stays as it is, and nothing is sent. `rebuild()` does not follow it: it sends
  the units that do not read the page, or those you pass to its own `units=`.
- A spare map is used only when it has every unit chosen — nothing else is read in their place.
- `page.read_units` (and `read_units` in the JSON) lists what was read, so a result read later does not take "not
  read" for "not there".

`verdict_for()` and `records(list_key=…)` above narrow a read after it is done, by what this read found (`records_now`,
`fill_now`); `units=` chooses before, by what the scan found.

## When a map breaks

`read()` first tries the page's other extractions (spare maps, for sites that switch layouts). If none fits, the page
is `stale`. A map you rescan in the extension comes in with the next `maps()` (event `map_refreshed`).

You can also rebuild the map from your own browser. A rebuild spends credits like a scan, so a loop that rebuilds
whenever a page reads `stale` can spend a lot without you noticing. This section is what you need to write it safely.

```python
from olssigo import RebuildStatus

result = olssigo.rebuild(tab, map=m)   # a Playwright sync page or a Selenium driver on the page
if result.status == RebuildStatus.READY:
    olssigo.adopt(result)              # checked on your screen; make it the page's map
```

- Turn it on in the console first: **Allow the SDK to rebuild maps** (off by default). While it is off, a rebuild is
  `skipped` with `rescans_off`.
- Only the page's nodes go to Olssigo, never its HTML, with the keys of the units to fix. The rebuilt map is checked
  here, on the screen you captured.
- The SDK never calls `rebuild()` itself. You call it when you want it.

### What a rebuild changes

A rebuild fixes only the units — lists and single records — that do not read the page you captured. The ones that read
it stay exactly as they were. It adds no unit and removes none: a new part of the page is scanned in the extension.
The exception: when no unit reads the page, the map is built anew, and its units may differ from the old ones.
`result.units` says what it did with each (`RebuildUnit`):

| `result.units[key]` | What happened | Next |
|---|---|---|
| `KEPT` | it read the page, and was left as it was | — |
| `REPAIRED` | it did not read the page; the rebuilt one does | read again |
| `UNREPAIRED` | it did not read the page, and the rebuild could not fix it — the map marks it (`unrepaired_at`) | below |

`result.units` is `None` when no unit read the page and the map was built anew. `result.left_out` names the fixes the
check did not use (key → `LeftOutReason`): `NOT_READ`, the fix still does not read the page; `KEYS_LOST`, it drops
field keys and `auto_replace` is `SAME_KEYS`. Those units stay `UNREPAIRED`.

Nothing is sent, and nothing is spent, when:

- every unit reads the page — `skipped`, `not_broken`, even with `force=True`;
- the page is a block screen — `blocked`;
- every unit that does not read was marked by a rebuild within `retry_unrepaired_every`, 30 days by default —
  `already_tried`, with `result.retry_at`.

**What a mark says.** `unrepaired_at` (on `page.units` and `olssigo.schema(m).units`) means a rebuild tried the unit
and could not fix it — not that the part is gone from the page. Three common causes: the part was not on the page then
(an event banner, "no posts today"); it was not drawn on the screen you captured (scroll to it, or wait for it, before
`rebuild()`); its layout changed more than a rebuild can follow (rescan the page in the extension). A mark changes no
verdict: the unit still reads `stale`. A mark is a record of that rebuild, not the unit's state now: when the part
comes back and the unit reads again, the mark stays — the next rebuild of the page, or a rescan in the extension,
clears it. The state now is `unit.verdict`.

### Choosing what to rebuild

`rebuild(tab, map=m, units=[…])` sends the units you choose as they are — even ones that read the page or carry a mark
— and leaves the others as they are. It takes what `read(units=…)` takes. It is the only way to rebuild a unit that
reads the page: `force=True` passes `rebuild_every` and the marks, not `not_broken`. Choosing every unit rebuilds the
whole map. `rebuild_every` still holds, and a block screen is still not sent.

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

Before anything else, `rebuild()` looks for the page's rebuild that is still open — submitted from this or any
machine (`m.last_rebuild.id`), and not yet adopted, declined, failed or expired. It asks for its state once instead of
submitting again, spends nothing, and sets `result.resumed`:

- still running: `pending` again;
- done: the rebuilt map is checked on the page as it is now (a browser is captured only then) and adopted per
  `auto_replace`;
- expired, declined elsewhere, or made for a map the page no longer has: closed, and the call goes on as usual.

So a loop keeps no tickets. With `wait` at `0`, the default, the first run gets `pending`; a later run, on any
machine, gets the result. A rebuilt map stays on the server for three days: a script that runs less often than that
gives `wait`, the seconds to wait in the same call. `force=True` skips this and submits. Code that keeps tickets still
can: `olssigo.rebuild_result(result.ticket, captured=…)`.

### When credits are spent

| | Credits |
|---|---|
| The server accepted the rebuild and the model ran — whatever came of it: `replaced`, `ready` or `rejected` | yes, like a scan |
| The model found none of the units to fix — the map comes back with them marked (`ready` or `replaced`, every unit `KEPT` or `UNREPAIRED`), not `failed` | the failure cost, like a failed scan |
| The server could not rebuild it (`failed`) | the failure cost, like a failed scan |
| `result.resumed` — the call took up the page's open rebuild (above) | no |
| `skipped` — nothing was sent, or the server did not accept it (`result.reason` says why) | no |
| `interval` — the page was rebuilt within `rebuild_every` | no |
| `not_broken` — every unit reads the captured page | no |
| `already_tried` — every unit that does not read was marked within `retry_unrepaired_every` | no |
| `blocked` — the captured page is a block screen | no |
| `map_changed` — the page's map changed on the server since `maps()` (a unit turned off, or a rescan) — call `maps()` again | no |
| `rescans_off` — rebuilding is off in the console | no |
| `no_credits` — not enough credits | no |
| `same_page` — the server rebuilt this same screen lately and it was not adopted | no |
| `status` · `other_page` — the captured page did not answer 200, or is not the map's page | no |
| `too_many_nodes` — the page has more nodes than the model takes | no |
| `no_map` · `sdk_too_old` — no map for the page, or one newer than this SDK reads | no |
| `server` — the server did not answer | no |
| The same rebuild handed back (`result.ticket["deduped"]` — one for the page is under way, or finished a few minutes ago) | no |
| `rebuild_result()` · `adopt()` · `revert()` | no |

### `rebuild_every`

A page is rebuilt at most once per `rebuild_every` — one day by default. Within it, `rebuild()` captures nothing,
sends nothing and spends nothing: it returns `skipped` with `interval`, and `result.retry_at` (a UTC `datetime`) says
from when it goes. If the page has an open rebuild, its state is asked for first (above) — one request, no credits.

It counts from `m.last_rebuild.at`: the last time the server accepted a rebuild of the page, whatever came of it
(adopted, rejected or failed). Because the time is on the server, it holds across machines — another machine sees it
on its next `maps()`, and processes sharing the cache folder see it at once.

```python
from datetime import timedelta

from olssigo import Olssigo, PageOptions

olssigo = Olssigo(api_key="olg_...", rebuild_every=timedelta(days=1), pages=[
    PageOptions("Notices", rebuild_every=timedelta(hours=6)),     # one page more often
])
```

- `rebuild(tab, map=m, force=True)` rebuilds now, past the interval and the marks — for a person who looked at the
  page. It does not rebuild units that read the page; choose those with `units=`.
- `rebuild_every=None` turns it off: then nothing limits how often a page is rebuilt. The server only keeps one rebuild
  per page at a time — it hands back the one under way, or finished a few minutes ago.

**Pages that repeat.** Some pages show a part only at times — an event banner, "no posts today", a list that fills up
in the morning. While the part is missing, the page reads `stale`, and a rebuild cannot fix it: there is nothing to
find. The rebuild marks that unit, and while the mark is younger than `retry_unrepaired_every` (30 days) the page is
not sent again for it. Say a script runs every hour over 1,000 maps and 50 of them are like that: each of the 50 is
rebuilt once, then not again for 30 days — 50 rebuilds a month, where a loop with no interval and no marks would send
up to 50 × 24 = 1,200 a day. The unit still reads `stale` in the hours its part is missing; judge the page by the
others (below), and its rows come back when the part does. With `auto_replace=NEVER` the mark is kept only on a map you adopt.

### A safe loop

Save the rows of the units that read the page, and rebuild when the advice is `RESCAN` — the page is `stale`, not
blocked, gone or in need of a browser:

```python
from olssigo import AdviceKind, Olssigo, RebuildStatus

olssigo = Olssigo(api_key="olg_...")

for m in olssigo.maps(group="grp_city"):
    tab.goto(m.url)
    page = olssigo.read(tab.content(), map=m, rendered=True)
    save(page.records())                            # the units that read (ok · degraded) — one broken unit costs no others
    if page.advice and page.advice[0].kind == AdviceKind.RESCAN:
        result = olssigo.rebuild(tab, map=m)        # an open rebuild is taken up; within rebuild_every: skipped
        if result.status == RebuildStatus.READY:
            olssigo.adopt(result)                   # not adopted, it comes back for three days, then is rebuilt again
        elif result.status == RebuildStatus.REJECTED:
            log(m.page_id, result.reason, result.key_changes)
        if result.left_out:
            log(m.page_id, "left out", result.left_out)   # those units stay stale, and are marked
```

A `pending` result needs nothing: the next run takes it up.

**Reading quietly.** A marked unit keeps the page `stale` while its part is missing. Read every unit, and judge the
page by the units with no mark:

```python
page = olssigo.read(tab.content(), map=m, rendered=True)   # marked units are read too: their rows come back with the part
steady = [u for u in page.units if u.unrepaired_at is None]
verdict = page.verdict_for(steady)                           # no steady unit: `stale` — a page for a person to look at
```

Do not leave marked units out with `read(units=…)`: the mark stays after the part comes back, so their rows would
never come back. `units=` is for units you never use, such as a side list.

**A rebuild that leaves the map as it was.** When credits are spent and the page keeps its map, what happens next:

- `pending`: nothing to keep — the next `rebuild()` of the page takes it up, on any machine, for three days. A script
  that runs less often than that gives `wait`.
- `ready` not adopted, or `rejected` with `keys_changed` · `candidate_changed` · `sdk_too_old`: for three days the next
  `rebuild()` gives the same answer again, with no credits; after that the page is sent, and charged, again once
  `rebuild_every` has passed. Adopt what is `ready`. For `keys_changed`, have a person look and decide; until then
  give the page a long `rebuild_every` in its `PageOptions`.
- `rejected` with `check`, and `failed`, are closed: the next call goes on to `rebuild_every`. The server does not
  rebuild that same screen again for a while (`same_page`).

**Do not write this:**

```python
from olssigo import Olssigo, Verdict

leaky = Olssigo(api_key="olg_...", rebuild_every=None)     # no interval
for m in leaky.maps(group="grp_city"):
    tab.goto(m.url)
    if leaky.read(tab.content(), map=m, rendered=True).verdict == Verdict.STALE:
        leaky.rebuild(tab, map=m, force=True)   # every run, every stale page, past every mark — credits each hour
```

### Adopting

`auto_replace` decides what happens to a rebuilt map that passed the check:

| `auto_replace` | With a rebuild that fixes some units | With a map built anew |
|---|---|---|
| `NEVER` (default) | `ready`: look at `result.key_changes` and `result.units`, then `olssigo.adopt(result)`. A mark is kept only on a map you adopt | `ready`, the same |
| `SAME_KEYS` | adopts, but uses no fix that drops a field key: that unit is left out (`result.left_out`: `KEYS_LOST`), stays `stale` and is marked | adopts when every list, record and field key of the previous map is still there — new keys are fine; else `rejected` (`keys_changed`), the page keeps its map |
| `ALWAYS` | adopts every fix that reads the page | adopts; the key changes are in `result.key_changes` and the event `map_replaced` |

To rebuild a marked unit with another setting, pass `force=True` (or choose the unit with `units=`) along with
`auto_replace=`. `olssigo.revert(m)` undoes a map the SDK rebuilt; maps made in the extension are refused
(`RevertRefused`).

`rebuild()` runs the capture script itself on a Playwright sync page or a Selenium driver (and drivers shaped like
one). With any other browser — async Playwright, Puppeteer, a remote browser — run `capture_script(m)` there, with the
window at `fetch_plan(m).viewport`, and pass what it returns:

```python
async def rebuild_from(tab, m):                                         # async Playwright here; any browser works
    captured = await tab.evaluate(olssigo.capture_script(m))            # no request
    return await asyncio.to_thread(olssigo.rebuild, captured, map=m)    # rebuild sends requests: off the loop
```

Without a browser (requests, Scrapy), rescan the page in the extension instead. The
[guide](https://github.com/olssigo/olssigo-python/blob/main/docs/guide.md#when-a-page-breaks) has every status and
reason, and what to do next.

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
| `wait` | `0` | seconds `rebuild()` waits for the server; `0` returns `pending`, and the next `rebuild()` takes it up |
| `rebuild_every` | one day | how often a page may be rebuilt — `timedelta`, seconds, or `None` for no limit (above) |
| `retry_unrepaired_every` | 30 days | when a unit a rebuild could not fix is sent again — `timedelta`, seconds, or `None` for only with `force=True` (above) |
| `base_url` · `transport` · `timeout` · `thresholds` | | another server (use `https://` — a plain `http://` one logs a warning), your HTTP client, the verdict's thresholds (`Thresholds(...)`) |

`PageOptions` sets the same defaults for one page, plus `url` (where to fetch it), `units` (read only these — above,
"Reading only some units") and `extra` (your own values, returned as `m.options.extra`). A call's argument wins over `PageOptions`, which wins over `Olssigo(...)`. A `PageOptions` that
matches none of the maps loaded is not used; whether it took is in `m.options`.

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
| `maps(group=…)` the first time | that group's list (one request per 300 pages), then its map files, 100 a request |
| `maps(page_ids=…)` the first time | one request per 100 Page IDs, then their map files |
| `maps()` again | none within the interval the server sets; after it, one request for what changed in everything loaded, and only the new map files |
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
| [`keep_by_condition.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/keep_by_condition.py) | one condition for every page (a title, enough rows): chosen from the schema and read alone (`units=`), then kept by this read's numbers; the tables from the schema |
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
