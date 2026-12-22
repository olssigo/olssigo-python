# Changelog

## 0.5.5

- A rebuild that cannot fix a unit may add the one that took its place on the page: `RebuildUnit.ADDED` in
  `result.units`, under a new key, with `unit.replaces` naming the old one. The old unit stays, `UNFIXED`. `rows()`
  gives the new unit's rows with the others'; code that reads a unit by its key has to look at the new key. An added
  unit that does not read the captured page is left out (`left_out`: `NOT_READ`).
- **A page can now be `degraded` where it was `ok`.** A unit no rebuild could fix was left out of the page's verdict;
  now the page is `degraded` while that unit does not read, and `ok` again when it does. `usable` and the rows are the
  same.
- `reading.needs_rescan`: such a unit does not read — also when an added one reads in its place. Scan the page again in
  the extension; `problems` name the unit. A unit without your core fields (`Rules(core=…)`), where another unit has
  one, does not count.
- Which of a page's maps reads it (the current one or a spare) is chosen as before.

## 0.5.4

- A new event, `page_removed` (`EventKind.PAGE_REMOVED`, a warning): loading took a page off the list — its maps were
  deleted (`data.reason` `deleted`), or it moved to a group you did not load (`left_group`). It comes once, on the
  load that saw the page go, with the page's last `map_id`, `page_id`, `alias` and `data.page_key` (and `data.url`).
  A first load and a load from the cache give none. Before, such a page left the list without a word.
- A `Page` you still hold after its page left the list reads `no_map`, as before.

## 0.5.3

- A field selector may pin its place from both ends: `:nth-last-child(m)` after `:nth-child(n)`
  (`li:nth-child(1):nth-last-child(2) > span`). Such a field reads only in records that still have as many sibling
  lines as at the scan; a record with a line more or fewer gives `None` for it, never the value of a neighbouring
  line. Earlier versions cannot read these selectors — the server asks them to upgrade.
- The capture script reports each element's sibling count, so a rebuilt map can carry such fields.

## 0.5.2

- Lists that mix rows of different builds — pinned notices among numbered posts, rows with and without an attachment
  icon — no longer read as broken when the mix changes:
  - `structure changed` is gone (`ProblemKind.STRUCTURE_CHANGED` too). The rows' build alone says nothing a field
    check would not; a field that reads the wrong thing is still caught by its own checks.
  - `field K shape changed` needs every value to look different from the scan, not the middle value — a number column
    with more "Notice" rows than numbers still reads numbers.
  - `field K same in all rows` does not count when the values still look as at the scan — every post of the day can
    share a date or a department.
  - `more records A -> B` needs no record to be built as at the scan.
- A rebuild `rejected` for `core_lost` is declined and closed, as one rejected by the check — the next `rebuild()`
  no longer takes it up to reject it again.
- A `ready` rebuild (`Adopt.NEVER`) is taken up again only `RebuildRules.every` after it was first answered (at once
  with `every=None`, or when your rules now adopt) — reads in between show `rebuild_skip` `interval`.
- A browser address that is not a web address (`about:blank`, `chrome-error://…`) as `final_url` is unknown, not
  `moved`.

## 0.5.1

- Log lines no longer start with `olssigo:` — the logger's name (`olssigo`) already says it, so a format with
  `%(name)s` showed it twice (`olssigo: olssigo: map_adopted …`). A line is now `map_adopted <page>: …`.

## 0.5.0

The SDK is four parts now, each with one job: the connection (`Olssigo`), your rules (`Rules`), the pages
(`olssigo.group()` → `PageSet` of `Page`) and what a read gave (`page.read()` → `Reading`). Rebuilding is off until
your rules turn it on, and runs only when you call it. Code written for 0.4 fails with a message that names the new
place: an old argument is a `TypeError`, an old method an `AttributeError`, an old name an `ImportError`.

### New

- `Rules` — how a group is read, given to `olssigo.group(id, rules=…)` or `olssigo.pages([…], rules=…)`.
- `Rules(core=…)` — the field keys and areas (`Area`) that matter. Only those make a unit `degraded` or `stale`; the
  rest is given apart in `reading.outside_core`. Problems with the records and the response always count.
- `Rules(fields=FieldRules(small_images=…, constant_fields=…, action_fields=…, hidden_fields=…, on=…, off=…))` —
  turn fields on and off for your reads, by the extension's rules (`SmallImages` is the value of `small_images`) or by
  key. `page.scan` shows what is off and why
  (`off_by`).
- `Problem` — each problem as a value: `kind` (`ProblemKind`), `area`, `field`, `before`, `now`, `unit`, `text`.
- `RebuildRules(when=, adopt=, every=, retry_unfixed_every=, wait_seconds=)` and `reading.should_rebuild` ·
  `reading.rebuild_skip` — whether a rebuild would go, asked before anything is captured or sent.
