"""Olssigo's events, two ways — tell people with a logging handler, act in code with `reading.events`.

    python events.py

- **People**: every event is a line on the `olssigo` logger at its level that names the page (its name, or its Page
  ID). The SDK sets up no logging; a handler of yours on that logger sends the lines to your chat or mail.
- **Code**: a read's events are `reading.events` (a rebuild's `result.events`, a load's `pages.events`). Pick them by
  `kind`.

A verdict is not an event — `reading.verdict` says it; keep the previous one in your own store if you want "only when
it changed".
"""

from __future__ import annotations

import logging
import sys

from olssigo import EventKind, Olssigo, Verdict

API_KEY = "olg_..."
GROUP = "grp_..."                        # your group ID (group menu · Copy group ID), or "default"
#: Where a page's alerts go — yours, by the page's name; the pages not named here go to the default.
CHANNELS = {"Notices": "#board-team"}
DEFAULT_CHANNEL = "#scrapers"
#: The events your code acts on — a read with a spare map (the page switched layouts), a read on another page.
ACT_ON = {EventKind.SPARE_USED, EventKind.OTHER_PAGE}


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
    return Olssigo(api_key=API_KEY)


def to_do(page, reading):
    """What your code does next — (channel, what, page name) for a verdict to look at and each event it acts on."""
    channel = CHANNELS.get(page.name, DEFAULT_CHANNEL)
    out = []
    if reading.verdict in (Verdict.STALE, Verdict.GONE):
        out.append((channel, reading.verdict, page.name or page.id))
    out += [(channel, event.kind, page.name or page.id) for event in reading.events if event.kind in ACT_ON]
    return out


if __name__ == "__main__":
    import requests
    for page in make().group(GROUP):
        reading = page.read(requests.get(page.url, timeout=30))
        for channel, what, name in to_do(page, reading):
            send_alert(f"{channel} {what} {name}")
