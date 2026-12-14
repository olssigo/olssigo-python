"""Olssigo in a process pool — read many fetched pages on every core.

    pip install olssigo requests
    python with_processes.py

Reading is computation only, so many pages spread over processes. Give each worker the pages once (`initializer=`):
passing a page with every item would pickle it again each time. The workers find `start` and `read_one` because they
are at the top of a module, and the pool runs under `if __name__ == "__main__":`.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor

from olssigo import Olssigo

API_KEY = "olg_..."
GROUP = "grp_..."                        # your group ID (group menu · Copy group ID), or "default"

worker = {}                              # this worker's pages, by Page ID


def start(pages):
    """Each worker gets the pages once — with their maps; it asks the server nothing."""
    worker.update({page.id: page for page in pages})


def read_one(item):
    page_id, url, html = item
    reading = worker[page_id].read(html, url=url)
    return url, reading.verdict, [dict(row) for row in reading.rows()]


def read_all(pages, fetched, workers=None):
    """`fetched` is [(Page ID, address, HTML)]; gives (address, verdict, rows) per page."""
    with ProcessPoolExecutor(max_workers=workers, initializer=start, initargs=(pages,)) as pool:
        return list(pool.map(read_one, fetched))


if __name__ == "__main__":
    import requests

    pages = Olssigo(api_key=API_KEY).group(GROUP)
    fetched = [(page.id, page.url, requests.get(page.url, timeout=30).text) for page in pages]
    for url, verdict, rows in read_all(pages, fetched):
        print(url, verdict, len(rows))
