# Reading a page

What a read gives: the rows, the verdict and the problems behind it, what to do when a value is missing, and what the
verdict does not notice. The full tables are at the end.

[README](../README.md) · [all pages](README.md)

```python
reading = page.read(response)                  # a requests · httpx · Scrapy response: body, status, headers, address
reading = page.read(tab)                       # a Playwright sync page or a Selenium driver: the drawn page
reading = page.read(html, url=url, status=200, headers={"Retry-After": "60"}, final_url=url, rendered=False)
```

It sends no request. A page that no longer reads is `reading.verdict`, never an exception. A **unit**, here and in the
other pages, is one part of the page that the map reads: a list, or a single record.

## Rows

Each row is led by `list_key` (the unit), then `_list` (which box — a list can appear once per section), `_list_title` ·
`_list_href` (its header — `_list_title_1` … for more) and `_list_name`, then the map's fields by the names the map
gives them — the names you see in the extension; renaming a field there renames its key. Each value is text, a list of
texts (`many`), a `{"key", "value"}` pair, md text, or `null`.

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
| `needs_browser` | a list that was not in the plain HTML at the scan is not in this HTML either (scripts draw it, or it comes only with cookies), or the page turned into a script page — `try_browser` | fetch with a browser, or with [your cookies](fetching.md#pages-that-need-your-cookies) |
| `blocked` | 403 · 429 · 503, a challenge page, or a page much smaller than the map's — another screen came instead (a block, check, sign-in or maintenance screen) | change how you fetch; wait `retry_after`. A rescan will not help |
| `gone` | 404 · 410 | the page is gone — delete it in the dashboard |
| `unavailable` | 500 · 502 · 504 | try again later (`retry_after`) |
| `moved` | you asked for the page and were sent to another (`final_url` — home page, sign-in). Asking for another address that lands on the page is not moved | check the address or the sign-in |
| `no_map` | this SDK has no map it reads for the page: its file could not be downloaded (`map_not_loaded`), or it is newer than this SDK reads (`map_too_new`) and no spare is older | `pages.refresh()`, or `pip install -U olssigo` |

`gone`, `unavailable` and `moved` are told from the response first; then the verdict table decides, the same as the
extension. A unit's verdict is the worst of its problems; the page's is the worst of its units'. A unit a rebuild
could not fix makes the page `degraded` at worst while another unit reads —
[Units a rebuild could not fix](rebuilding.md#units-a-rebuild-could-not-fix).

## A value is on the page but not in the rows

Look at what the map has for the page. It sends nothing:

```python
for unit in page.scan.units:
    for f in unit.fields:
        print(unit.name, f["key"], f["off"], f["off_by"])
```

| What you see | What it means | What to do |
|---|---|---|
| the field, and `off` is `True` | it was turned off, by hand or by a rule (`off_by`) | turn it on in the dashboard, or for your reads only: `Rules(fields=FieldRules(on=("price",)))` |
| a field under another name, such as `text_3` | the model could not tell what it is | use that name, or rename the field in the dashboard: your rows then have the new name |
| the field, on, but empty in the rows | the value is not in the HTML you passed | look at `reading.verdict` and `reading.problems`; try the page in a browser |
| no such field | it was not on the screen at the scan, or the model missed it | if it was not on the screen, bring it there and scan again. The same screen gives the same map and uses credits again: report it from the extension's side panel instead |

## Problems

Each problem is a `Problem` — compare its `kind`, not its `text` (the text carries numbers and may be worded better
later):

| `Problem.` | |
|---|---|
| `kind` | `ProblemKind` — None for a whole-page verdict's problem (`gone` · `unavailable` · `moved` · `needs_browser` · `no_map`) |
| `area` | `Area` — what it is about: `field` · `label` · `header` · `heading` · `action` · `pager` · `rendering` · `records` · `response` |
| `field` | the field key, for a problem with one field |
| `before` · `now` | the scan's value and this read's, as the table of kinds says; None when unknown |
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

## Everything `page.read()` takes and gives

`page.read(source, *, url=None, page_no=1, units=None, status=None, headers=None, final_url=None, rendered=None)`

- `source` — the HTML (text, or bytes: decoded by BOM, Content-Type, `<meta charset>`, then UTF-8), or what your fetch
  gave: a requests · httpx · Scrapy response (body, status, headers, final address) or a Playwright sync page ·
  Selenium driver (the drawn page — `rendered`). The SDK tells them apart by their shape and imports none of them. The
  keywords give or override those facts.
- `url` — the address you fetched. Default: the page's (from page 2 on, the response's).
- `page_no` — 2 and up for the next pages ([paging](fetching.md#paging)): their record counts are not compared with the scan.
- `units` — read only these units ([rules](rules.md#reading-only-some-lists)).
- `rendered` — the HTML came from a browser, or you know that it is the whole page: its size is compared with the
  map's drawn page, so a block screen that replaced a page drawn by scripts is `blocked` too. With `False` it is
  compared with the raw HTML.

| `reading.` | |
|---|---|
| `verdict` | one word (`Verdict`) — [verdicts](#verdicts) |
| `usable` | `True` for `ok` and `degraded` |
| `rows(*, unit=None, include_broken=False)` | the rows, flat. By default only the units that read (`ok` · `degraded`) — a page `stale` because of one unit still gives the others' rows. `include_broken=True` for every unit's, `unit=` for one |
| `problems` | the problems that made the verdict, as values ([`Problem`](#problems)) — the page's first, then by unit |
| `outside_core` | problems found outside your core — they give no verdict. Empty with no core |
| `needs_rescan` | a unit no rebuild could fix does not read — scan the page again in the extension; `problems` name the unit |
| `unfixed` | the keys of [units a rebuild could not fix](rebuilding.md#units-a-rebuild-could-not-fix) |
| `units` | one `UnitReading` per unit read |
| `try_browser` | a browser may read it — the plain HTML had no records, or a block screen was read from plain HTML. `False` for a page already read from a browser |
| `retry_after` | seconds to wait, when the site said so: a 429, a 503 with `Retry-After`, or `unavailable` |
| `should_rebuild` · `rebuild_skip` · `rebuild()` | [when a map breaks](rebuilding.md) |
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
