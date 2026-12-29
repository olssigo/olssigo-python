"""Making the first map of an address: check the captured screen, send its nodes with what the page is like, and say
what happened — as a `BuildResult`, and as one line of text written from it alone. The map is made on the server:
nothing here waits for it. The server tells what became of the pages sent within a day (`sent`)."""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from olssigo import robots, settings, urls
from olssigo.constants import BuildReason, BuildStatus
from olssigo.errors import KeyRejected, NoCredits, OlssigoError, ServerMismatch, ServerUnavailable
from olssigo.maps import _many_groups, _no_group
from olssigo.measure import DIGITS_MOST_MIN, LENGTH_MID_MAX, LENGTH_SHORT_MAX
from olssigo.page_key import page_base
from olssigo.rebuilding import Refused, material_of, page_of, size_of
from olssigo.rescan import capture_script
from olssigo.results import BuildResult
from olssigo.verdict import BLOCKED_STATUS, VENDORS, vendors_seen
from olssigo.wire import _BadCursor, _Coded, _NotFound

#: The server's words for a finished build; any other is one under way.
_DONE = {"done": BuildStatus.CREATED, "empty": BuildStatus.NOTHING_FOUND, "failed": BuildStatus.FAILED}
#: The server's refusals with a reason of their own; any other is `refused`.
_REFUSALS = {"rescans_off": BuildReason.SERVER_OFF, "node_limit_exceeded": BuildReason.TOO_MANY_NODES,
             "too_many_open_jobs": BuildReason.BUSY, "queue_full": BuildReason.BUSY}
#: What each reason says in the log.
_WHY = {
    BuildReason.EXISTS: "a page with this address is already loaded",
    BuildReason.OTHER_PAGE: "opened {final_url}",
    BuildReason.STATUS: "the page answered {http_status}",
    BuildReason.BLANK: "nothing is drawn on the page",
    BuildReason.TOO_MANY_NODES: "the page has more nodes than the model takes",
    BuildReason.REFUSED: "the server did not take this page ({code})",
    BuildReason.NO_CREDITS: "not enough credits",
    BuildReason.SERVER_OFF: "\"Allow the SDK to make and rebuild maps\" is off in the console",
    BuildReason.BUSY: "no place came free in your account's line, a later run sends it",
    BuildReason.SERVER: "the server did not answer, it may have taken the page",
    BuildReason.SDK_TOO_OLD: "the server takes this only from a newer olssigo",
}


