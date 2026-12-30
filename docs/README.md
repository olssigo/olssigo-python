# Olssigo SDK — documentation

New here? Start with the [README](../README.md): what it is, how to set it up, and the first code.

## What do you want to do?

| I want to | Look at |
|---|---|
| read the pages I scanned | [Quick start](../README.md#quick-start) |
| see which fields a page has | [What a map has](rules.md#what-a-map-has-pagescan) |
| find a value that is on the page but not in the rows | [A missing value](reading.md#a-value-is-on-the-page-but-not-in-the-rows) |
| know what a verdict asks me to do | [Verdicts](reading.md#verdicts) |
| be told only about the fields I need | [`core`](rules.md#the-fields-that-matter-core) |
| read only one of a page's lists | [Reading only some lists](rules.md#reading-only-some-lists) |
| know whether a page needs a browser | [`page.hints`](fetching.md#pagehints) |
| read a page behind a sign-in | [Pages that need your cookies](fetching.md#pages-that-need-your-cookies) |
| read page 2, 3 and on | [Paging](fetching.md#paging) |
| read many pages at once | [Threads and processes](loading.md#many-pages-at-once-threads-and-processes) |
| make maps for a list of addresses | [First maps from code](first-maps.md) |
| go on after a site changed | [When a map breaks](rebuilding.md) |
| get an alert when something breaks | [Events and logs](reference.md#events-and-logs) |
| know what is sent to Olssigo | [What goes to Olssigo](../README.md#what-goes-to-olssigo) |

## Every page, in reading order

1. [Reading a page](reading.md)
2. [Fetching a page](fetching.md)
3. [Rules](rules.md)
4. [Loading pages](loading.md)
5. [First maps from code](first-maps.md)
6. [When a map breaks](rebuilding.md)
7. [Reference](reference.md)

The common case comes first on each page, and the full tables after it.

## Words

| | |
|---|---|
| scan | one press of **Scan page** in the extension: the model looks at the page and makes its map. **Rescan** makes a new one. A scan that is kept is an *extraction* |
| map | the JSON file a scan makes for a page: where its records and fields are, and how the page looked |
| record · field | one item, in a list or on its own, such as a notice or a lead story · one value of it, such as its date |
| unit | one part of a page that a map reads: a list, or a single record |
| box | one place a list appears. The same list can appear once in each section of a page |
| group | pages you keep together, under one ID. Your code loads pages by group |
| dashboard | the extension's own page, where you rename fields, turn them off and group pages |
| console | your account's pages on olssigo.com, with the API key |
| verdict | one word for how a read went: `ok`, `degraded`, `stale` … |
| rebuild | making a page's map again from your own browser, after the site changed |
| spare map | an earlier map of the page, tried when the current one does not fit |

## How the parts fit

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
