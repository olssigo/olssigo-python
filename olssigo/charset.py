"""Bytes to text, picking the character encoding the way a browser does.

Order: byte-order mark, Content-Type `charset`, `<meta charset>`, the map's charset from scan time, then UTF-8.
"""

from __future__ import annotations

import codecs
import re
from typing import Mapping, Optional, Tuple

# WHATWG Encoding Standard label → Python codec. Labels are matched trimmed and lower-cased.
_LABELS = {}
for _codec, _names in {
    "utf-8": "unicode-1-1-utf-8 unicode11utf8 unicode20utf8 utf-8 utf8 x-unicode20utf8",
    "cp949": ("cseuckr csksc56011987 euc-kr iso-ir-149 korean ks_c_5601-1987 ks_c_5601-1989 ksc5601 ksc_5601 "
              "windows-949"),
    "cp932": "csshiftjis ms932 ms_kanji shift-jis shift_jis sjis windows-31j x-sjis",
    "euc_jp": "cseucpkdfmtjapanese euc-jp x-euc-jp",
    "iso2022_jp": "csiso2022jp iso-2022-jp",
    "gb18030": "chinese csgb2312 csiso58gb231280 gb2312 gb_2312 gb_2312-80 gbk iso-ir-58 x-gbk gb18030",
    "big5hkscs": "big5 big5-hkscs cn-big5 csbig5 x-x-big5",
    "cp1252": "ansi_x3.4-1968 ascii cp1252 cp819 csisolatin1 ibm819 iso-8859-1 iso-ir-100 iso8859-1 iso88591 "
              "iso_8859-1 iso_8859-1:1987 l1 latin1 us-ascii windows-1252 x-cp1252",
    "cp1250": "cp1250 windows-1250 x-cp1250",
    "cp1251": "cp1251 windows-1251 x-cp1251",
    "cp1253": "cp1253 windows-1253 x-cp1253",
    "cp1254": "cp1254 csisolatin5 iso-8859-9 iso-ir-148 iso8859-9 iso88599 iso_8859-9 iso_8859-9:1989 l5 latin5 "
              "windows-1254 x-cp1254",
    "cp1255": "cp1255 windows-1255 x-cp1255",
    "cp1256": "cp1256 windows-1256 x-cp1256",
    "cp1257": "cp1257 windows-1257 x-cp1257",
    "cp1258": "cp1258 windows-1258 x-cp1258",
    "cp874": "dos-874 iso-8859-11 iso8859-11 iso885911 tis-620 windows-874",
    "iso8859_2": "csisolatin2 iso-8859-2 iso-ir-101 iso8859-2 iso88592 iso_8859-2 iso_8859-2:1987 l2 latin2",
    "iso8859_3": "csisolatin3 iso-8859-3 iso-ir-109 iso8859-3 iso88593 iso_8859-3 iso_8859-3:1988 l3 latin3",
    "iso8859_4": "csisolatin4 iso-8859-4 iso-ir-110 iso8859-4 iso88594 iso_8859-4 iso_8859-4:1988 l4 latin4",
    "iso8859_5": "csisolatincyrillic cyrillic iso-8859-5 iso-ir-144 iso8859-5 iso88595 iso_8859-5 iso_8859-5:1988",
    "iso8859_6": "arabic asmo-708 csiso88596e csiso88596i csisolatinarabic ecma-114 iso-8859-6 iso-8859-6-e "
                 "iso-8859-6-i iso-ir-127 iso8859-6 iso88596 iso_8859-6 iso_8859-6:1987",
    "iso8859_7": "csisolatingreek ecma-118 elot_928 greek greek8 iso-8859-7 iso-ir-126 iso8859-7 iso88597 "
                 "iso_8859-7 iso_8859-7:1987 sun_eu_greek",
    "iso8859_8": "csiso88598e csisolatinhebrew hebrew iso-8859-8 iso-8859-8-e iso-ir-138 iso8859-8 iso88598 "
                 "iso_8859-8 iso_8859-8:1988 visual csiso88598i iso-8859-8-i logical",
    "iso8859_10": "csisolatin6 iso-8859-10 iso-ir-157 iso8859-10 iso885910 l6 latin6",
    "iso8859_13": "iso-8859-13 iso8859-13 iso885913",
    "iso8859_14": "iso-8859-14 iso8859-14 iso885914",
    "iso8859_15": "csisolatin9 iso-8859-15 iso8859-15 iso885915 iso_8859-15 l9",
    "iso8859_16": "iso-8859-16",
    "koi8_r": "cskoi8r koi koi8 koi8-r koi8_r",
    "koi8_u": "koi8-ru koi8-u",
    "mac_roman": "csmacintosh mac macintosh x-mac-roman",
    "mac_cyrillic": "x-mac-cyrillic x-mac-ukrainian",
    "utf-16-le": "csunicode iso-10646-ucs-2 ucs-2 unicode unicodefeff utf-16 utf-16le",
    "utf-16-be": "unicodefffe utf-16be",
}.items():
    for _name in _names.split():
        _LABELS[_name] = _codec