class _Builds:
    """The building behind `PageSet`: the script, one page's submit, and what became of the pages sent."""

    def __init__(self, wire: Any, rebuilds: Any, warning: Callable[[str], None]) -> None:
        self._wire = wire
        self._rebuilds = rebuilds
        self._warning = warning
        self._waited = False

    def _limit(self) -> Optional[int]:
        """The default model's node limit, when the model list was already received."""
        return self._rebuilds._node_limit({}, ask=False)

    def capture_script(self) -> str:
        return capture_script(self._limit() or settings.CAPTURE_NODE_LIMIT, page_options())

    def build(self, captured: Mapping[str, Any], url: str, group: str, *, exists: bool, force: bool) -> BuildResult:
        title = " ".join(str(captured["page"].get("title") or "").split()) or None

        def result(status: BuildStatus, credits: Optional[int], reason: Optional[BuildReason] = None,
                   code: Optional[str] = None) -> BuildResult:
            return BuildResult(status, reason, url=url, final_url=captured.get("url"),
                               http_status=captured.get("status"), title=title, credits=credits, code=code)

        def refuse(reason: str, why: str) -> None:
            raise Refused(why, reason)
        if exists:
            return result(BuildStatus.SKIPPED, 0, BuildReason.EXISTS)
        try:
            page_of(captured, page_base(url), refuse)
            if not captured["nodes"]:
                refuse("blank", "nothing is drawn on the page")
            size_of(captured, self._limit(), refuse)
            answer = self._wire.post("/v1/sdk/builds", _body(captured, url, group, force),
                                     line_retries=settings.BUILD_LINE_RETRIES, waiting=self._waiting)
            if not isinstance(answer, Mapping):       # cut off on its way, or a proxy's own: no answer
                raise ServerUnavailable("The map server's answer has nothing in it.")
        except (KeyRejected, ServerMismatch):
            raise
        except Refused as err:
            return result(BuildStatus.SKIPPED, 0, BuildReason(err.reason))
        except _BadCursor as err:
            raise _group_gone(err, group) from None
        except NoCredits:
            return result(BuildStatus.SKIPPED, 0, BuildReason.NO_CREDITS)
        except ServerUnavailable:                     # it may have taken the page all the same: not known
            return result(BuildStatus.SKIPPED, None, BuildReason.SERVER)
        except _Coded as err:
            reason = BuildReason.SDK_TOO_OLD if err.status == 426 else _REFUSALS.get(err.code or "")
            if reason is not None:
                return result(BuildStatus.SKIPPED, 0, reason)
            return result(BuildStatus.SKIPPED, 0, BuildReason.REFUSED, err.code)
        except _NotFound as err:
            return result(BuildStatus.SKIPPED, 0, BuildReason.REFUSED, err.code)
        except OlssigoError as err:
            return result(BuildStatus.SKIPPED, 0, BuildReason.REFUSED, err._code)
        done = _DONE.get(answer.get("status", "")) if answer.get("deduped") else None     # an earlier one's
        return result(done or BuildStatus.PENDING, 0 if done else None)

    def _waiting(self) -> None:
        """Say once why a `build()` takes long."""
        if not self._waited:
            self._waited = True
            self._warning("build: the server keeps a few of your pages in line and the line is full — each build() "
                          "waits for a place now, for half a minute or so")

    def sent(self, group: str) -> Dict[str, Tuple[BuildStatus, Optional[int]]]:
        """What this account sent to the group within a day, from any machine: address (`page_key.address_id`) → what
        became of it, and the credits it spent."""
        out: Dict[str, Tuple[BuildStatus, Optional[int]]] = {}
        cursor = None
        while True:
            try:
                answer = self._wire.get("/v1/sdk/builds", {"group": group, "cursor": cursor})
            except _BadCursor as err:
                raise _group_gone(err, group) from None
            if not isinstance(answer, Mapping):
                raise ServerUnavailable("The map server's answer has nothing in it.")
            for line in answer.get("builds") or []:
                status = _DONE.get(line["status"], BuildStatus.PENDING)
                out.setdefault(line["address_id"], (status, line.get("credits_used")))
            cursor = answer.get("next_cursor")
            if not cursor:
                return out


def _group_gone(err: _BadCursor, group: str) -> ValueError:
    """The group was deleted, or renamed to a name of several, since it was loaded."""
    return ValueError(_many_groups(group, []) if err.code == "group_ambiguous" else _no_group(group))


def said(result: Mapping[str, Any]) -> str:
    """The log line of a `build()`'s `BuildResult.to_dict()` — nothing in it that is not in the result."""
    status = result["status"]
    title = f" (\"{result['title']}\")" if result["title"] else ""
    if status == BuildStatus.PENDING:
        return f"pending{title} — taken, being made. pages.build_status() tells how far, a later load brings it in"
    if status != BuildStatus.SKIPPED:                          # an earlier one's result
        again = " — sent again within a day, it gives this answer" if status == BuildStatus.NOTHING_FOUND else ""
        return f"{status} earlier, 0 credits{title}{again}"
    spent = "credits unknown" if result["credits"] is None else f"{result['credits']} credits"
    return f"skipped ({result['reason']}), {spent} — {_WHY[BuildReason(result['reason'])].format(**result)}"


def page_options() -> Dict[str, Any]:
    """What the capture script of a first map measures besides the nodes: the headers and marks of bot protection it
    looks for, how much of robots.txt it brings, and how it moves the window."""
    shape = {"digits_most_min": DIGITS_MOST_MIN, "length_short_max": LENGTH_SHORT_MAX, "length_mid_max": LENGTH_MID_MAX}
    return {"headers": [name for vendor in VENDORS for name, _ in vendor["headers"]] + ["x-robots-tag"],
            "markers": [mark for vendor in VENDORS for mark in vendor["body"]],
            "max_scripts": settings.CAPTURE_SCRIPTS_MAX, "robots_chars": settings.ROBOTS_MAX_BYTES,
            "scroll": {**settings.CAPTURE_SCROLL, "maxElements": settings.CAPTURE_RAW_MAX_ELEMENTS, "shape": shape}}


