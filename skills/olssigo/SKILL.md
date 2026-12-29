---
name: olssigo
description: Write, fix and explain Python code that uses the olssigo SDK, which reads differently built web pages (notices, news, jobs, products) into rows with one loop and a map per page. Use when code imports olssigo, when the user mentions Olssigo, its maps, an olg_ key or a grp_ group, or when a page reads stale, needs_browser, blocked or no_map.
license: Apache-2.0
---

# Olssigo SDK

A **map** is a small JSON file for one page, kept in the user's Olssigo account: a hint for reading that page — where its
lists are and which fields a record has. The user's code fetches a page, and the SDK reads it with its map. What differs
from site to site is in the maps, so the code has no part for any one site.

This is written for olssigo 0.6. If the installed version (`olssigo.__version__`) is older, suggest upgrading first.

## The loop

```python
import os

import requests
from olssigo import Olssigo, Rules

olssigo = Olssigo(api_key=os.environ["OLSSIGO_API_KEY"])     # the SDK reads no environment variable by itself
pages = olssigo.group("grp_...", rules=Rules(core=("title", "date")))

for page in pages:
    reading = page.read(requests.get(page.url, timeout=30))
    save(reading.rows())                                     # save() is the user's own
    if not reading.usable:
        print(page.name or page.id, reading.verdict, [p.text for p in reading.problems])
```

Fit these lines into the code the user has. Their fetching, retries, delays, schedule and storage stay as they are.

## Get these right

- **No selectors or parsers for a page that has a map.** A new site is a new map in the group, and the loop stays the same.
- **The SDK never fetches the user's pages.** Pass what the fetch gave: a requests, httpx or Scrapy response, a Playwright
  *sync* page or a Selenium driver. Text alone loses the status and the final address. From async Playwright, pass
  `page.read(await tab.content(), url=tab.url, rendered=True)`.
- **Do not guess field names.** They come from the maps. Look before you choose `core` or make a table:

  ```python
  for page in pages:
      for unit in page.scan.units:                           # sends nothing
          print(page.name or page.id, unit.key, unit.expected_records, [f["key"] for f in unit.fields if not f["off"]])
  ```

- **A value is on the page but not in the rows**: look at `page.scan` first. The field may be off (`f["off"]`), or be there
  under a name such as `text_3`. [What to check][missing].
- **`core` is the fields the user cannot do without**, two or three of them. Once it is set, another field that goes empty
  gives no verdict; it is in `reading.outside_core`.
- **A page that no longer reads is a verdict, not an exception.** `reading.rows()` has only what still reads, so save it
  whatever the verdict.
- **Compare with the constants**, `reading.verdict == Verdict.STALE`, not with text you typed.
- **A row has no ID.** Choose what makes two rows the same: `link` when it is a real address, else fields that do not
  change. `list_key` and the `_list…` columns only say which list the row is from.
- **Loop over the pages, not over a list of addresses.** To go from an address of the user's to its page, use
  `pages.find(url)`. When no page fits the address's query it gives every page on that path, so compare `page.url` too.
- **Do not make names up.** `Olssigo` has `group()` and `pages()`; before 0.5 it had others (`maps()`, `read()`), so older
  examples do not run. If a name is not here, look in the docs below or in the installed package.

## What a verdict asks for

| `reading.verdict` | Do |
|---|---|
| `ok` · `degraded` | use the rows; for `degraded`, show the user `reading.problems` |
| `stale` | the site changed: the user scans the page again in the extension, or the code rebuilds the map |
| `needs_browser` | fetch this page with a browser, or with the user's own cookies |
| `blocked` | tell the user, and wait `reading.retry_after` seconds when it is set |
| `gone` · `unavailable` · `moved` | take the page off · try later · check the address or the sign-in |
| `no_map` | `pages.refresh()`, or upgrade olssigo |

`page.hints.browser` says before the fetch whether a page needs a browser, and `page.hints.delay` how many seconds to leave
between requests to its site.

## Ask the user first

- **Making and rebuilding maps spends the user's credits**: `pages.build()` and `reading.rebuild()`. Reading spends none.
  Write the code when it is asked for. Before you run it, say how many addresses `pages.missing(urls)` gives, and wait for
  a yes. Keep a limit on one run in the code.