- `RebuildResult.reading` (the captured page read with the page's map after the call) and `charged`.
- A unit a rebuild could not fix is left out of the page's verdict (`reading.unfixed`).
- `page.read()` takes a requests · httpx · Scrapy response, a Playwright sync page or a Selenium driver as it is.
- The SDK no longer drives a browser: `reading.rebuild(captured)` takes what `page.capture_script()` returned, run by
  your code in any browser (`tab.evaluate(page.capture_script())`). The script leaves nothing behind in the page and
  does not resize it (`viewport_mismatch` says when the size differs).
- `pages.find(url)` gives every page an address is; `Page.from_map(map)` reads with a map file and no server.

### Moved and renamed

| 0.4 | 0.5 |
|---|---|
| `Olssigo(spares=, pagination=, list_headers=, thresholds=)` | `Rules(…)` |
| `Olssigo(auto_replace=, wait=, rebuild_every=, retry_unrepaired_every=)` | `Rules(rebuild=RebuildRules(adopt=, wait_seconds=, every=, retry_unfixed_every=))` |
| `Olssigo(pages=[PageOptions(…)])` | one `Rules` per group; another address: fetch it and pass it to `page.read()`; some units: `page.read(units=…)` |
| `olssigo.maps(group=…)` · `maps(page_ids=…)` → `MapList` of `MapLine` | `olssigo.group(…)` · `olssigo.pages([…])` → `PageSet` of `Page` |
| `maps()` again, for what changed | `pages.refresh()` |
| `olssigo.read(html, url)` finding the map by the address · `page.candidates` | `pages.find(url)` |
| `olssigo.read(html, map=m)` → `Page` | `page.read(html)` → `Reading` |
| `olssigo.read(html, map=dict)` | `Page.from_map(dict).read(html)` |
| `olssigo.fetch_plan(m)` · `FetchPlan.mode` · `FetchMode` | `page.hints` · `FetchHints.browser` (`True` · `False` · `None`) |
| `olssigo.schema(m)` · `Schema` · `SchemaUnit` | `page.scan` · `ScanFacts` · `ScanUnit` |
| `olssigo.map(m)` | `page.map` |
| `m.alias` · `m.page_id` | `page.name` · `page.id` |
| `page.ok` | `reading.usable` |
| `page.records(list_key=, all_units=)` · `UnitResult` · `unit.list_key` | `reading.rows(unit=, include_broken=)` · `UnitReading` · `unit.key` (the rows' `list_key` column stays) |
| `page.reasons` · `page.reason_kinds` · `ReasonKind` | `reading.problems` (`Problem`) · `ProblemKind` |
| `page.advice` · `Advice` · `AdviceKind` | `reading.try_browser` · `reading.retry_after` · `reading.should_rebuild` |
| `olssigo.rebuild(tab, map=m, …)` | `reading.rebuild(tab.evaluate(page.capture_script()), units=, force=)` |
| `olssigo.adopt(result)` · `olssigo.revert(m)` · `olssigo.capture_script(m)` | `result.adopt()` · `page.revert()` · `page.capture_script()` |
| `AutoReplace.NEVER` · `ALWAYS` · `SAME_KEYS` | `Adopt.NEVER` · `ALWAYS` · `IF_CORE_KEPT` (the core field keys — no core: every field key) |
| `RebuildStatus.REPLACED` | `RebuildStatus.ADOPTED` |
| `RebuildReason.RESCANS_OFF` · `KEYS_CHANGED` | `SERVER_OFF` · `CORE_LOST` (new: `OFF` · `OFFLINE`) |
| `RebuildUnit.REPAIRED` · `UNREPAIRED` · `LeftOutReason.KEYS_LOST` | `FIXED` · `UNFIXED` · `CORE_LOST` |
| `unit.unrepaired_at` | `unit.unfixed_since` |
| events `rescan_*` · `map_replaced` | `rebuild_*` · `map_adopted` |
| `Olssigo(log_level=…)` · `LogLevel` | your logging: `logging.getLogger("olssigo").setLevel(…)` — the SDK adds no handler |

### Gone

- `raise_on` and the read exceptions (`MapStale`, `NeedsBrowser`, `PageBlocked`, `PageGone`, `PageUnavailable`,
  `PageMoved`, `NoMap`, `ReadError`) — a verdict is never raised; check `reading.verdict`.
- The verdict events (`degraded`, `stale`, `blocked`, `gone`, `unavailable`, `moved`, `needs_browser`) — the verdict
  says it.
- `page.verdict_for()` — choose the units before reading (`page.read(units=…)`); units a rebuild could not fix are
  left out of the verdict already.
- `page.signals` — `reading.units[].fields` and `records_now` · `records_scan` hold the same numbers.
- `olssigo.spare_maps()`, `olssigo.options()`, `olssigo.rebuild_result()` and tickets — the next `reading.rebuild()`
  takes up an open rebuild, on any machine.