# ── what is sent ────────────────────────────────────────────────────────────────────────────────────────────────
def _body(captured: Mapping[str, Any], url: str, group: str, force: bool) -> Dict[str, Any]:
    """The request: the address as a browser reads it, the nodes and the material — never the HTML, a cookie's name, a
    script's address, the text of robots.txt or the title."""
    material = {**material_of(captured), "page": page_facts(captured, url), "made": {
        "collected_at": captured["page"].get("checked_at"), "settled": captured.get("settled"),
        "truncated": captured.get("truncated") is True, "node_count": captured.get("node_count")}}
    if isinstance(captured.get("grown"), list):
        material["grown"] = captured["grown"]
    return {"url": _address(url), "group": group, "force": force, "nodes": captured["nodes"],
            "hidden_nodes": captured.get("hidden_nodes") or [], "viewport": captured.get("viewport"),
            "scroll": captured.get("scroll") or {"x": 0, "y": 0}, "material": material}


def _address(url: str) -> str:
    """The address as a browser reads it, without its user name, password and fragment."""
    u = urls.parse(url)
    if u is None:
        return url
    u.userinfo, u.fragment = "", None
    return urls.serialize(u)


def page_facts(captured: Mapping[str, Any], url: str) -> Dict[str, Any]:
    """What the page is like, as a scan in the browser extension writes it into a map: may it be fetched, what answered,
    which bot protection shows. None is "not known". robots.txt is judged on `url`, the address you gave."""
    page = captured["page"]
    raw: Mapping[str, Any] = page.get("raw") or {}        # the page fetched again without cookies
    raw_status = (captured.get("raw") or {}).get("status") if raw else None
    read = page.get("robots") or {}
    robots_said = robots.verdict(read.get("status"), read.get("text") or "", robots.path_of(url))
    delay = robots_said[2]
    headers = {**(raw.get("headers") or {}), "cookie": ";".join(page.get("cookies") or [])}
    vendors = vendors_seen(page.get("scripts") or [], "\n".join(raw.get("markers") or []), headers)
    view = captured.get("viewport") or {}
    return {
        "checked_at": page.get("checked_at"),
        "permission": {
            "robots": {"state": robots.state_of(robots_said).value, "disallowed": robots_said[0],
                       "rule": _short(robots_said[1]), "crawl_delay": delay if delay != math.inf else None,
                       "checked_at": page.get("checked_at")},
            "meta_robots": robots.meta_robots(page.get("meta_robots")),
            "x_robots_tag": robots.x_robots_tag(headers.get("x-robots-tag")) if raw else None},
        "fetch": {"status": _status(raw_status) or _status(captured.get("status")), "final_url": _final(raw.get("url")),
                  "redirected": raw.get("redirected") is True if raw else None,
                  "charset": _short(captured.get("charset") or None)},
        "identity": {"viewport": {"width": view["width"], "height": view["height"]}
                     if _number(view.get("width")) and _number(view.get("height")) else None,
                     "locale": [t for t in captured.get("languages") or [] if isinstance(t, str) and t] or None},
        "network": {"antibot": {"detected": bool(vendors) or raw_status in BLOCKED_STATUS, "vendors": vendors},
                    "proxy": {"required": None, "country": None, "source": None},
                    "rate": {"delay_ms": None, "source": None} if delay is None else
                    {"delay_ms": math.floor(min(delay, settings.CRAWL_DELAY_MAX_SECONDS) * 1000 + 0.5),
                     "source": "robots"}}}


def _short(text: Any, limit: int = settings.FACT_TEXT_MAX_CHARS) -> Optional[str]:
    return text if isinstance(text, str) and len(text) <= limit else None


def _final(url: Any) -> Optional[str]:
    """The address that answered — without its query when it is longer than the server takes."""
    if not isinstance(url, str) or len(url) <= settings.FACT_URL_MAX_CHARS:
        return _short(url, settings.FACT_URL_MAX_CHARS)
    u = urls.parse(url)
    if u is None:
        return None
    u.query = u.fragment = None
    return _short(urls.serialize(u), settings.FACT_URL_MAX_CHARS)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _status(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and 100 <= value <= 599 else None
