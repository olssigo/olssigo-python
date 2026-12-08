"""Resolving addresses the way a browser does (the URL Standard), for `href` / `src` values and pager links.

The SDK must produce the same string as the browser's `a.href`, so it follows those steps instead of `urljoin`.
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

SPECIAL = {"http": "80", "https": "443", "ws": "80", "wss": "443", "ftp": "21"}

_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+\-.]*:")
_C0_SPACE = "".join(chr(c) for c in range(0x21))
_TAB_NL = re.compile("[\t\n\r]")
# Characters that are never allowed in a host.
_FORBIDDEN_HOST = set("\x00\t\n\r #/:<>?@[\\]^|%")

_FRAGMENT_SET = frozenset(' "<>`')
_QUERY_SET = frozenset(' "#<>')
_SPECIAL_QUERY_SET = frozenset(' "#<>\'')
_PATH_SET = frozenset(' "#<>?`{}')
_USERINFO_SET = frozenset(' "#<>?`{}/:;=@[\\]^|')


def _encode(text: str, keep_out: frozenset, encoding: str = "utf-8") -> str:
    out: List[str] = []
    for ch in text:
        o = ord(ch)
        if o < 0x20 or o > 0x7E or ch in keep_out:
            if o <= 0x7E:
                out.append("%%%02X" % o)
                continue
            try:
                data = ch.encode(encoding)
            except (UnicodeEncodeError, LookupError):
                # A character the page's encoding cannot hold is sent as an HTML numeric reference.
                data = f"&#{o};".encode("ascii")
                out.append("".join("%%%02X" % b for b in data))
                continue
            out.append("".join("%%%02X" % b for b in data))
        else:
            out.append(ch)
    return "".join(out)


class Url:
    __slots__ = ("scheme", "userinfo", "host", "port", "path", "opaque", "query", "fragment")

    def __init__(self) -> None:
        self.scheme = ""
        self.userinfo = ""
        self.host: Optional[str] = None
        self.port = ""
        self.path: List[str] = []
        self.opaque: Optional[str] = None     # the whole path of e.g. javascript:… / mailto:…
        self.query: Optional[str] = None
        self.fragment: Optional[str] = None

    @property
    def special(self) -> bool:
        return self.scheme in SPECIAL

    def copy(self) -> "Url":
        u = Url()
        u.scheme, u.userinfo, u.host, u.port = self.scheme, self.userinfo, self.host, self.port
        u.path, u.opaque, u.query, u.fragment = list(self.path), self.opaque, self.query, self.fragment
        return u

    def origin_path_query(self) -> str:
        """The address without its fragment."""
        return serialize(self, fragment=False)

    def __str__(self) -> str:
        return serialize(self)


def serialize(u: Url, fragment: bool = True) -> str:
    out = u.scheme + ":"
    if u.opaque is not None:
        out += u.opaque
    else:
        if u.host is not None:
            out += "//"
            if u.userinfo:
                out += u.userinfo + "@"
            out += u.host
            if u.port:
                out += ":" + u.port
        out += "/" + "/".join(u.path) if (u.path or u.special) else ""
    if u.query is not None:
        out += "?" + u.query
    if fragment and u.fragment is not None:
        out += "#" + u.fragment
    return out


_PERCENT = re.compile(rb"%([0-9A-Fa-f]{2})")


def _percent_decode(text: str) -> str:
    data = _PERCENT.sub(lambda m: bytes([int(m.group(1), 16)]), text.encode("utf-8"))
    return data.decode("utf-8", "replace")


def _host(text: str, special: bool) -> Optional[str]:
    if text.startswith("["):
        return text.lower() if text.endswith("]") else None
    if not special:
        return text
    if not text:
        return None
    host = _percent_decode(text)
    if any(c in _FORBIDDEN_HOST for c in host) or any(ord(c) < 0x20 or ord(c) == 0x7F for c in host):
        return None
    labels = []
    for label in host.split("."):
        if label.isascii():
            labels.append(label.lower())
            continue
        try:
            labels.append(label.encode("idna").decode("ascii").lower())
        except UnicodeError:
            return None
    out = ".".join(labels)
    return out or None


def _authority(u: Url, text: str) -> Optional[str]:
    """Parse `userinfo@host:port` at the start of `text`; return the rest (path · query · fragment) or None."""
    stops = "/\\?#" if u.special else "/?#"
    end = len(text)
    for i, ch in enumerate(text):
        if ch in stops:
            end = i
            break
    auth, rest = text[:end], text[end:]
    if "@" in auth:
        info, auth = auth.rsplit("@", 1)
        user, _, password = info.partition(":")
        u.userinfo = _encode(user, _USERINFO_SET) + ((":" + _encode(password, _USERINFO_SET)) if password else "")
    host_text, port = auth, ""
    if not host_text.startswith("[") or "]:" in host_text:
        head, sep, tail = host_text.rpartition(":")
        if sep and (not head.startswith("[") or head.endswith("]")):
            host_text, port = head, tail
    if port:
        if not port.isdigit() or not port.isascii() or int(port) > 65535:
            return None
        port = str(int(port))
        if SPECIAL.get(u.scheme) == port:
            port = ""
    host = _host(host_text, u.special)
    if host is None:
        return None
    u.host, u.port = host, port
    return rest


_SINGLE = {".", "%2e"}
_DOUBLE = {"..", ".%2e", "%2e.", "%2e%2e"}


def _path(u: Url, text: str, start: List[str]) -> None:
    """Parse the path part `text` onto `start` (segments) — dot segments resolved, characters encoded."""
    path = list(start)
    seps = "/\\" if u.special else "/"
    segments = re.split("[" + re.escape(seps) + "]", text)
    if text and text[0] in seps:
        segments = segments[1:]
    for i, seg in enumerate(segments):
        last = i == len(segments) - 1
        low = seg.lower()
        if low in _DOUBLE:
            if path:
                path.pop()
            if last:
                path.append("")
        elif low in _SINGLE:
            if last:
                path.append("")
        else:
            path.append(_encode(seg, _PATH_SET))
    u.path = path


def _split_tail(text: str) -> Tuple[str, Optional[str], Optional[str]]:
    """path · query · fragment of what follows the authority."""
    fragment = None
    if "#" in text:
        text, fragment = text.split("#", 1)
    query = None
    if "?" in text:
        text, query = text.split("?", 1)
    return text, query, fragment


def _finish(u: Url, path: str, query: Optional[str], fragment: Optional[str], encoding: str,
            start: Optional[List[str]] = None) -> Url:
    _path(u, path, start or [])
    if query is not None:
        u.query = _encode(query, _SPECIAL_QUERY_SET if u.special else _QUERY_SET,
                          encoding if u.special else "utf-8")
    if fragment is not None:
        u.fragment = _encode(fragment, _FRAGMENT_SET)
    return u


def parse(text: str, base: Optional[Url] = None, encoding: str = "utf-8") -> Optional[Url]:
    """Parse `text` (absolute, or relative to `base`). None when it cannot be parsed."""
    text = _TAB_NL.sub("", text.strip(_C0_SPACE))
    m = _SCHEME.match(text)
    if m:
        u = Url()
        u.scheme = m.group(0)[:-1].lower()
        rest = text[m.end():]
        if u.scheme == "file":
            return None
        if u.special:
            # Same scheme as the base and no `//` after it: a relative address (`https:/a/b` · `https:path`).
            if base is not None and base.scheme == u.scheme and not rest.startswith("//"):
                return _relative(rest, base, encoding)
            rest = rest.lstrip("/\\")
            after = _authority(u, rest)
            if after is None:
                return None
            path, query, fragment = _split_tail(after)
            return _finish(u, path, query, fragment, encoding)
        if rest.startswith("//"):
            after = _authority(u, rest[2:])
            if after is None:
                return None
            path, query, fragment = _split_tail(after)
            return _finish(u, path, query, fragment, encoding)
        # An opaque path: javascript:… · mailto:… · data:…
        path, query, fragment = _split_tail(rest)
        u.opaque = _encode(path, frozenset())
        if query is not None:
            u.query = _encode(query, _QUERY_SET)
        if fragment is not None:
            u.fragment = _encode(fragment, _FRAGMENT_SET)
        return u
    if base is None:
        return None
    return _relative(text, base, encoding)


def _relative(text: str, base: Url, encoding: str) -> Optional[Url]:
    if base.opaque is not None:
        if text.startswith("#"):
            u = base.copy()
            u.fragment = _encode(text[1:], _FRAGMENT_SET)
            return u
        return None
    u = Url()
    u.scheme = base.scheme
    seps = ("/", "\\") if base.special else ("/",)
    if len(text) >= 2 and text[0] in seps and text[1] in seps:
        after = _authority(u, text[2:].lstrip("/\\") if base.special else text[2:])
        if after is None:
            return None
        path, query, fragment = _split_tail(after)
        return _finish(u, path, query, fragment, encoding)
    u.userinfo, u.host, u.port = base.userinfo, base.host, base.port
    if text == "":
        u.path, u.query = list(base.path), base.query
        return u
    if text.startswith("#"):
        u.path, u.query = list(base.path), base.query
        u.fragment = _encode(text[1:], _FRAGMENT_SET)
        return u
    if text.startswith("?"):
        u.path = list(base.path)
        _, query, fragment = _split_tail(text)
        if query is not None:
            u.query = _encode(query, _SPECIAL_QUERY_SET if u.special else _QUERY_SET,
                              encoding if u.special else "utf-8")
        if fragment is not None:
            u.fragment = _encode(fragment, _FRAGMENT_SET)
        return u
    path, query, fragment = _split_tail(text)
    if path[:1] in seps:
        return _finish(u, path, query, fragment, encoding)
    return _finish(u, path, query, fragment, encoding, start=base.path[:-1])


def resolve(text: str, base: str, encoding: str = "utf-8") -> Optional[str]:
    """`text` resolved against the absolute address `base`, serialized — or None when it cannot be parsed."""
    b = parse(base)
    if b is None:
        return None
    u = parse(text, b, encoding)
    return None if u is None else serialize(u)


def normalize(address: str) -> Optional[str]:
    """An absolute address as the browser would show it (`location.href`), or None."""
    u = parse(address)
    return None if u is None else serialize(u)
