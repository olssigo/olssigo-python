# olssigo

**Read many different websites with one loop.**

Every site builds its pages its own way, so a scraper usually grows one parser per site. With Olssigo, what differs from
site to site is not in your code. It is in a **map**: a small JSON file for each page, a hint for reading it — where its
records are, which fields they have, and how the page looked when the map was made.

It reads **records**: many of a kind in a list, such as notices, news, job posts and products, or one that stands on its
own, such as a lead story. The HTML can be entirely different from page to page.

- **Add a page by making its map.** The loop that reads it stays the same.
- **Rows come out in one structure.** Fields have names such as `title`, `date`, `link` and `price`.
- **Every read gives a verdict.** When a site changes and its map no longer fits, `reading.verdict` says `stale`, and your
  code can have the map rebuilt.

The SDK runs inside your code. You fetch the pages, with your own proxies, cookies and schedule; it reads what you fetched,
on your machine.

> Alpha. The result format may change before 1.0.

Looking for one thing? [What do you want to do?](https://github.com/olssigo/olssigo-python/blob/main/docs/README.md)

## What a map looks like

Olssigo's own model finds the records of a page as the browser draws it, in lists or on their own, with their fields, and
saves where they are. Shortened:

```json
{
  "page": {"url": "https://example.com/notice"},
  "extract": {"lists": [{
    "list_selector": "div.board",
    "sets": [{
      "record_selector": "tbody > tr",
      "fields": [
        {"key": "title", "selector": "td.subject > a"},
        {"key": "date", "selector": "td:nth-child(4)"},
        {"key": "link", "selector": "td.subject > a", "attr": "href"}
      ]
    }]
  }]}
}
```

A map holds places, not the page's data. A model makes it, so it can be wrong or incomplete: compare your first rows
with the page. How often it is right was measured for [Hana 1.1](https://olssigo.com/blog/hana-1-1-benchmark.html); the
model in service may be newer.

## Before you start

**1. An account and an API key.** Sign in with a Google account on your [account
page](https://olssigo.com/account/index.html); the first sign-in creates the account. Make a key (`olg_…`) on its [API
key](https://olssigo.com/account/api-key.html) page. It is shown once. It is a secret: in your own code, read it from the
environment.

**2. The SDK.** Python 3.10+, one dependency (selectolax, an HTML5 parser):

```
pip install olssigo
```

It does not fetch pages. Fetch with what you already use: requests, httpx, Scrapy, a browser. The examples here use
requests, and Playwright for pages that need a browser; install either only if you need it.

**3. A map of each page you want to read.** There are two ways to make one:

- **With the browser extension.** Easier for a few pages, and you see what each map holds. [Install
  it](https://olssigo.com/docs/getting-started.html) (Chrome 140 or later), open a page and scan it. Put the page in a group
  in the extension's dashboard, and take the group's ID (`grp_…`) with **Copy group ID** in the group's **⋯** menu.
- **Without the extension.** Your code sends each page from your own browser: [Maps from code](https://github.com/olssigo/olssigo-python#maps-from-code). The maps go
  into the group `"default"`, which every account has.

**What it costs.** Reading uses no credits, however often you read. Making a map does: a scan, a map made from code, a
rebuild. Every account gets credits each week. [Credits](https://olssigo.com/docs/plans.html) says how many, and what a scan
uses.

## Quick start

```python
import requests
from olssigo import Olssigo, Rules

olssigo = Olssigo(api_key="olg_...")
# a group's ID, or "default" · core: the fields your code needs
pages = olssigo.group("grp_...", rules=Rules(core=("title", "date")))

for page in pages:                                           # every page in the group
    reading = page.read(requests.get(page.url, timeout=30))  # you fetch, the SDK reads
    save(reading.rows())                                     # save() is yours: a database, a file
    if not reading.usable:
        print(page.name or page.id, reading.verdict, [p.text for p in reading.problems])
```

`reading.rows()` gives plain dicts:

```json
{"list_key": "3f9c2a7b1d4e.list_0", "_list": 1,
 "_list_title": "Notice", "_list_href": null, "_list_name": "Notice",
 "title": "Opening hours change", "date": "2026.11.01", "link": "https://example.com/notice/101"}
```

`list_key` and the columns starting with `_list` say which list the row is from; a record on its own has a `list_key`
too. The rest are the map's fields. A field is named by what it is where the model can tell, and else `text`, `text_2`
and so on; rename it in the dashboard, and your rows have the new name.

A row has no ID of its own: make one from values that do not change, such as the title and the link.

A value is on the page but not in the rows? See [what to
check](https://github.com/olssigo/olssigo-python/blob/main/docs/reading.md#a-value-is-on-the-page-but-not-in-the-rows).

`page.read()` takes a requests, httpx or Scrapy response, a Playwright or Selenium page, or plain HTML
(`page.read(html, url=url)`). It sends no request. The maps are kept in `~/.olssigo`, and loading a group again asks only
for what changed.

## Verdicts

A page that no longer reads is a verdict, not an exception. Compare with the constants
(`from olssigo import Verdict`): `reading.verdict == Verdict.STALE`.

| `reading.verdict` | Meaning | What to do |
|---|---|---|
| `ok` | the map fits | use the rows |
| `degraded` | a field you need went empty, or the number of records changed a lot | use the rows, and take a look |
| `stale` | the page changed, and the map no longer fits | scan it again, or [rebuild the map](https://github.com/olssigo/olssigo-python#when-a-site-changes) |
| `needs_browser` | the HTML does not hold the list: scripts draw it, or it comes only with cookies | fetch with a browser, or with your cookies |
| `blocked` | the site turned the request away, or showed another screen | change how you fetch; wait `reading.retry_after` |
| `gone` · `unavailable` | 404 or 410 · 500, 502 or 504 | remove the page · try later |
| `moved` | the site sent you to another page | check the address, or the sign-in |
| `no_map` | there is no map this SDK can read for the page | `pages.refresh()`, or upgrade olssigo |

- `reading.usable` is `True` for `ok` and `degraded`. `reading.rows()` leaves out the lists that broke, so it is safe to
  save whatever the verdict.
- `core` names the fields your code needs. When one of them goes empty, the page is `degraded` or `stale`. A field that is
  not in `core`, such as a view count that is often empty, changes nothing. With no `core`, every field counts.
- `reading.problems` says what was found, one by one. The verdict compares the page with how it looked at the scan, so
  some changes pass unnoticed: [what it does not
  notice](https://github.com/olssigo/olssigo-python/blob/main/docs/reading.md#what-the-verdict-does-not-notice).

## Maps from code

Your code can make maps too, from a list of addresses. The extension is not needed. **Each map uses credits like a scan**,
so see first how many your [credits](https://olssigo.com/docs/plans.html) cover. Turn on **Allow the SDK to make and rebuild
maps** on your account's [API key](https://olssigo.com/account/api-key.html) page first; it is off by default.

```python
from olssigo import BuildReason, BuildStatus

# your list: from a file, a database
urls = ["https://example.com/news", "https://example.com/board?code=notice"]
# the new maps go into this group: "default", or a group's ID
pages = olssigo.group("default", rules=Rules(core=("title", "date")))

sent = 0
for url in pages.missing(urls):                          # the addresses with no map, and none being made
    tab.goto(url)                                        # your browser opens each one (Playwright here)
    tab.wait_for_load_state("networkidle")               # the list has to be on the screen
    result = pages.build(tab.evaluate(pages.capture_script()), url=url)
    sent += result.status == BuildStatus.PENDING
    if result.reason in (BuildReason.NO_CREDITS, BuildReason.SERVER_OFF) or sent == 5:      # five a run: your limit
        break
for made in pages.build_status(urls):                    # what became of the ones sent within a day
    print(made.url, made.status, made.credits)
```

- `build()` does not wait for the map: the server makes it in half a minute or so. Run the script again, by hand or every
  hour, and the new maps are among the pages loaded. To add a site, add a line to your list.
- An address whose map is there or being made is not opened again, so nothing is made twice.
- A page where nothing is found still uses some credits, and after a day its address is sent again. Take it off your list.
- An address that does not open raises your browser's exception, and on some pages `evaluate()` never comes back.
  [`build_from_list.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/build_from_list.py) handles both:
  start from it.

To see what a new map holds, look at
[`page.scan`](https://github.com/olssigo/olssigo-python/blob/main/docs/rules.md#what-a-map-has-pagescan). Making groups,
renaming fields and turning a list off for good are done in the extension.

Every status, reason and cost: [First maps from
code](https://github.com/olssigo/olssigo-python/blob/main/docs/first-maps.md).

## When a site changes

A page reads `stale`. Scan it again in the extension, and the new map comes with the next `pages.refresh()`. Or let your
code rebuild the map from your own browser:

```python
from olssigo import Adopt, RebuildRules, Rules

rules = Rules(core=("title", "date"), rebuild=RebuildRules(adopt=Adopt.IF_CORE_KEPT))

for page in olssigo.group("grp_...", rules=rules):
    tab.goto(page.url)
    tab.wait_for_load_state("networkidle")               # the list has to be on the screen
    reading = page.read(tab)
    if reading.should_rebuild:                           # broken, and not rebuilt within a day
        captured = tab.evaluate(page.capture_script())   # runs in your browser
        result = reading.rebuild(captured)
        if result.reading:
            reading = result.reading                     # the same screen, read again
    save(reading.rows())
```

- Two switches, both off by default: `RebuildRules` in your rules, and **Allow the SDK to make and rebuild maps** on
  your account's API key page. Nothing is rebuilt unless your code calls `rebuild()`.
- Only the lists that broke are fixed; the others stay as they are. The rebuilt map is checked on the screen you captured
  before it is used, and `Adopt` says what happens then: `NEVER` (the default: you decide), `IF_CORE_KEPT` or `ALWAYS`.
- A rebuild uses what a scan uses, whether or not its map is kept. When the service fails, the credits come back. A page is
  rebuilt at most once a day, unless your rules say otherwise.
- Signed-in pages: check that you are still signed in first. A sign-in screen reads `stale` too, and rebuilding it uses
  credits.
- `rebuild()` does not wait either: it gives `pending`, and the next run takes the finished one up at no further cost. The
  rows of the broken list come with that run. To have them in this one, set `RebuildRules(wait_seconds=…)`.

The rules, results and costs: [When a map breaks](https://github.com/olssigo/olssigo-python/blob/main/docs/rebuilding.md).

## What goes to Olssigo

| Your code calls | What is sent |
|---|---|
| `olssigo.group()` · `pages.refresh()` · `pages.missing()` | your API key and the group. `missing()` does not send your list |
| `page.read()` · `reading.rows()` | nothing. What you read stays with you |
| `pages.build()` · `reading.rebuild()` | what a scan sends: the page's address and its elements (tag, classes, text, position, style), and the outline of its plain HTML (no text). Not the HTML itself, your cookies, or what is typed in fields |

The text is what the page shows. On a page you are signed in to, that includes the personal details on the screen. How long
it is kept: [Your data and privacy](https://olssigo.com/docs/data.html).

## What it does not do

- Fetch pages, sign in, keep cookies, or drive a browser. The capture script runs where your code runs it.
- Get past bot protection, or suggest a way past it.
- Store your data, schedule runs, or make a map by itself.

## Documentation

[What do you want to do?](https://github.com/olssigo/olssigo-python/blob/main/docs/README.md) finds the page by task,
and explains the words used here. By topic:

| | |
|---|---|
| [Reading a page](https://github.com/olssigo/olssigo-python/blob/main/docs/reading.md) | rows, verdicts, a missing value, what the verdict does not notice |
| [Fetching a page](https://github.com/olssigo/olssigo-python/blob/main/docs/fetching.md) | browser or not, robots.txt, the next pages, pages behind a sign-in |
| [Rules](https://github.com/olssigo/olssigo-python/blob/main/docs/rules.md) | the fields that matter, fields on and off, reading only some lists |
| [Loading pages](https://github.com/olssigo/olssigo-python/blob/main/docs/loading.md) | groups, what changed since the last run, the cache, many pages at once |
| [First maps from code](https://github.com/olssigo/olssigo-python/blob/main/docs/first-maps.md) | every step and case, and what each costs |
| [When a map breaks](https://github.com/olssigo/olssigo-python/blob/main/docs/rebuilding.md) | rebuilding: the settings, every result and what it costs |
| [Reference](https://github.com/olssigo/olssigo-python/blob/main/docs/reference.md) | constants, events, logs, errors |

## With a coding agent

[`skills/olssigo/SKILL.md`](https://github.com/olssigo/olssigo-python/blob/main/skills/olssigo/SKILL.md) tells a coding agent
(Claude Code, Codex, Cursor and others) how to use the SDK, and what to ask you before it spends credits. Add it to your
project, or copy the file to where your agent keeps its skills:

```
npx skills add olssigo/olssigo-python
```

## Examples

| | |
|---|---|
| [`with_requests.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_requests.py) | a group's pages fetched with requests |
| [`with_playwright.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_playwright.py) | a browser opened as each page's hints say, rebuilding a map that no longer fits |
| [`with_scrapy.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_scrapy.py) | a Scrapy spider: start requests from your pages, next pages with the same page |
| [`with_asyncio.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_asyncio.py) | many pages at once with httpx, each site's delay kept |
| [`with_processes.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/with_processes.py) | fetched pages read in a process pool |
| [`build_from_list.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/build_from_list.py) | first maps for the addresses of a txt or csv file, with a limit on what one run spends |
| [`fetch_hints.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/fetch_hints.py) | plain HTTP or a browser per page, as its hints say |
| [`choose_units.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/choose_units.py) | one rule for every page: which lists to read |
| [`events.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/events.py) | alerts through a logging handler, and events your code acts on |

What changed between versions: [CHANGELOG](https://github.com/olssigo/olssigo-python/blob/main/CHANGELOG.md).

## Support

This repository is a release mirror: issues and pull requests are not accepted here. For questions, bug reports and
requests, use [olssigo.com/support](https://olssigo.com/support.html). To report a security problem, see
[SECURITY.md](https://github.com/olssigo/olssigo-python/blob/main/SECURITY.md).

## License

Apache License 2.0. See [LICENSE](https://github.com/olssigo/olssigo-python/blob/main/LICENSE) and
[NOTICE](https://github.com/olssigo/olssigo-python/blob/main/NOTICE). Using the Olssigo service (API keys, maps) is governed
by the [Olssigo Terms of Service](https://olssigo.com/terms.html).