#: The browser's name for the encodings the SDK meets most (`document.characterSet`).
NAMES = {"utf-8": "UTF-8", "cp949": "EUC-KR", "cp932": "Shift_JIS", "euc_jp": "EUC-JP", "iso2022_jp": "ISO-2022-JP",
         "gb18030": "GBK", "big5hkscs": "Big5", "cp1252": "windows-1252", "utf-16-le": "UTF-16LE",
         "utf-16-be": "UTF-16BE"}


def name_of(codec: str) -> str:
    """The browser's name for a codec this module chose."""
    return NAMES.get(codec, codec)


def codec_of(label: Optional[str]) -> Optional[str]:
    """The Python codec for an encoding label, or None for a label the browser does not know."""
    if not isinstance(label, str):
        return None
    return _LABELS.get(label.strip(" \t\n\f\r\"'").lower())


_HEADER_CHARSET = re.compile(r"""charset\s*=\s*["']?([^"';,\s]+)""", re.I)
_META = re.compile(rb"<meta\b([^>]*)>", re.I)
_META_CHARSET = re.compile(rb"""\bcharset\s*=\s*["']?\s*([^"'\s;/>]+)""", re.I)
_BODY = re.compile(rb"<body\b", re.I)
#: How far the document is searched for `<meta charset>`: the first 1024 bytes, or up to `<body` if that is later
#: (the browser keeps looking while it is still in the document head).
PRESCAN_BYTES = 1024


def header_charset(headers: Optional[Mapping[str, str]]) -> Optional[str]:
    if not headers:
        return None
    for name, value in headers.items():
        if isinstance(name, str) and name.lower() == "content-type" and isinstance(value, str):
            m = _HEADER_CHARSET.search(value)
            return m.group(1) if m else None
    return None


_ATTR = re.compile(rb"""([^\s=/>]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s>]+))?""")


def meta_charset(data: bytes) -> Optional[str]:
    """`<meta charset=…>`, or `<meta http-equiv="Content-Type" content="…; charset=…">`, near the top."""
    body = _BODY.search(data)
    end = max(PRESCAN_BYTES, body.start() if body else PRESCAN_BYTES)
    for m in _META.finditer(data[:end]):
        attrs = {}
        for a in _ATTR.finditer(m.group(1)):
            name = a.group(1).lower()
            if name not in attrs:
                attrs[name] = (a.group(2) or b"").strip(b"\"'")
        if b"charset" in attrs and attrs[b"charset"].strip():
            return attrs[b"charset"].strip().decode("latin-1")
        if attrs.get(b"http-equiv", b"").strip().lower() == b"content-type" and b"content" in attrs:
            found = _META_CHARSET.search(attrs[b"content"])
            if found:
                return found.group(1).decode("latin-1")
    return None


def decode(data: bytes, headers: Optional[Mapping[str, str]] = None,
           map_charset: Optional[str] = None) -> Tuple[str, str]:
    """(text, codec). Never raises; undecodable bytes become U+FFFD."""
    if data.startswith(codecs.BOM_UTF8):
        return data[3:].decode("utf-8", "replace"), "utf-8"
    if data.startswith(codecs.BOM_UTF16_LE):
        return data[2:].decode("utf-16-le", "replace"), "utf-16-le"
    if data.startswith(codecs.BOM_UTF16_BE):
        return data[2:].decode("utf-16-be", "replace"), "utf-16-be"
    codec = codec_of(header_charset(headers))
    if codec is None:
        codec = codec_of(meta_charset(data))
        # A document cannot declare itself UTF-16 from inside; the browser reads that as UTF-8.
        if codec in ("utf-16-le", "utf-16-be"):
            codec = "utf-8"
    if codec is None:
        codec = codec_of(map_charset)
    if codec is None:
        codec = "utf-8"
    return data.decode(codec, "replace"), codec


def query_encoding(codec: str) -> str:
    """The encoding a page uses for non-ASCII characters in its link queries (UTF-16 pages use UTF-8)."""
    return "utf-8" if codec.startswith("utf-16") else codec
