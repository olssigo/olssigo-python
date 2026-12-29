# Fetching a page

Your code fetches; the SDK never does. This page is what it can tell you before and around a fetch: whether a page needs a
browser, what robots.txt says, where the next pages are, and how pages that need your cookies read.

[README](../README.md) · [all pages](README.md)

## `page.hints`

The map remembers how its page was fetched when it was scanned. It was measured once, in the map maker's browser: from
your address or region it may differ (a plain request that worked then may be blocked now). The SDK never fetches
your pages with it — your code picks.

```python
hints = page.hints                                 # no request
if hints.browser:                                  # True: a browser · False: plain HTTP will do · None: unknown
    print(hints.viewport, hints.locale, hints.wait_for)
print(hints.delay, hints.robots)                   # seconds between requests (None: none known) · robots.txt then
```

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

## `check_robots(url)`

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

Read with `page_no` 2 or more, such an address counts as a later page of the same list. Without it, the read says
`other_page`.

When the map caught a wrong pager, turn it off: `Rules(pagination=False)`. The read then has no `next_page` and no
`pagination`, a pager that disappeared is not `degraded`, and `reading.read_without` says `"pagination"`.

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
  `rebuild()` or `pages.build()` sends the text it read there to Olssigo, as a scan in the extension does — personal
  details on the screen included, your cookies not. The script also asks for the page once without cookies; that does not
  sign you out.

Whether a site lets you collect what is behind its sign-in is yours to check
([Collecting responsibly](https://olssigo.com/docs/collecting.html#collecting-responsibly)).
