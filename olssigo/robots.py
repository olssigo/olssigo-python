"""robots.txt: `check_robots(url)`, and the same judging for the page a first map is made of. The rules are the browser
extension's: the `*` group, the longest rule wins, `Allow` on a tie."""

from __future__ import annotations

import http.client
import re
import threading
from dataclasses import dataclass
from time import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.error
import urllib.request

import olssigo
from olssigo import settings, urls
from olssigo.constants import RobotsState

__all__ = ["RobotsCheck", "check_robots"]

#: (allow, pattern) rules and the first Crawl-delay, of every `*` group.
Rules = Tuple[List[Tuple[bool, str]], Optional[float]]
#: What a site's robots.txt says of a path: disallowed (None: not known), the rule that decided, the Crawl-delay.
Said = Tuple[Optional[bool], Optional[str], Optional[float]]

_UNKNOWN: Said = (None, None, None)
_HEX = re.compile(r"%([0-9A-Fa-f]{2})")
_UNRESERVED = re.compile(r"[A-Za-z0-9._~-]")
_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")
#: Directives that carry a value (`max-snippet: 20`) — any other `name:` in an X-Robots-Tag names a bot.
_VALUED = ("unavailable_after", "max-snippet", "max-image-preview", "max-video-preview")


@dataclass(frozen=True)
class RobotsCheck:
    """What a site's robots.txt says of one address: `state` (`RobotsState` — `unknown` when it could not be read),
    `rule` (the line that decided, None without one) and `crawl_delay` (seconds, None without one)."""
    state: RobotsState
    rule: Optional[str] = None
    crawl_delay: Optional[float] = None


def check_robots(url: str) -> RobotsCheck:
    """Fetch the `robots.txt` of `url`'s site and judge `url` by it — for your code to call before it opens a page. The
    one request the SDK sends to a site you scrape, without your API key; once a site a day in this process. A site
    that does not answer is `unknown`, not an exception, and is asked again next time."""
    if not isinstance(url, str):
        raise TypeError(f"url is an address, not {url!r}")
    site = _site(url)
    said = judge(_rules_of(site), path_of(url)) if site is not None else _UNKNOWN
    return RobotsCheck(state_of(said), said[1], said[2])


def state_of(said: Said) -> RobotsState:
    if said[0] is None:
        return RobotsState.UNKNOWN
    return RobotsState.DISALLOWED if said[0] else RobotsState.ALLOWED


# ── judging ─────────────────────────────────────────────────────────────────────────────────────────────────────
def verdict(status: Optional[int], text: str, path: str) -> Said:
    """What a robots.txt answer says of a path."""
    return judge(rules_of(status, text), path)


def rules_of(status: Optional[int], text: str) -> Optional[Rules]:
    """The rules of an answer: none on a 4xx (no robots.txt), None when not known — no answer, 429 or a 5xx."""
    if status is None or status >= 500 or status == 429:
        return None
    return ([], None) if status >= 400 else _parsed(text)


def judge(rules: Optional[Rules], path: str) -> Said:
    if rules is None:
        return _UNKNOWN
    target = _same_form(path)
    if target == "/robots.txt":
        return False, None, rules[1]
    fitting = [(len(_same_form(pattern)), allow, pattern) for allow, pattern in rules[0]
               if _fits(_same_form(pattern), target)]
    if not fitting:
        return False, None, rules[1]
    longest = max(n for n, _, _ in fitting)
    allow, pattern = next(((a, p) for n, a, p in fitting if n == longest and a),
                          next((a, p) for n, a, p in fitting if n == longest))
    return not allow, f"{'Allow' if allow else 'Disallow'}: {pattern}", rules[1]


def path_of(url: str) -> str:
    """An address's path and query, as a browser sends them."""
    u = urls.parse(url)
    return "/" if u is None else "/" + "/".join(u.path) + (f"?{u.query}" if u.query else "")


def _parsed(text: str) -> Rules:
    """The `*` groups' rules. A User-agent line after a rule opens a new group; rules before the first are dropped."""
    rules: List[Tuple[bool, str]] = []
    delay: Optional[float] = None
    agents: List[str] = []
    in_rules = False
    for raw in re.split(r"\r\n|\r|\n", text.removeprefix("\ufeff")):
        name, colon, value = raw.partition("#")[0].partition(":")
        name, value = name.strip().lower(), value.strip()
        if not colon:
            continue
        if name == "user-agent":
            agents = [value] if in_rules else agents + [value]
            in_rules = False
        elif agents and name in ("allow", "disallow", "crawl-delay"):
            in_rules = True
            if "*" not in agents:
                continue
            if name == "crawl-delay":
                if delay is None and _NUMBER.fullmatch(value):
                    seconds = float(value)
                    delay = int(seconds) if seconds.is_integer() else seconds
            elif value and len(value) <= settings.ROBOTS_RULE_MAX_CHARS:
                rules.append((name == "allow", value))
    return rules, delay


