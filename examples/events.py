"""Olssigo's events, two ways — tell people with a logging handler, act in code with `page.events`.

    python events.py

- **People**: every event at or above `log_level` (warnings by default) is a line on the `olssigo` logger that names the
  page (its alias, or its Page ID). A logging handler on that logger sends the lines to your chat or mail.
- **Code**: a read's events are `page.events` (a rebuild's `result.events`, a load's `maps().events`). Pick them by
  `kind`; a page's own values — here the channel its alerts go to — are in its `PageOptions(extra=...)`.

Events come whatever the verdict. Keep the previous verdict in your own store if you want "only when it changed".
"""

from __future__ import annotations

import logging
import sys

from olssigo import EventKind, Olssigo, PageOptions

API_KEY = "olg_..."
GROUP = "grp_city"                       # a group id from the console, or "default" — maps() loads only that group
#: Where a page's alerts go — yours, in the page's `extra`; the pages not named here go to the default.
PAGES = [PageOptions("Notices", extra={"channel": "#board-team"})]
DEFAULT_CHANNEL = "#scrapers"
#: The kinds your code acts on — a map that stopped fitting, a page that is gone.
ACT_ON = {EventKind.STALE, EventKind.GONE}


def send_alert(text):
    sys.stderr.write(f"ALERT {text}\n")


class Alerts(logging.Handler):
    """The `olssigo` logger's lines to your alerting — Slack, mail, a pager."""

    def emit(self, record):
        send_alert(self.format(record))


#: One handler for the process — added once by `make()`.
ALERTS = Alerts(logging.WARNING)


def make():
    logger = logging.getLogger("olssigo")
    if ALERTS not in logger.handlers:
        logger.addHandler(ALERTS)
    return Olssigo(api_key=API_KEY, pages=PAGES)


def to_do(olssigo, page):
    """What your code does next, from the read's events — (channel, kind, page name) for each event it acts on."""
    out = []
    for event in page.events:
        if event.kind not in ACT_ON:
            continue
        channel = DEFAULT_CHANNEL
        if event.page_id is not None:                         # None when the read used a map file
            channel = olssigo.options(event.page_id).extra.get("channel", DEFAULT_CHANNEL)
        out.append((channel, event.kind, event.alias or event.page_id))
    return out


if __name__ == "__main__":
    import requests
    olssigo = make()
    for m in olssigo.maps(group=GROUP):
        page = olssigo.read(requests.get(m.url, timeout=30).text, m.url, map=m)
        for channel, kind, name in to_do(olssigo, page):
            send_alert(f"{channel} {kind} {name}")
