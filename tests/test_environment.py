"""The SDK does not force its environment on you: the cache, the network and the settings can be swapped; one
Olssigo is safe across threads, one cache folder across processes; no browser library is needed."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request

import olssigo
from fake_server import FakeServer, KEY, no_sleep
from olssigo import Olssigo, Thresholds, settings
from world import URL, captured, html_v1, html_v2, map_v1, map_v2

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.server = FakeServer().start()
        self.addCleanup(self.server.stop)
        no_sleep(self)
        self.cwd = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, self.cwd)


class RecordingCache:
    """A user's cache (Redis, an object store …) — three methods, JSON values."""

    def __init__(self) -> None:
        self.data: dict = {}
        self.calls: list = []

    def get(self, name):
        self.calls.append(("get", name))
        return json.loads(self.data[name]) if name in self.data else None

    def put(self, name, value):
        self.calls.append(("put", name))
        self.data[name] = json.dumps(value)

    def delete(self, name):
        self.calls.append(("delete", name))
        self.data.pop(name, None)


class K21Cache(Case):

    def test_K21_the_folder_in_the_settings_is_the_default(self) -> None:
        self.server.put(URL, body=map_v1())
        kit = Olssigo(KEY, base_url=self.server.url)
        kit.maps(group="default")
        self.assertIsInstance(kit.cache, olssigo.DiskCache)
        self.assertEqual(kit.cache.root, os.path.abspath(os.path.expanduser(settings.CACHE_DIR)))
        self.assertTrue(os.path.isdir(os.path.join(kit.cache.root, "maps")))
        self.assertEqual(os.listdir(self.tmp.name), [], "nothing in the working folder")

    def test_K21_memory_cache_writes_nothing(self) -> None:
        self.server.put(URL, body=map_v1())
        kit = Olssigo(KEY, base_url=self.server.url, cache=olssigo.MemoryCache())
        kit.maps(group="default")
        self.assertEqual(kit.read(html_v1(), URL).verdict, "ok")
        self.assertEqual(os.listdir(self.tmp.name), [])
        self.assertFalse(os.path.exists(os.path.expanduser(settings.CACHE_DIR)) and
                         os.listdir(os.path.expanduser(settings.CACHE_DIR)), "nothing in the default folder")

    def test_K21_a_users_cache_gets_every_read_and_write(self) -> None:
        self.server.put(URL, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
        current = self.server.put(URL, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        mine = RecordingCache()
        Olssigo(KEY, base_url=self.server.url, cache=mine).maps(group="default")
        self.assertEqual(os.listdir(self.tmp.name), [])
        puts = [n for op, n in mine.calls if op == "put"]
        self.assertTrue(any(current["meta"]["id"] in n for n in puts), "the map file went to the user's cache")
        self.assertTrue(any(n.startswith("accounts/") for n in puts), "so did the list state")
        self.server.clear()
        page = Olssigo(KEY, base_url=self.server.url, cache=mine).read(html_v2(), URL)
        self.assertEqual(page.map_role, "spare", "read with the list and files in the user's cache")
        self.assertEqual(self.server.seen(), [], "a second Olssigo reads the files from the user's cache")

    def test_K21_a_folder_is_a_disk_cache(self) -> None:
        self.server.put(URL, body=map_v1())
        other = os.path.join(self.tmp.name, "elsewhere")
        kit = Olssigo(KEY, base_url=self.server.url, cache=other)
        self.assertIsInstance(kit.cache, olssigo.DiskCache)
        kit.maps(group="default")
        self.assertTrue(os.path.isdir(os.path.join(other, "maps")))
        self.assertEqual(os.listdir(self.tmp.name), ["elsewhere"])
        with self.assertRaises(TypeError):
            Olssigo(KEY, cache_dir=other)                                   # type: ignore[call-arg]


class K22Transport(Case):

    def test_K22_every_request_goes_through_the_users_function(self) -> None:
        self.server.put(URL, body=map_v1())
        calls: list = []

        def transport(method, url, headers, body, timeout):
            calls.append((method, url, timeout))
            request = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    return response.status, dict(response.headers), response.read()
            except urllib.error.HTTPError as err:
                return err.code, dict(err.headers), err.read()
        self.server.rescan_builder = lambda body, current: map_v2()
        kit = Olssigo(KEY, base_url=self.server.url, transport=transport, auto_replace=True, timeout=7)
        kit.maps(group="default")
        self.assertEqual(kit.rebuild(captured(html_v2())).status, "replaced")
        self.assertEqual(len(calls), len(self.server.seen()), "nothing went around the transport")
        self.assertIn("POST", {m for m, _, _ in calls})
        self.assertEqual({t for _, _, t in calls}, {7})


class K23Settings(Case):

    def test_K23_constructor_arguments_set_the_defaults(self) -> None:
        k = Olssigo(KEY, base_url=self.server.url, log_level="info", raise_on=("stale", "gone"), spares=False,
                    thresholds=Thresholds(record_ratio_low=0.9), auto_replace="same_keys", wait=9)
        self.assertEqual((k.log_level, k.raise_on, k.spares, k.thresholds, k.auto_replace, k.wait),
                         ("info", ("stale", "gone"), False, Thresholds(record_ratio_low=0.9), "same_keys", 9.0))

    def test_K23_without_arguments_the_settings_file(self) -> None:
        k = Olssigo(KEY, base_url=self.server.url)
        self.assertEqual((k.log_level, k.raise_on, k.spares, k.thresholds, k.auto_replace, k.wait),
                         (settings.LOG_LEVEL, settings.RAISE_ON, settings.SPARES, None, settings.AUTO_REPLACE,
                          settings.RESCAN_WAIT_SECONDS))

    def test_K23_the_rest_stays_in_the_settings_file(self) -> None:
        import inspect
        params = set(inspect.signature(Olssigo).parameters)
        self.assertEqual(params, {"api_key", "base_url", "cache", "transport", "timeout", "log_level",
                                  "raise_on", "spares", "pagination", "list_headers", "thresholds", "auto_replace",
                                  "wait", "rebuild_every", "retry_unrepaired_every", "pages"})

    def test_K23_wrong_values_are_refused(self) -> None:
        for kw in ({"auto_replace": "sometimes"}, {"auto_replace": 1}, {"wait": -1}, {"raise_on": ("ok",)},
                   {"log_level": "loud"}, {"base_url": "ftp://x"}):
            with self.subTest(kw), self.assertRaises(ValueError):
                Olssigo(KEY, **kw)
        kit = Olssigo(KEY, base_url=self.server.url)
        with self.assertRaises(ValueError):
            kit.rebuild(captured(html_v2()), auto_replace="sometimes")


class K27PlainHttp(Case):
    """An `http://` server beyond this machine or a local network sends the key unencrypted: one warning when the
    Olssigo is made — not refused (local stacks and test servers use http)."""

    LINE = "olssigo: base_url uses http:// — your API key is sent unencrypted. Use https://."

    def test_K27_warned_once(self) -> None:
        for url in ("http://example.com", "http://api.example.com:8080/v1", "http://EXAMPLE.COM",
                    "http://[2001:db8::1]:8080", "http://127.0.0.1.example.com", "http://example.localhost.com"):
            with self.subTest(url), self.assertLogs("olssigo", "WARNING") as logs:
                Olssigo(KEY, base_url=url)
            self.assertEqual(logs.output, [f"WARNING:olssigo:{self.LINE}"])

    def test_K27_local_and_https_are_quiet(self) -> None:
        for url in ("https://example.com", "http://127.0.0.1:9", "http://localhost:8080", "http://[::1]:8080",
                    "http://api:8080", "http://x.invalid", "http://a.localhost", "http://box.test",
                    "http://BOX.TEST", self.server.url):
            with self.subTest(url), self.assertNoLogs("olssigo", "INFO"):
                Olssigo(KEY, base_url=url)

    def test_K27_log_level_off_is_quiet(self) -> None:
        with self.assertNoLogs("olssigo", "INFO"):
            Olssigo(KEY, base_url="http://example.com", log_level="off")


class K24Threads(Case):

    def test_K24_eight_threads_one_olssigo(self) -> None:
        urls = [f"https://board.example/list?bbsNo={n}" for n in range(4)]
        for url in urls:
            self.server.put(url, body=map_v2(), extracted_at="2026-11-01T00:00:00Z")
            self.server.put(url, body=map_v1(), extracted_at="2026-11-02T00:00:00Z")
        self.server.rescan_dedupe = False                     # the SDK's interval alone keeps it to one per page
        kit = Olssigo(KEY, base_url=self.server.url, cache=os.path.join(self.tmp.name, "c"))
        kit.maps(group="default")
        errors_seen: list = []
        verdicts: list = []
        skipped: list = []

        def work(i: int) -> None:
            try:
                for url in urls:
                    page = kit.read(html_v2(), url)
                    verdicts.append((page.verdict, page.map_role))
                    result = kit.rebuild(captured(html_v2(), url=url))
                    if result.status == "skipped":
                        skipped.append(result.reason)
            except Exception as err:  # noqa: BLE001 — the test reports it
                errors_seen.append(repr(err))
        threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors_seen, [])
        self.assertEqual(set(verdicts), {("ok", "spare")})
        self.assertEqual(len(verdicts), 32)
        self.assertEqual(set(skipped), {"interval"})
        self.assertEqual(len(self.server.rescan_bodies), 4, "one submit per page — the rest within the interval")
        self.assertEqual((len(set(self.server.batched)), len(self.server.batched)), (8, 8),
                         "each current and spare file once — in one batch")
        self.assertEqual(self.server.bodies_fetched(), [])
        self.assertEqual(len([r for r in self.server.seen() if r.path == "/v1/sdk/sync"]), 1, "one page list")


class K25Processes(Case):

    def test_K25_two_processes_one_cache_folder(self) -> None:
        for n in range(30):
            self.server.put(f"https://board.example/list?bbsNo={n}", body=map_v1())
        folder = os.path.join(self.tmp.name, "shared")
        self.server.sync_after = None                          # the client's own interval — 0 in the script
        script = ("import sys; sys.path.insert(0, %r)\n"
                  "from olssigo import Olssigo, settings\n"
                  "settings.BODY_FETCH_INTERVAL_SECONDS = 0\n"
                  "settings.SYNC_INTERVAL_SECONDS = 0\n"
                  "for _ in range(5):\n"
                  "    kit = Olssigo(%r, base_url=%r, cache=%r)\n"
                  "    for line in kit.maps(group='default'):\n"
                  "        kit.read('<html></html>', line.url)\n") % (PROJECT, KEY, self.server.url, folder)
        procs = [subprocess.Popen([sys.executable, "-c", script], stderr=subprocess.PIPE) for _ in range(2)]
        for n in range(30, 40):
            self.server.put(f"https://board.example/list?bbsNo={n}", body=map_v1())
        for p in procs:
            _, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, err.decode())
        for root, _, files in os.walk(folder):
            for name in files:
                self.assertFalse(name.startswith(".tmp-"), "a temporary file was left behind")
                with open(os.path.join(root, name), encoding="utf-8") as handle:
                    json.load(handle)                          # no half-written file
        self.server.clear()
        self.assertEqual(len(Olssigo(KEY, base_url=self.server.url, cache=folder).maps(group="default")), 40)


