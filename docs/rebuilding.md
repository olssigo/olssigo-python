# When a map breaks

What a read tries by itself, how your code rebuilds a map, and what each result means and costs.

[README](../README.md) · [all pages](README.md)

A **unit** is one part of the page that the map reads: a list, or a single record.

`page.read()` does the first steps itself:

1. The current map reads the page — done (`reading.map_role` is `current`).
2. It is `stale`: the same HTML is read with the page's **spare maps** — its earlier extractions, for sites that
   switch layouts (A/B). The newest one that reads `ok` is used (event `spare_used`, `map_role: "spare"`), and tried
   first next time. `Rules(spares=False)` skips this.
3. None fits: `stale`. Rescan the page in the extension (the new map comes in with the next `refresh()`, event
   `map_refreshed`) — or rebuild the map from your own browser.

```python
from olssigo import Adopt, RebuildRules, Rules

rules = Rules(core=("title", "date"), rebuild=RebuildRules(adopt=Adopt.IF_CORE_KEPT))

for page in olssigo.group("grp_...", rules=rules):
    tab.goto(page.url)
    tab.wait_for_load_state("networkidle")               # the list has to be on the screen
    reading = page.read(tab)                             # a Playwright sync page
    if reading.should_rebuild:                           # rebuilding is on, a unit is broken, not rebuilt lately
        captured = tab.evaluate(page.capture_script())   # your browser runs it; no request to Olssigo
        result = reading.rebuild(captured)
        if result.reading:
            reading = result.reading                     # the captured page, read with the map the page has now
    save(reading.rows())
```

A rebuild costs credits like a scan, so it is off until your rules turn it on, and runs only when you call it. The SDK
never drives your browser: your code runs the capture script in it and hands over what came back.

**When the rows come.** The first `rebuild()` of a page gives `pending`: the lists that still read give their rows in
this run, the broken one in the next, which takes the finished rebuild up. To wait for it in this run, set
`wait_seconds`: a rebuild takes half a minute or so, and a few minutes when the model has to start first.

## Turning rebuilding on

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

| `RebuildRules(…)` | Default | |
|---|---|---|
| `when` | `(Verdict.STALE,)` | the unit verdicts to rebuild; add `Verdict.DEGRADED` for units whose core fields went empty |
| `adopt` | `Adopt.NEVER` | `NEVER`: `ready` — look, then `result.adopt()`. `ALWAYS`: adopt it. `IF_CORE_KEPT`: `adopted`, using no fix whose unit no longer has a core field key (no core: any field key) — that unit stays as it was, `UNFIXED` (`left_out`: `CORE_LOST`); a map built anew that would lose one is `rejected` (`core_lost`) |
| `every` | one day | a page is rebuilt at most once in this time (a `timedelta` or seconds; `None`: no limit) |
| `retry_unfixed_every` | 30 days | a unit a rebuild could not fix is sent again only after this (`already_tried` until then) |
| `wait_seconds` | `0` | how long `rebuild()` waits; `0` returns `pending`, and the next `rebuild()` of the page — on any machine — takes it up |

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

## Capturing the page

`page.capture_script()` is a JavaScript expression (text). Run it in the tab that shows the page, and pass what it
returns — a plain `dict` — to `reading.rebuild()`. Any browser that runs JavaScript works:

| Your browser | `captured =` |
|---|---|
| Playwright (sync) | `tab.evaluate(page.capture_script())` |
| Playwright (async) · Puppeteer (pyppeteer) | `await tab.evaluate(page.capture_script())` — then `await asyncio.to_thread(reading.rebuild, captured)`: a rebuild sends requests |
| Selenium | `driver.execute_script("return " + page.capture_script())` |
| anything else | run the script in the page (it is a promise) and give its result as a `dict` |

- Open the page at `page.hints.viewport` (a `{"width", "height"}` dict) and `locale` first, so it looks as it did at the
  scan. The script does not resize, scroll or click; captured at another size, the rebuild still goes, with a
  `viewport_mismatch` event.
- What it does in the page: it waits for the page to stop changing (up to 10 seconds), reads each element's tag,
  classes, own text, box, computed style and a few attributes (link, image source, labels), fetches the page's
  address once more without cookies to see what the plain HTML holds, and returns. It leaves nothing behind in the
  page.