- **`force=True` passes the once-a-day guard.** Leave it out, unless the user asks for it.
- **`result.adopt()` and `page.revert()` change which map the account uses.** So does `RebuildRules(adopt=…)` with anything
  but `Adopt.NEVER`, the default. Say so when you choose it.
- **Some steps only the user can do**: scan a page in the browser extension, make an API key, and turn on **Allow the SDK to
  make and rebuild maps** on their account's API key page at olssigo.com. Tell them which one is
  needed.
- **The API key is a secret.** Read it from the environment or a secret store. Do not write it into code, print it or
  commit it.

## Maps for a list of addresses

For a few pages, suggest scanning them in the extension: it is easier, and the user sees what each map holds. For many:

```python
from olssigo import BuildReason, BuildStatus, RobotsState, check_robots

MAX_NEW = 5                                                  # what one run may spend: the user decides
sent = 0
for url in pages.missing(urls):                              # no map yet, and none being made
    if sent == MAX_NEW:                                      # counted, not a cut list: some addresses never open
        break
    if check_robots(url).state == RobotsState.DISALLOWED:
        continue
    tab.goto(url)                                            # the user's browser, here Playwright's sync page
    tab.wait_for_load_state("networkidle")                   # the list has to be on the screen
    result = pages.build(tab.evaluate(pages.capture_script()), url=url)
    sent += result.status == BuildStatus.PENDING
    if result.reason in (BuildReason.NO_CREDITS, BuildReason.SERVER_OFF):
        break                                                # holds for every address
for made in pages.build_status(urls):                        # what became of the ones sent within a day
    print(made.url, made.status, made.credits)
```

- `build()` does not wait for the map, and the script need not either. Run it again later: `missing()` leaves out what was
  sent, and the new maps are among the pages loaded.
- A page where nothing is found still uses some credits, and after a day its address is sent again: tell the user to take it
  off the list.
- Catch the browser's error for an address that does not open, and go on with the next one in a new tab.
- `evaluate()` has no time limit, and a page whose own script never ends holds it. With Playwright's asyncio API,
  `await asyncio.wait_for(tab.evaluate(script), 60)` ends the wait.

[build_from_list.py][list] does all of this for a txt or csv file: start from it for a real job.

## Rebuilding a map

```python
from olssigo import Adopt, RebuildRules

rules = Rules(core=("title", "date"), rebuild=RebuildRules(adopt=Adopt.IF_CORE_KEPT))     # used only if it keeps core
for page in olssigo.group("grp_...", rules=rules):
    tab.goto(page.url)
    tab.wait_for_load_state("networkidle")                   # the list has to be on the screen
    reading = page.read(tab)
    if reading.should_rebuild:                               # broken, and not rebuilt within a day
        result = reading.rebuild(tab.evaluate(page.capture_script()))
        print(page.name or page.id, "rebuild", result.status, result.reason or "")
        if result.reading:
            reading = result.reading                         # the same screen, read again
    save(reading.rows())
```

The first call usually gives `pending`: this run has the rows of the lists that still read, and the next run takes the
finished rebuild up, at no further cost, with the rows of the broken one. `RebuildRules(wait_seconds=…)` waits in this run.

## Leave out

- Ways around bot protection, CAPTCHAs or a site's block. The SDK has none, and `blocked` is something to report.
- A wrapper that hides verdicts, or a loop that rebuilds until a page reads.

## Details

Read the page you need. [By task][docs] · [loading, cache, threads][loading] · [fetching, next pages, cookies][fetching] ·
[readings, problems][reading] · [rules][rules] · [first maps][first] · [rebuilding][rebuilding] ·
[constants, events, errors][reference]. What changed: [changelog][changes].

[list]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/examples/build_from_list.py
[docs]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/docs/README.md
[missing]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/docs/reading.md#a-value-is-on-the-page-but-not-in-the-rows
[loading]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/docs/loading.md
[fetching]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/docs/fetching.md
[reading]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/docs/reading.md
[rules]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/docs/rules.md
[first]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/docs/first-maps.md
[rebuilding]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/docs/rebuilding.md
[reference]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/docs/reference.md
[changes]: https://raw.githubusercontent.com/olssigo/olssigo-python/main/CHANGELOG.md