def toml_keys(path: str) -> dict:
    """{table: [top-level keys]} — a header scan (Python 3.10 has no tomllib; enough for which table owns a key)."""
    try:
        import tomllib
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
        out: dict = {}

        def walk(prefix: str, table: dict) -> None:
            out[prefix] = [k for k, v in table.items() if not isinstance(v, dict)]
            for k, v in table.items():
                if isinstance(v, dict):
                    walk(f"{prefix}.{k}" if prefix else k, v)
        walk("", data)
        return out
    except ImportError:
        pass
    import re
    out, table, depth = {"": []}, "", 0
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            bare = line.split("#", 1)[0].strip() if not line.lstrip().startswith('"') else line.strip()
            if depth:
                depth += bare.count("[") - bare.count("]")
                continue
            header = re.fullmatch(r"\[([A-Za-z0-9_.-]+)\]", bare)
            if header:
                table = header.group(1)
                out.setdefault(table, [])
                continue
            key = re.match(r"([A-Za-z0-9_-]+)\s*=", bare)
            if key:
                out.setdefault(table, []).append(key.group(1))
                depth = bare.count("[") - bare.count("]")
    return out


class K26NoBrowserLibrary(unittest.TestCase):
    """`rebuild` runs its capture script with any page object; the SDK imports and declares no browser library."""

    def test_K26_the_sdk_works_where_no_browser_library_can_be_imported(self) -> None:
        prelude = (f"import sys; sys.path.insert(0, {PROJECT!r}); sys.path.insert(0, {HERE!r})\n"
                   "for name in ('playwright', 'playwright.sync_api', 'selenium', 'selenium.webdriver'):\n"
                   "    sys.modules[name] = None\n")
        code = ("from olssigo import Olssigo\nfrom olssigo.rescan import rescan_spec\nfrom world import map_v1\n"
                "import olssigo.client, olssigo.results\nprint(len(rescan_spec(map_v1()).script) > 0)\n")
        done = subprocess.run([sys.executable, "-c", prelude + code], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "True")

    def test_K26_no_source_imports_one(self) -> None:
        package = os.path.join(PROJECT, "olssigo")
        for root, _, files in os.walk(package):
            for name in files:
                if name.endswith(".py"):
                    with open(os.path.join(root, name), encoding="utf-8") as handle:
                        text = handle.read()
                    with self.subTest(name):
                        self.assertNotRegex(text, r"^\s*(import|from)\s+(playwright|selenium)", "a browser library")

    def test_K26_one_dependency_and_no_extras(self) -> None:
        with open(os.path.join(PROJECT, "pyproject.toml"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn("[project.optional-dependencies]", text)
        self.assertRegex(text, r'dependencies = \["selectolax[^\]]*"\]', "the one required dependency stays the parser")

    def test_K26_each_key_sits_in_its_table(self) -> None:
        """Every [project] key sits in the [project] table, not below another table."""
        tables = toml_keys(os.path.join(PROJECT, "pyproject.toml"))
        for key in ("name", "dynamic", "dependencies", "classifiers", "license", "requires-python", "authors"):
            self.assertIn(key, tables["project"])


if __name__ == "__main__":
    unittest.main()
