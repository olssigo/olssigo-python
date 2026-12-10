"""Olssigo in a process pool — read many fetched pages on every core.

    pip install olssigo requests
    python with_processes.py

`read()` is computation only, so reading many pages spreads over processes. Give each worker the `Olssigo` once
(`initializer=`): `pool.map(olssigo.read, ...)` would pickle it, with everything it loaded, for every page. The
workers find `start` and `read_one` because they are at the top of a module, and the pool runs under
`if __name__ == "__main__":`.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor

from olssigo import Olssigo

API_KEY = "olg_..."
GROUP = "grp_city"                       # a group id from the console, or "default" — maps() loads only that group

worker = None                            # this worker's Olssigo


def start(kit):
    """Each worker gets the Olssigo once."""
    global worker
    worker = kit


def read_one(item):
    url, html = item
    page = worker.read(html, url)
    return url, page.verdict, [dict(row) for row in page.records()]


def read_all(olssigo, fetched, workers=None):
    """`fetched` is {address: HTML}; gives (address, verdict, rows) per page."""
    with ProcessPoolExecutor(max_workers=workers, initializer=start, initargs=(olssigo,)) as pool:
        return list(pool.map(read_one, fetched.items()))


if __name__ == "__main__":
    import requests

    olssigo = Olssigo(api_key=API_KEY)
    fetched = {m.url: requests.get(m.url, timeout=30).text for m in olssigo.maps(group=GROUP)}
    for url, verdict, rows in read_all(olssigo, fetched):
        print(url, verdict, len(rows))