def _same_form(path: str) -> str:
    """A path or a rule in one form: UTF-8 percent-encoding outside ASCII, `%xx` in capitals, and no `%xx` for a
    character that needs none."""
    def escape(match: "re.Match[str]") -> str:
        char = chr(int(match.group(1), 16))
        return char if _UNRESERVED.fullmatch(char) else match.group(0).upper()
    path = path if path.startswith("/") else "/" + path
    path = "".join(c if ord(c) < 0x80 else "".join(f"%{b:02X}" for b in c.encode("utf-8", "replace")) for c in path)
    return _HEX.sub(escape, path)


def _fits(pattern: str, path: str) -> bool:
    """Whether a rule covers a path: from its start, `*` any characters, a last `$` the path's end. Walked with two
    pointers — no regular expression, so no rule can make it run long."""
    glob = re.sub(r"\*{2,}", "*", pattern[:-1] if pattern.endswith("$") else pattern + "*")
    p = s = resume = 0
    star = -1
    while s < len(path):
        if p < len(glob) and glob[p] != "*" and glob[p] == path[s]:
            p, s = p + 1, s + 1
        elif p < len(glob) and glob[p] == "*":
            star, resume, p = p, s, p + 1
        elif star >= 0:
            resume += 1
            p, s = star + 1, resume
        else:
            return False
    return glob[p:].strip("*") == ""


# ── noindex (what a first map notes of its page) ────────────────────────────────────────────────────────────────
def meta_robots(content: Optional[str]) -> Dict[str, bool]:
    """`<meta name="robots">`'s content: noindex · nofollow."""
    words = re.split(r"[\s,]+", (content or "").lower())
    return {"noindex": "none" in words or "noindex" in words, "nofollow": "none" in words or "nofollow" in words}


def x_robots_tag(value: Optional[str]) -> Dict[str, bool]:
    """An `X-Robots-Tag` header: the directives for everyone — from the first that names a bot (`googlebot: …`) on they
    are that bot's."""
    kept = []
    for token in re.sub(r"(unavailable_after\s*:\s*)[a-z]+,", r"\1", (value or "").lower()).split(","):
        name, colon, _ = token.partition(":")
        if colon and name.strip() and name.strip() not in _VALUED:
            break
        kept.append(token)
    return meta_robots(" ".join(kept))


# ── fetching ────────────────────────────────────────────────────────────────────────────────────────────────────
#: site → (when it was read, its rules), and the lock that lets one thread ask a site.
_SITES: Dict[str, Tuple[float, Rules]] = {}
_LOCKS: Dict[str, threading.Lock] = {}


def _site(url: str) -> Optional[str]:
    """`scheme://host[:port]` of a web address."""
    u = urls.parse(url)
    if u is None or u.scheme not in ("http", "https") or not u.host:
        return None
    return f"{u.scheme}://{u.host}" + (f":{u.port}" if u.port else "")


def _rules_of(site: str) -> Optional[Rules]:
    with _LOCKS.setdefault(site, threading.Lock()):
        kept = _SITES.get(site)
        if kept is not None and time() - kept[0] < settings.ROBOTS_KEEP_SECONDS:
            return kept[1]
        rules = rules_of(*_fetch(site + "/robots.txt"))
        if rules is not None:
            _SITES[site] = (time(), rules)
        return rules


def _fetch(address: str) -> Tuple[Optional[int], str]:
    """(status, text) — no status when there was no answer, or no end to its redirects."""
    request = urllib.request.Request(address, headers={"User-Agent": f"olssigo-sdk/{olssigo.__version__}"})
    try:
        with _OPENER.open(request, timeout=settings.ROBOTS_TIMEOUT_SECONDS) as answer:
            return answer.status, answer.read(settings.ROBOTS_MAX_BYTES).decode("utf-8", "replace")
    except urllib.error.HTTPError as err:
        err.close()
        return (None if err.code < 400 else err.code), ""
    except (OSError, http.client.HTTPException, ValueError):
        return None, ""


class _Redirects(urllib.request.HTTPRedirectHandler):
    """Redirects within the web, `settings.ROBOTS_REDIRECTS_MAX` at most."""
    max_redirections = settings.ROBOTS_REDIRECTS_MAX

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if not newurl.lower().startswith(("http://", "https://")):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_Redirects)
