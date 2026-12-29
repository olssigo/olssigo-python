# First maps from code

Making the maps of a long list of addresses from your own browser: what each call does, what it says, and what it costs.

[README](../README.md) · [all pages](README.md)

Pages usually get their first map from a scan in the extension — for a few sites that is easier, and you see what the map
holds as you scan. For a long list of addresses, your code can make them. Turn on **Allow the SDK to make and rebuild
maps** on your account's API key page first (off by default; each map spends credits like a scan).

```python
from olssigo import BuildReason, BuildStatus

pages = olssigo.group("grp_...", rules=rules)           # the new maps go into this group

sent = 0
for url in pages.missing(urls):                         # urls: your list — a file, a database
    tab.goto(url)                                       # your code opens it, in your browser
    tab.wait_for_load_state("networkidle")              # the list has to be on the screen
    result = pages.build(tab.evaluate(pages.capture_script()), url=url)     # back once the server has taken it
    sent += result.status == BuildStatus.PENDING
    if result.reason in (BuildReason.NO_CREDITS, BuildReason.SERVER_OFF) or sent == 5:     # five a run: your limit
        break
for made in pages.build_status(urls):                   # what became of the ones sent within a day
    print(made.url, made.status, made.credits)
```

Count what was sent, as here, rather than cut the list: an address that never opens stays in `missing()`, and a cut list
would begin with it on every run.

Nothing here waits for a map. The server makes it after `build()` is back — in half a minute or so, in a few minutes when the
model has to start first — whether your script still runs or not. Run the script again, by hand or every hour: an address
whose map is being made is neither opened nor sent, `build_status()` says how far it is, and a new map is among the pages
loaded. Adding a site is adding a line to the list.

The group is chosen once, where you load it: `missing()` looks in it, `build()` saves the new maps in it, and
`build_status()` tells what was sent to it. To make maps in several groups, load each with its own list:

```python
lists = {"grp_aaa...": news_urls, "grp_bbb...": notice_urls}     # each group, and the addresses that go into it

for group, urls in lists.items():
    pages = olssigo.group(group, rules=rules)
    for url in pages.missing(urls):
        ...                                                      # open it and build(), as in the loop above
```

Opening a page is your browser's, and an address that does not open is its exception: catch it, or the loop stops at that
address on every run. Open each one in a tab of its own — in Playwright, a tab whose address did not open fails on the next
one too. And give the capture script a limit: Playwright's `evaluate()` has none, so a page whose own script never ends
holds the loop. With its asyncio API, `asyncio.wait_for(tab.evaluate(script), 60)` ends the wait; its
sync API has no such limit.
[`build_from_list.py`](https://github.com/olssigo/olssigo-python/blob/main/examples/build_from_list.py) does all three: it
is the whole script, for a txt or csv file.

## `pages.missing(urls)`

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

## `pages.capture_script()`

Run it in your browser on the page, as `page.capture_script()` ([capturing the page](rebuilding.md#capturing-the-page)), in a
window of 1440×900 or the like, and give the text (JSON) it returns to `build()`. It collects what a rebuild's script
collects, and what the page is like, for [`page.hints`](fetching.md#pagehints): it asks the site for `robots.txt` once
(without cookies), and scrolls the window to the bottom once and back, to see which lists grow. It leaves nothing behind in
the page.

Run it once the list is on the screen. The script waits for the page to stop changing, not for a list the page is still
fetching — a map made before it came does not have it. With Playwright, `tab.wait_for_load_state("networkidle")` before it
is usually enough.

## `pages.build(captured, *, url, force=False)`

It is back once the server has taken the page. `url` is the address you gave your browser — the map is saved with it,
whatever the browser's address became. The map goes into the group you loaded. What is sent is what a scan sends: the
page's elements, a skeleton of its plain HTML (no text) and what the script measured — not the HTML, cookies or their
names, what is typed in fields, or the text of robots.txt. A problem with one page is a result, not an exception, so the
loop goes on. Only a wrong key, group or argument raises.

The server keeps a few of an account's pages in line, and leaves one place for a scan in the extension. With the line full,
`build()` waits for a place — half a minute or so, ten minutes at most — and says so in the log once.

| `BuildResult.` | |
|---|---|
| `status` · `reason` | `BuildStatus` · `BuildReason` (when `skipped`) — the next table |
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

## `pages.build_status(urls)`

What became of the addresses of `urls` sent within a day, from any machine: a `BuildResult` for each, in your order, with
`url`, `status` and `credits`. An address not sent within a day has none. It asks the server for what was sent to this
group; your list is not sent. With no answer the result is empty, and the log says so.

| `status` | What happened | Credits |
|---|---|---|
| `pending` | the map is being made | held (`credits` is None) |
| `created` | the map was made. It is in the set after the next load, or after `pages.refresh()` | spent |
| `nothing_found` | no list and no record on the page — no map | what a scan that finds nothing uses |
| `failed` | the service could not make it. `missing()` gives the address again | none |

To read the new maps in the same run, wait for them:

```python
import time

from olssigo import BuildStatus

while any(sent.status == BuildStatus.PENDING for sent in pages.build_status(urls)):
    time.sleep(30)
pages.refresh()
```

## What a list costs when you run it every hour

| Case | What happens | Your code sees | Credits |
|---|---|---|---|
| a sign-in or maintenance screen, and nothing found on it | no map | `pending` · `title` when it is sent, then `nothing_found` | a scan that finds nothing |
| such a screen, and a list or record found on it | a map of that screen | `pending` · `title` when it is sent, then `created` | a scan |
| an address where nothing was found, in the list again and again | left out for a day, then sent again | `nothing_found` | a scan that finds nothing, once a day |
| the script stopped, or runs twice at once | what was sent is made to the end, and nothing is made twice. Two runs at once open the same pages twice | `pending`, then `created` | once |
| the address of a map you deleted | the group has no map of it, so it is made again. A page moved to another group too, once a day has passed since it was sent | `page_removed` in `pages.events`, then `pending` | a scan |
| an address taken off your list | its map stays | — | none |
| a page made in the extension, listed under another address | another page: made once. The page's own address is `page.url` | `pending`, then `created` | a scan |

What a scan uses, and one that finds nothing: [Credits](https://olssigo.com/docs/plans.html).

Fields your rules need that a new map does not have: look at [`page.scan`](rules.md#what-a-map-has-pagescan) after
`refresh()`, as the example does.
