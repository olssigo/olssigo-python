"""Requests to the Olssigo server — the key, the client header, retries, pacing, and no redirects."""

from __future__ import annotations

import email.utils
import gzip
import http.client
import json
import random
import threading
from time import monotonic, sleep, time
from typing import Any, Callable, Mapping, Optional, Tuple, cast
import urllib.error
import urllib.parse
import urllib.request

import olssigo
from olssigo import settings
from olssigo.errors import KeyRejected, NoCredits, OlssigoError, ServerMismatch, ServerUnavailable

#: `(method, url, headers, body, timeout) -> (status, headers, body)` — every request to the server goes through it.
#: Raise `OSError` for "no answer". Do not follow redirects: the API key would travel with them.
Transport = Callable[[str, str, Mapping[str, str], Optional[bytes], float], Tuple[int, Mapping[str, str], bytes]]


class _Answer(Exception):
    """An answer the SDK's own code turns into a result — never seen outside the SDK: a public call that does not
    handle one gives `public()` instead."""

    def public(self) -> OlssigoError:
        raise NotImplementedError


class _NotFound(_Answer):
    """A 404 with the server's error code — that thing (a map, a rebuild) is not there. A 404 without one is a path
    the server does not have: `ServerMismatch`."""

    def __init__(self, path: str, code: Optional[str]) -> None:
        super().__init__(f"404 {code} {path}")
        self.path = path
        self.code = code

    def public(self) -> OlssigoError:
        return OlssigoError(f"The map server has no such thing ({self.code}) for {self.path}.")


class _BadCursor(_Answer):
    """A 400 answer, e.g. a kept cursor the server rejects — start that list again."""

    def __init__(self, path: str, code: Optional[str]) -> None:
        super().__init__(f"400 {code} {path}")
        self.path = path
        self.code = code or "bad_request"

    def public(self) -> OlssigoError:
        return ServerMismatch(self.path, f"it answered 400 {self.code}")