- What goes to Olssigo: the nodes it read (each element's tag, classes, own text, box and style — as a scan in the
  extension sends), a skeleton of the plain HTML, and the page's address without its query — never the HTML itself,
  cookies or what is typed in fields. Query parameters that look like secrets (tokens, keys, sessions) are dropped
  from the addresses in the nodes. The page's HTML stays here: the SDK checks the rebuilt map on it.
- `reading.rebuild()` takes only what the script returned — passing a tab or a driver is a `TypeError`.

Without a browser (requests, Scrapy), rescan the page in the extension instead.

## `reading.rebuild()`

`reading.rebuild(captured, *, units=None, force=False)`:

- `captured` is what [`page.capture_script()`](#capturing-the-page) returned. Anything but that `dict` is a `TypeError`;
  `None` (the script gave back nothing) is a `ValueError`.
- It makes the same check first. Nothing to send: `skipped`, without using the capture or sending — so capture only
  when `should_rebuild` is `True`.
- It reads the captured page with the current map and sends the keys of the units whose verdict is in `when` — none
  (the browser's page reads): `skipped` with `not_broken`.
- `units=` sends the units you choose as they are — even ones that read, or that a rebuild could not fix — and leaves
  the others as they are. It takes what `read(units=…)` takes. It is the only way to rebuild a unit that reads.
- `force=True` passes `every` and `retry_unfixed_every` (not `not_broken`, not a block screen, not the console's
  switch) — for a person who looked at the page.

## The result

| `RebuildResult.` | |
|---|---|
| `status` | `RebuildStatus` — the next table |
| `reason` | `RebuildReason` — why it was rejected or skipped |
| `id` | the rebuild's id (`page.last_rebuild.id` while it is open) |
| `reading` | the captured page read with the map the page has after the call — the new map once adopted. None when nothing was captured |
| `charged` | this call spent credits |
| `resumed` | it took up the page's open rebuild |
| `key_changes` | which list and field keys carry over to the rebuilt map. Code that looks at a key (`rows(unit=…)`, `list_key == …`) has to look at the new one |
| `units` · `left_out` | per unit `KEPT` · `FIXED` · `UNFIXED` · `ADDED` (None for a map built anew) · fixes and added units the check did not use: `NOT_READ` · `CORE_LOST` |
| `map_id` · `previous_map_id` · `page_id` · `retry_at` · `events` | |
| `adopt()` | makes a `ready` rebuild the page's map → a new result, `adopted` |
| `to_dict()` · `to_json()` | JSON |

| `status` · `reason` | What happened | Credits | Next |
|---|---|---|---|
| `adopted` | the rebuilt map passed the check and is the page's map now | spent | `result.reading` is read with it |
| `ready` | it passed the check and was not adopted (`Adopt.NEVER`) | spent | look at `result.units` and `result.key_changes`, then `result.adopt()`. If you leave it, `rebuild()` takes it up again once `every` has passed (at once with `every=None`, or if your rules now adopt), with no credits |
| `rejected` · `check` | it does not read the screen you captured | spent | rescan in the extension — the server will not rebuild this same screen for a while |
| `rejected` · `core_lost` | `Adopt.IF_CORE_KEPT`, and a core field key (no core: any field key), a list or a record would be lost — the page keeps its map, the rebuild is declined | spent | `result.key_changes` says which; a person decides — rescan in the extension. The server will not rebuild this same screen for a while |
| `rejected` · `candidate_changed` | the map was edited in the extension between the check and the adopt, twice | spent | rebuild again later |
| `rejected` · `sdk_too_old` | the rebuilt map is newer than this SDK reads — left on the server | spent | `pip install -U olssigo` |
| `failed` | the service could not rebuild it, or it was done and left for three days | none when the service failed · spent when it was left | rescan in the extension |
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

A rebuild of the page under way, or finished a few minutes ago, is handed back instead of a new one — no second charge
(`charged` is `False`). A rebuild where the model found none of the units to fix is not `failed`: the map comes back
with those units `UNFIXED`, and it uses what a scan that finds nothing uses. `adopt()` and `revert()` spend nothing.

## What a rebuild changes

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

## Units a rebuild could not fix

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

## The open rebuild and `every`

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
