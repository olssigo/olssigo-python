# Reference

The constants, the events and logs, and the errors.

[README](../README.md) · [all pages](README.md)

## Constants

Compare with these instead of typing the words — a typo in a name is an error, a typo in a text is a condition that is
silently never true. Each constant is also its text (`Verdict.STALE == "stale"`; `json.dumps` and f-strings give
`"stale"`), so the JSON is plain text and a value read back from your database compares the same way. Arguments take
either. They all import from `olssigo` (`from olssigo import Verdict, RebuildStatus`); the errors from `olssigo.errors`.

| Constant | For | Values |
|---|---|---|
| `Verdict` | `reading.verdict` · `unit.verdict` · `RebuildRules(when=…)` | `OK` · `DEGRADED` · `STALE` · `BLOCKED` · `GONE` · `UNAVAILABLE` · `MOVED` · `NEEDS_BROWSER` · `NO_MAP` |
| `ProblemKind` | `problem.kind` | [every kind](reading.md#problems) |
| `Area` | `problem.area` · `Rules(core=…)` | `FIELD` · `LABEL` · `HEADER` · `HEADING` · `ACTION` · `PAGER` · `RENDERING` · `RECORDS` · `RESPONSE` |
| `SmallImages` | `FieldRules(small_images=…)` | `NONE` · `ICONS` · `AVATARS` |
| `Adopt` | `RebuildRules(adopt=…)` | `NEVER` · `ALWAYS` · `IF_CORE_KEPT` |
| `RebuildStatus` | `result.status` | `ADOPTED` · `READY` · `REJECTED` · `SKIPPED` · `FAILED` · `PENDING` |
| `RebuildReason` | `result.reason` · `reading.rebuild_skip.reason` · `RevertRefused.reason` | [every reason](rebuilding.md#the-result), and for a revert `NOT_SDK_MAP` · `NOT_FOUND` · `NO_MAP` |
| `BuildStatus` | `result.status` of `pages.build()` · `pages.build_status()` | `CREATED` · `NOTHING_FOUND` · `PENDING` · `FAILED` · `SKIPPED` |
| `BuildReason` | `result.reason` of `pages.build()` | `EXISTS` · `OTHER_PAGE` · `STATUS` · `BLANK` · `TOO_MANY_NODES` · `REFUSED` · `NO_CREDITS` · `SERVER_OFF` · `BUSY` · `SERVER` · `SDK_TOO_OLD` |
| `RebuildUnit` · `LeftOutReason` | `result.units[key]` · `result.left_out[key]` | `KEPT` · `FIXED` · `UNFIXED` · `ADDED` · `NOT_READ` · `CORE_LOST` |
| `EventKind` | `event.kind` | [every event](#events-and-logs) |
| `MapRole` | `reading.map_role` | `CURRENT` · `SPARE` |
| `RobotsState` | `hints.robots` · `check_robots(url).state` | `ALLOWED` · `DISALLOWED` · `UNKNOWN` |
| `PagerKind` | `hints.pager` · `scan.units[].pager` | `NUMBERED` · `NEXT` · `MORE` |
| `UnitKind` | `scan.units[].kind` · `reading.units[].kind` | `LIST` · `RECORD` |

## Events and logs

Events say what happened during a call, whatever the verdict. They ride on what the call returns: `reading.events` ·
`result.events` (a rebuild, an adopt or a build) · `pages.events` (loading). A verdict is not an event — `reading.verdict`
says it. `e.kind` · `e.page_id` · `e.alias` (the page's name — `None` for a map file) · `e.map_id` · `e.unit` ·
`e.reasons` · `e.data`; `e.to_dict()` is JSON for your queue.

**A page that no longer reads** is a verdict, so your loop tells you. Send it where the events go:

```python
import logging

if not reading.usable:
    logging.getLogger("olssigo").warning("%s: %s", page.name or page.id, reading.verdict)
```

**To tell people** of the events, use the `olssigo` logger: each event is a line on it at its level in
`settings.EVENT_LEVELS`. The line names the page by its name, or its Page ID. The SDK adds no handler and sets no level
— what shows, and where, is your app's logging (`logging.getLogger("olssigo").setLevel(…)`). With no logging set up,
Python prints warnings and errors to stderr.

```python
import logging


class Alerts(logging.Handler):
    def emit(self, record):
        print("alert", self.format(record))                 # your chat · mail · pager


logging.getLogger("olssigo").addHandler(Alerts(logging.WARNING))
```

**To act in code**, read the events on the results — the logger only chooses lines; every event is on the result.
The events of `page.revert()` go to the logger only.

| `kind` | Level | When |
|---|---|---|
| `other_page` | warning | the address read is not the page's |
| `link_not_address` | warning | a link field holds no address (`javascript:…`) — the value is kept as it is |
| `read_without` · `vendor_seen` | info | your rules left something out · bot protection seen on the page that the map did not have |
| `spare_used` | info | a spare map read the page |
| `map_not_loaded` | warning | the page was loaded but its map file could not be downloaded (`data.cause`) — `pages.refresh()` |
| `map_too_new` | warning | the page's map is newer than this SDK reads (`data.version` · `data.max`) |
| `map_refreshed` | info | loading brought a new current map for the page (`data.previous_map_id` · `data.map_id`) |
| `page_removed` | warning | loading took the page off the list — its maps were deleted or it moved to a group not loaded (`data.reason` `deleted` · `left_group` · `data.page_key` · `data.url`); a `Page` you still hold reads `no_map` |
| `cached_maps` · `throttled` | warning | the server did not answer; the cache did · the server asked to wait (`data.retry_after`); the loaded maps were used |
| `rebuild_submitted` · `rebuild_resumed` · `rebuild_ready` | info | sent · an open rebuild taken up (`data.ticket` · `data.status`) · checked, waiting for `adopt()` |
| `map_adopted` | warning | a rebuilt map is the page's map (`data.key_changes` — your store should know) |
| `rebuild_rejected` · `rebuild_skipped` · `rebuild_left_out` · `rebuild_unchecked` · `viewport_mismatch` | warning | not adopted · not sent (`data.reason`) · fixes not used (`data.left_out`) · not checked · captured at another window size |
| `rebuild_failed` | error | the server could not rebuild it |
| `build` | warning | one `pages.build()` is back — `data` is `result.to_dict()` |
| `map_reverted` | info | `page.revert()` |

"Tell me only when it changed" needs the previous verdict — keep it in your store and compare.

## Errors

A broken page is a verdict, never an exception. Every error is an `olssigo.errors.OlssigoError`, except a wrong
argument (`ValueError` · `TypeError`):

| Error | Raised by | When |
|---|---|---|
| `KeyRejected` | loading · `pages.build()` | a wrong or rotated key — make a new one in the console |
| `ServerUnavailable` | loading | no answer and nothing cached |
| `ServerMismatch` | loading · `pages.build()` | the server does not take the SDK's requests (a server older than this SDK, or `base_url` pointing elsewhere; `err.path`) |
| `RevertRefused` | `page.revert()` | `err.reason`: `not_sdk_map` · `server_off` · `not_found` · `offline` · `no_map` · `sdk_too_old` |
| `UnknownMapVersion` | `Page.from_map()` | the map file is newer than this SDK reads |
| `NoCredits` | — | not enough credits (a rebuild returns it as `skipped`, `no_credits`) |