class _Throttled(_Answer):
    """A 429 the caller asked not to wait out (`patient=False`) — `seconds` is the server's `Retry-After`."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"429 — wait {seconds:.0f}s")
        self.seconds = seconds

    def public(self) -> OlssigoError:
        return ServerUnavailable(f"The map server asked to wait {self.seconds:.0f}s (429).")


class _Coded(_Answer):
    """A refusal the caller turns into its own error — 403 `not_sdk_map` · `rescans_off`, 409 `candidate_changed`,
    422 `node_limit_exceeded` · `unknown_units` (a rebuild's unit keys the server's map does not read), 426
    `client_too_old` · `client_outdated` (said as "upgrade"), 429 `same_page` · `too_many_open_jobs` (after the
    retries), 503 `queue_full`."""

    def __init__(self, status: int, code: Optional[str], path: str = "") -> None:
        super().__init__(f"{status} {code}")
        self.status = status
        self.code = code
        self.path = path

    def public(self) -> OlssigoError:
        if self.status == 426:
            return OlssigoError(f"The map server takes this request only from a newer olssigo ({self.status} "
                                f"{self.code}) — run pip install -U olssigo.")
        return OlssigoError(f"The map server refused the request ({self.status} {self.code}) for {self.path}.")


class _Wire:
    """Requests with the key, the client header, 429 handling and pacing for per-page requests — through `transport`.
    A GET with no answer or a 5xx is tried again (`settings.SERVER_RETRIES`); a POST is sent once, unless it is a
    read that may be sent again (`again=True`)."""

    def __init__(self, base_url: str, api_key: str, transport: Optional[Transport] = None, *,
                 timeout: Optional[float] = None) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "X-Olssigo-Client": f"sdk/{olssigo.__version__}",
            "User-Agent": f"olssigo-sdk/{olssigo.__version__}",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            # the newest map version this SDK reads — the server may choose maps by it
            "X-Olssigo-Map-Max": str(settings.MAP_VERSION_MAX),
        }
        self._transport = transport or urllib_transport
        self._timeout = timeout          # None: read the settings at request time
        self._last_paced: Optional[float] = None
        # One Olssigo may serve many threads — the gap between paced requests holds across all of them.
        self._pace_lock = threading.Lock()

    def get(self, path: str, params: Optional[Mapping[str, Any]] = None, *, paced: bool = False,
            patient: bool = True) -> Any:
        """The JSON answer. 404 → `_NotFound` (a path the server does not have → `ServerMismatch`), 400 →
        `_BadCursor`, 401 · 403 → `KeyRejected`, 5xx · no answer · 429 after the retries → `ServerUnavailable`; with
        `patient=False` a 429 is `_Throttled` at once."""
        return self.request("GET", path, params, paced=paced, patient=patient)

    def post(self, path: str, body: Any = None, *, paced: bool = False, again: bool = False,
             line_retries: Optional[int] = None, waiting: Optional[Callable[[], None]] = None) -> Any:
        """POST a gzipped JSON body (node lists are large). Same answers as `get`, plus `NoCredits` for 402 and
        `_Coded` for the refusals the caller handles. `again`: a read that gives the same however often it is sent —
        tried again like a GET. `line_retries`: how often to ask for a place in the account's full line — `waiting` is
        called before each wait for one."""
        return self.request("POST", path, None, body=body, paced=paced, again=again, line_retries=line_retries,
                            waiting=waiting)

    def request(self, method: str, path: str, params: Optional[Mapping[str, Any]] = None, *, body: Any = None,
                paced: bool = False, patient: bool = True, again: bool = False,
                line_retries: Optional[int] = None, waiting: Optional[Callable[[], None]] = None) -> Any:
        query = {k: v for k, v in (params or {}).items() if v is not None}
        url = self.base_url + path + (f"?{urllib.parse.urlencode(query)}" if query else "")
        headers = dict(self._headers)
        data = None
        if method != "GET":
            data = gzip.compress(json.dumps(body if body is not None else {}).encode("utf-8"))
            # sent as binary so a gateway passes it through untouched; the server unpacks it
            headers.update({"Content-Type": "application/gzip", "Content-Encoding": "gzip"})
        retries = 0
        in_line = 0                  # waits for a place in the account's full line — counted apart from the other 429s
        tried = 0                    # GETs (and `again` POSTs) tried again after no answer or a 5xx
        again = again or method == "GET"
        while True:
            if paced:
                self._pace()
            try:
                status, answer_headers, raw = self._send(method, url, headers, data)
            except ServerUnavailable:
                if not again or tried >= settings.SERVER_RETRIES:
                    raise
                tried = self._again(tried)
                continue
            if status >= 500 and again and tried < settings.SERVER_RETRIES:
                tried = self._again(tried)
                continue
            code = _code(raw)
            if (status == 429 and code == "same_page") or (status == 409 and code == "candidate_changed"):
                raise _Coded(status, code, path)
            if status == 422 and code == "validation_failed" and _detail_field(raw) == "units":
                raise _Coded(status, "unknown_units", path)      # a unit key the server's map no longer reads
            if status == 429:
                asked = _retry_after(answer_headers)
                line_full = code == "too_many_open_jobs"
                waited = in_line if line_full else retries
                wait = settings.RATE_LIMIT_BACKOFF_SECONDS * (2 ** waited) if asked is None else asked
                if not patient:
                    raise _Throttled(wait)
                if waited >= (line_retries if line_full and line_retries is not None else settings.RATE_LIMIT_RETRIES):
                    if line_full:
                        raise _Coded(status, code, path)
                    raise ServerUnavailable(f"The map server kept answering 429 (too many requests) for {path}.")
                if wait > settings.RETRY_AFTER_MAX_SECONDS:     # judged on what was asked, before the spread
                    raise ServerUnavailable(f"The map server asked to wait {wait:.0f}s (429) for {path}.")
                if line_full:
                    in_line += 1
                    if waiting is not None:
                        waiting()
                else:
                    retries += 1
                sleep(_spread(wait) if asked is None else _later(wait))
                continue
            _refused(status, code, path)
            try:
                return json.loads(raw.decode("utf-8")) if raw else None
            except ValueError:
                raise ServerUnavailable(f"The map server sent an answer that is not JSON for {path}.") from None

    @staticmethod
    def _again(tried: int) -> int:
        sleep(_spread(settings.SERVER_RETRY_SECONDS * (2 ** tried)))
        return tried + 1

    def _pace(self) -> None:
        with self._pace_lock:
            if self._last_paced is not None:
                wait = settings.BODY_FETCH_INTERVAL_SECONDS - (monotonic() - self._last_paced)
                if wait > 0:
                    sleep(wait)
            self._last_paced = monotonic()

    def _send(self, method: str, url: str, headers: Mapping[str, str],
              data: Optional[bytes]) -> Tuple[int, Mapping[str, str], bytes]:
        try:
            timeout = settings.HTTP_TIMEOUT_SECONDS if self._timeout is None else self._timeout
            status, answer_headers, raw = self._transport(method, url, headers, data, timeout)
        except (OSError, http.client.HTTPException, ValueError) as err:
            # URLError, timeouts, refused connections and broken answers are all OSError / HTTPException here.
            raise ServerUnavailable(f"The map server did not answer: {err}") from None
        answer_headers = _Headers(answer_headers or {})
        return status, answer_headers, _body(answer_headers, raw or b"")


def _draw(low: float, high: float) -> float:
    """A random number from `low` to `high` — the one place the retry waits take chance from."""
    return random.uniform(low, high)


def _spread(seconds: float, share: Optional[float] = None) -> float:
    """`seconds` give or take `share` of it (`settings.RETRY_JITTER` when not given) — clients that failed together
    come back apart."""
    share = settings.RETRY_JITTER if share is None else share
    return seconds * _draw(1.0 - share, 1.0 + share)


def _later(seconds: float) -> float:
    """`seconds` or up to `settings.RETRY_JITTER` of it more — never sooner than the server asked."""
    return seconds * _draw(1.0, 1.0 + settings.RETRY_JITTER)


def _refused(status: int, code: Optional[str], path: str) -> None:
    """Raise the exception for an answer that is not a success (429 and 5xx retries are the caller's)."""
    if status == 402:
        raise NoCredits("Not enough credits — a rebuild costs what a scan costs.")
    if status == 403 and code in ("not_sdk_map", "rescans_off"):
        raise _Coded(status, code, path)
    if status == 422 and code == "node_limit_exceeded":
        raise _Coded(status, code, path)
    if status == 503 and code == "queue_full":        # everyone's line is too long: not taken
        raise _Coded(status, code, path)
    if status == 426:                                 # this SDK is too old: for a write (its map version), or at all
        raise _Coded(status, code or "client_too_old", path)
    if status in (401, 403):
        if code == "account_deleting":
            raise KeyRejected("The account of this API key is being deleted.")
        raise KeyRejected("The API key was rejected — it is wrong or was rotated. "
                          "Make a new one in the console.")
    if status == 404:
        if code in (None, "route_not_found"):         # the path itself is missing — a server older than this SDK
            raise ServerMismatch(path, "it has no such path (404)")
        raise _NotFound(path, code)
    if status == 400:
        raise _BadCursor(path, code)
    if status >= 500:
        raise ServerUnavailable(f"The map server answered {status} for {path}.")
    if 300 <= status < 400:
        # Redirects are not followed — the key must never travel to another address.
        raise ServerUnavailable(f"The map server answered {status} (a redirect, not followed) for {path}.")
    if status >= 400:
        refused = OlssigoError(f"The map server refused the request ({status} {code or ''}) for {path}.")
        refused._status, refused._code = status, code
        raise refused


class _Headers(dict):
    """Answer headers, read case-insensitively (a user's transport may give any case)."""

    def __init__(self, headers: Mapping[str, str]) -> None:
        super().__init__((str(k).lower(), v) for k, v in headers.items())

    def get(self, name: str, default: Any = None) -> Any:  # noqa: D102
        return super().get(name.lower(), default)


def urllib_transport(method: str, url: str, headers: Mapping[str, str], body: Optional[bytes],
                     timeout: float) -> Tuple[int, Mapping[str, str], bytes]:
    """The default transport — the standard library, redirects not followed."""
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return response.status, cast(Mapping[str, str], response.headers), response.read()
    except urllib.error.HTTPError as err:
        try:
            raw = err.read()
        except (OSError, http.client.HTTPException):
            raw = b""
        return err.code, cast(Mapping[str, str], err.headers or {}), raw


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A 3xx comes back as the answer instead of being followed (urllib would resend the Authorization header)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _body(headers: Mapping[str, str], raw: bytes) -> bytes:
    if raw and (headers.get("Content-Encoding") or "").lower() == "gzip":
        try:
            return gzip.decompress(raw)
        except (OSError, EOFError):
            return b""
    return raw


def _code(body: bytes) -> Optional[str]:
    try:
        answer = json.loads(body.decode("utf-8")) if body else None
    except ValueError:
        return None
    code = answer.get("code") if isinstance(answer, dict) else None
    return code if isinstance(code, str) else None


def _detail_field(body: bytes) -> Optional[str]:
    """The field a 422 names (`detail.field`), or None."""
    try:
        answer = json.loads(body.decode("utf-8")) if body else None
    except ValueError:
        return None
    detail = answer.get("detail") if isinstance(answer, dict) else None
    named = detail.get("field") if isinstance(detail, dict) else None
    return named if isinstance(named, str) else None


def _retry_after(headers: Mapping[str, str]) -> Optional[float]:
    value = (headers.get("Retry-After") or "").strip()
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - time()) if when else None
