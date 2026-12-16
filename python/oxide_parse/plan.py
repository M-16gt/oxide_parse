"""Execution drivers (`Plan`, `Session`), schema validation, and HTML utilities (`distill`, `markdown`).

`Plan` compiles an extraction schema once in Rust and exposes synchronous, async, and Rayon batch execution APIs
with the GIL released during native parsing and extraction.

Examples:
    >>> from oxide_parse import T, compile
    >>> plan = compile({"h1": T.css("h1").text().strip()}, backend="auto")
    >>> plan.engine, plan.extract("<h1> Hello </h1>")
    ('stream', {'h1': 'Hello'})
"""
from __future__ import annotations

import asyncio
import codecs
import csv
import inspect
import io
import json
import os
import pathlib
import re
import warnings
import zlib
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Literal, Optional, Sequence, Tuple, Union, overload

from .decompile import decompile
from .expr import to_ir
from .formats import FORMATS
from .integrations import Integration, MissingIntegrationError, _lock_ir, _pack, _resolve, _unwrap

Backend = Union[Literal["html", "auto", "stream", "lite", "scraper", "json", "xml"], str]


class _FetchReplay:
    """Record fetch outcomes by `(request, occurrence)` so retries replay without merging distinct calls."""

    def __init__(self, fn: Optional[Callable[..., Any]], *, dedup: bool = False) -> None:
        self._fn = fn
        self._dedup = dedup
        self._tape: Dict[str, List[Tuple[Any, Optional[Exception]]]] = {}

    def pass_fetcher(self) -> Optional[Callable[..., Any]]:
        if self._fn is None:
            return None
        cursors: Dict[str, int] = {}
        fn = self._fn
        dedup = self._dedup
        tape = self._tape

        def _cached(**req: Any) -> Any:
            key = json.dumps(req, sort_keys=True, default=str)
            bucket = tape.setdefault(key, [])
            idx = 0 if dedup else cursors.get(key, 0)
            cursors[key] = idx + 1
            if idx == len(bucket):
                try:
                    value = fn(**req)
                except Exception as exc:
                    # Failed calls also consume an occurrence, even under on_error="null".
                    bucket.append((None, exc))
                    raise
                bucket.append((value, None))
                return value
            value, error = bucket[idx]
            if error is not None:
                raise error.with_traceback(None)
            return value

        return _cached


class OxideParseFallbackWarning(UserWarning):
    """Warning emitted when `backend="auto"` falls back from `stream` to a DOM engine."""

try:  # the Rust extension; the DSL/IR/decompiler work without it
    from . import _core
    OxideParseError = _core.OxideParseError
except ImportError:  # pragma: no cover
    _core = None  # type: ignore[assignment]  # Allow the DSL without the optional native module.

    class OxideParseError(Exception):  # type: ignore[no-redef]
        """Exception raised for compilation, extraction, and session errors."""

_OFFLOAD_BYTES = 64 * 1024

_META_CHARSET_RE = re.compile(
    rb"""<meta\b[^>]*?(?:charset\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"';>]+))|http-equiv\s*=\s*(?:"content-type"|'content-type'|content-type)\b[^>]*?content\s*=\s*(?:"[^"]*?charset\s*=\s*([^"';\s]+)|'[^']*?charset\s*=\s*([^';\s]+)|[^\s>]*?charset\s*=\s*([^\s"';>]+)))""",
    re.IGNORECASE,
)
_XML_ENCODING_RE = re.compile(rb"""<\?xml\b[^>]*encoding\s*=\s*(?:"([^"]+)"|'([^']+)')""", re.IGNORECASE)
_HTML_COMMENT_RE = re.compile(rb"<!--.*?-->", re.DOTALL)
_CT_CHARSET_RE = re.compile(r"charset\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s;,]+))", re.IGNORECASE)
_META_TAG_HINT_RE = re.compile(rb"<\s*(?:meta\b|\?xml\b)", re.IGNORECASE)
_UTF8_NAMES = {"utf-8", "utf8", "utf_8", "unicode-1-1-utf-8"}
# WHATWG Encoding Standard mappings relevant to HTML/web documents.
_WHATWG_ALIASES: Dict[str, Optional[str]] = {
    "iso-8859-1": "windows-1252",
    "iso8859-1": "windows-1252",
    "iso_8859-1": "windows-1252",
    "iso_8859-1:1987": "windows-1252",
    "latin1": "windows-1252",
    "latin-1": "windows-1252",
    "l1": "windows-1252",
    "us-ascii": "windows-1252",
    "ascii": "windows-1252",
    "ansi_x3.4-1968": "windows-1252",
    "cp819": "windows-1252",
    "ibm819": "windows-1252",
    "x-cp1252": "windows-1252",
    "shift-jis": "cp932",
    "shift_jis": "cp932",
    "sjis": "cp932",
    "ms_kanji": "cp932",
    "x-sjis": "cp932",
    "x-mac-roman": "mac_roman",
    "macintosh": "mac_roman",
    "mac": "mac_roman",
    "utf-8": "utf-8",
    "utf8": "utf-8",
    "utf_8": "utf-8",
    "utf-16": "utf-16",
    "utf-16le": "utf-16-le",
    "utf-16be": "utf-16-be",
    "iso-2022-kr": None,
    "csiso2022kr": None,
    "hz-gb-2312": None,
    "replacement": None,
    "x-user-defined": None,
}

# Python codecs that WHATWG does not support. Honouring them lets an attacker-controlled `<meta charset>`,
# `Content-Type` or XML declaration smuggle markup that is invisible in raw bytes (`+ADw-script+AD4-` in UTF-7,
# `\u003cscript\u003e` in unicode_escape) past any sanitizer looking at the undecoded payload.
_UNSAFE_CODEC_NAMES = frozenset(
    {
        "utf-7",
        "utf_7",
        "utf7",
        "unicode-1-1-utf-7",
        "unicode_escape",
        "unicode-escape",
        "raw_unicode_escape",
        "raw-unicode-escape",
        "punycode",
        "idna",
        "undefined",
        "mbcs",
        "oem",
        "rot_13",
        "rot13",
        "base64_codec",
        "base64",
        "hex_codec",
        "hex",
        "bz2_codec",
        "bz2",
        "zlib_codec",
        "zlib",
        "uu_codec",
        "uu",
        "quopri_codec",
        "quopri",
    }
)


def _resolve_codec(label: Optional[str], *, allow_sig: bool = False) -> Optional[str]:
    if not label:
        return None
    norm = label.strip().lower()
    if not norm:
        return None
    if allow_sig and norm == "utf-8-sig":
        return "utf-8-sig"
    if norm in _WHATWG_ALIASES:
        mapped = _WHATWG_ALIASES[norm]
        if mapped is None:
            return None
        norm = mapped
    elif norm in ("iso-8859-9", "latin5"):
        norm = "cp1254"
    elif norm in ("iso-8859-11", "tis-620", "windows-874", "dos-874"):
        norm = "cp874"
    elif norm in ("gbk", "gb2312", "x-gbk"):
        norm = "gb18030"
    elif norm in ("ks_c_5601-1987", "korean", "euc-kr", "cseuckr"):
        norm = "cp949"
    if norm in _UNSAFE_CODEC_NAMES:
        return None
    try:
        info = codecs.lookup(norm)
    except LookupError:
        return None
    if info.name in _UNSAFE_CODEC_NAMES or not getattr(info, "_is_text_encoding", True):
        return None
    return norm


def _charset_from_content_type(content_type: Optional[str]) -> Optional[str]:
    if not content_type:
        return None
    m = _CT_CHARSET_RE.search(content_type)
    if not m:
        return None
    return (m.group(1) or m.group(2) or m.group(3) or "").strip() or None


def _detect_bom_encoding(head: bytes) -> Optional[str]:
    if head.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    # BOM-less UTF-16 heuristic when document starts with ASCII markup in 16-bit code units.
    if len(head) >= 4:
        if head[0] == 0 and head[1] in (0x3C, 0x20, 0x0A, 0x0D, 0x09) and head[2] == 0:
            return "utf-16-be"
        if head[1] == 0 and head[0] in (0x3C, 0x20, 0x0A, 0x0D, 0x09) and head[3] == 0:
            return "utf-16-le"
    return None


def _detect_html_encoding(
    head: bytes,
    *,
    encoding: Optional[str] = None,
    content_type: Optional[str] = None,
) -> Optional[str]:
    bom = _detect_bom_encoding(head)
    if bom is not None:
        return bom
    explicit = _resolve_codec(encoding, allow_sig=True)
    if explicit is not None:
        return explicit
    ct_enc = _resolve_codec(_charset_from_content_type(content_type))
    if ct_enc is not None:
        return ct_enc
    if _META_TAG_HINT_RE.search(head):
        cleaned = _HTML_COMMENT_RE.sub(b" ", head)
        for m in _META_CHARSET_RE.finditer(cleaned):
            raw = next((g for g in m.groups() if g), None)
            if raw:
                resolved = _resolve_codec(raw.decode("ascii", errors="ignore"))
                if resolved is not None:
                    # WHATWG spec: a meta-declared UTF-16 label on an ASCII-readable byte stream maps to UTF-8.
                    if resolved in ("utf-16", "utf-16-le", "utf-16-be"):
                        return "utf-8"
                    return resolved
        xm = _XML_ENCODING_RE.search(cleaned)
        if xm:
            raw_x = xm.group(1) or xm.group(2)
            if raw_x:
                resolved = _resolve_codec(raw_x.decode("ascii", errors="ignore"))
                if resolved is not None:
                    return resolved
    return None


def _bytes_need_python_decode(raw: bytes, encoding: Optional[str] = None, content_type: Optional[str] = None) -> bool:
    head = raw[:2048]
    if _detect_bom_encoding(head) is not None:
        return True
    if _resolve_codec(encoding, allow_sig=True) is not None:
        return True
    ct_enc = _resolve_codec(_charset_from_content_type(content_type))
    if ct_enc is not None and ct_enc != "utf-8":
        return True
    detected = _detect_html_encoding(head)
    return detected is not None and detected.lower() not in _UTF8_NAMES


def decode_html(
    data: "str | bytes | bytearray",
    encoding: Optional[str] = None,
    content_type: Optional[str] = None,
) -> str:
    """Decode HTML bytes using BOM, explicit `encoding`, HTTP `Content-Type`, or `<meta charset>`.

    Falls back to UTF-8 with replacement characters when no charset hint is declared or when a declared charset
    name is unknown, disallowed under WHATWG encoding rules (such as UTF-7), or not a text encoding.

    Args:
        data: HTML text or raw bytes (`str`, `bytes`, or `bytearray`).
        encoding: Optional explicit character encoding override (e.g., `"windows-1251"`).
        content_type: Optional HTTP `Content-Type` header string (e.g., `"text/html; charset=windows-1251"`).

    Returns:
        Decoded HTML string.

    Raises:
        TypeError: If `data` is not `str`, `bytes`, or `bytearray`.

    Examples:
        >>> from oxide_parse import decode_html
        >>> decode_html('<meta charset="windows-1251"><p>Привет</p>'.encode("windows-1251"))
        '<meta charset="windows-1251"><p>Привет</p>'
        >>> decode_html(b"<p>Hi</p>", content_type="text/html; charset=utf-8")
        '<p>Hi</p>'
    """
    if isinstance(data, str):
        return data
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError(f"decode_html() expects str, bytes, or bytearray, got {type(data).__name__}")
    raw = bytes(data)
    enc = _detect_html_encoding(raw[:2048], encoding=encoding, content_type=content_type) or "utf-8"
    try:
        return raw.decode(enc, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


# --- PDF extraction limits (hostile PDFs must cost O(input), never O(input^2) or O(2^n) memory) ---------------------
_PDF_MAX_INPUT_BYTES = 128 * 1024 * 1024
_PDF_MAX_STREAMS = 20_000
_PDF_MAX_STREAM_BYTES = 64 * 1024 * 1024
_PDF_MAX_TOTAL_BYTES = 128 * 1024 * 1024
_PDF_MAX_CMAP_ENTRIES = 65_536
_PDF_MAX_CMAP_HEX_DIGITS = 8
_PDF_MAX_TOKENS = 65_536
_PDF_HEADER_WINDOW = 4096
_PDF_HEX_PAIR_RE = re.compile(rb"<([0-9A-Fa-f]+)>")
_PDF_CMAP_TOKEN_RE = re.compile(rb"<([0-9A-Fa-f]+)>|(\[)|(\])")


def _pdf_limit_error(what: str, limit: int) -> ValueError:
    return ValueError(f"extract_pdf_text(): {what} exceeds the {limit}-byte/entry safety limit")


def _pdf_iter_streams(raw: bytes) -> List[Tuple[bytes, bytes]]:
    """Return `(dictionary, payload)` for every `stream ... endstream` using linear `bytes.find`."""
    out: List[Tuple[bytes, bytes]] = []
    pos = 0
    while True:
        k = raw.find(b"stream", pos)
        if k < 0:
            break
        s = k + 6
        if k > 0 and (65 <= raw[k - 1] <= 90 or 97 <= raw[k - 1] <= 122):
            pos = s
            continue
        if raw.startswith(b"\r\n", s):
            s += 2
        elif raw[s : s + 1] in (b"\n", b"\r"):
            s += 1
        else:
            pos = s
            continue
        e = raw.find(b"endstream", s)
        if e < 0:
            break
        lo = max(pos, k - _PDF_HEADER_WINDOW)
        hs = raw.rfind(b"<<", lo, k)
        seg = raw[hs:k].rstrip() if hs >= 0 else b""
        header = seg if seg.endswith(b">>") else b""
        if not header and b">>" in raw[s:e]:
            # Likely a spurious `stream\n` inside comments or content before the real object dictionary.
            pos = s
            continue
        payload = raw[s:e]
        for eol in (b"\r\n", b"\n", b"\r"):
            if payload.endswith(eol):
                payload = payload[: -len(eol)]
                break
        out.append((header, payload))
        if len(out) > _PDF_MAX_STREAMS:
            raise _pdf_limit_error("number of streams", _PDF_MAX_STREAMS)
        pos = e + 9
    return out


def _pdf_inflate(payload: bytes, budget: int) -> Optional[bytes]:
    """Bounded FlateDecode: never materialize more than `budget` bytes (zip-bomb guard)."""
    d = zlib.decompressobj()
    try:
        data = d.decompress(payload, budget + 1)
    except zlib.error:
        return None
    if len(data) > budget or d.unconsumed_tail:
        raise _pdf_limit_error("decompressed stream size", budget)
    return data


def _pdf_hex_to_str(hex_bytes: str) -> str:
    raw = bytes.fromhex(hex_bytes if len(hex_bytes) % 2 == 0 else f"0{hex_bytes}")
    if len(raw) >= 2 and len(raw) % 2 == 0:
        return raw.decode("utf-16-be", errors="replace")
    return raw.decode("latin-1", errors="replace")


def _pdf_cmap_blocks(chunk: bytes, begin: bytes, end: bytes) -> List[bytes]:
    blocks: List[bytes] = []
    pos = 0
    while True:
        b = chunk.find(begin, pos)
        if b < 0:
            break
        b += len(begin)
        e = chunk.find(end, b)
        if e < 0:
            break
        blocks.append(chunk[b:e])
        pos = e + len(end)
    return blocks


def _pdf_cmap_put(cmap: Dict[int, Tuple[int, str]], code: int, width: int, text: str) -> None:
    if code not in cmap and len(cmap) >= _PDF_MAX_CMAP_ENTRIES:
        raise _pdf_limit_error("ToUnicode CMap entry count", _PDF_MAX_CMAP_ENTRIES)
    cmap[code] = (width, text)


def _pdf_parse_cmap(chunk: bytes, cmap: Dict[int, Tuple[int, str]]) -> None:
    for block in _pdf_cmap_blocks(chunk, b"beginbfchar", b"endbfchar"):
        tokens = _PDF_HEX_PAIR_RE.findall(block)
        for i in range(0, len(tokens) - 1, 2):
            if len(tokens[i]) > _PDF_MAX_CMAP_HEX_DIGITS:
                continue
            src_hex = tokens[i].decode("ascii")
            _pdf_cmap_put(cmap, int(src_hex, 16), len(src_hex), _pdf_hex_to_str(tokens[i + 1].decode("ascii")))
    for block in _pdf_cmap_blocks(chunk, b"beginbfrange", b"endbfrange"):
        toks = [(m.group(1), m.group(2), m.group(3)) for m in _PDF_CMAP_TOKEN_RE.finditer(block)]
        i = 0
        while i + 2 < len(toks):
            a, b, c = toks[i], toks[i + 1], toks[i + 2]
            if a[0] is None or b[0] is None or len(a[0]) > _PDF_MAX_CMAP_HEX_DIGITS or len(b[0]) > _PDF_MAX_CMAP_HEX_DIGITS:
                i += 1
                continue
            start_hex, start, end = a[0].decode("ascii"), int(a[0], 16), int(b[0], 16)
            width = len(start_hex)
            if c[0] is not None:  # <start> <end> <dst>
                i += 3
                if end < start or end - start > 4096:
                    continue
                base_val = int(c[0], 16)
                for offset in range(end - start + 1):
                    cp = base_val + offset
                    _pdf_cmap_put(cmap, start + offset, width, chr(cp) if cp <= 0x10FFFF else "\ufffd")
            elif c[1] is not None:  # <start> <end> [ <dst> <dst> ... ]
                j = i + 3
                dsts: List[bytes] = []
                while j < len(toks) and toks[j][2] is None:
                    if toks[j][0] is not None:
                        dsts.append(toks[j][0])
                    j += 1
                i = j + 1
                if end < start or end - start > 4096:
                    continue
                for offset, h in enumerate(dsts):
                    if start + offset > end:
                        break
                    _pdf_cmap_put(cmap, start + offset, width, _pdf_hex_to_str(h.decode("ascii")))
            else:
                i += 1


def _pdf_decode_literal(raw: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(raw)
    escapes = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}
    while i < n:
        ch = raw[i]
        if ch == 92 and i + 1 < n:  # backslash
            nxt = raw[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
            elif nxt in (40, 41, 92):
                out.append(nxt)
                i += 2
            elif 48 <= nxt <= 55:
                end = min(i + 4, n)
                oct_digits = bytes(b for b in raw[i + 1 : end] if 48 <= b <= 55)
                if not oct_digits:
                    out.append(nxt)
                    i += 2
                else:
                    out.append(int(oct_digits, 8) & 0xFF)
                    i += 1 + len(oct_digits)
            elif nxt in (10, 13):
                i += 3 if (nxt == 13 and i + 2 < n and raw[i + 2] == 10) else 2
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(ch)
            i += 1
    data = bytes(out)
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="replace")
    return data.decode("cp1252", errors="replace")


def _pdf_decode_hex_token(hex_str: str, cmap: Dict[int, Tuple[int, str]]) -> str:
    clean = re.sub(r"\s+", "", hex_str)
    if not clean:
        return ""
    if cmap:
        widths = sorted({w for w, _ in cmap.values()}, reverse=True)
        out: List[str] = []
        pos = 0
        matched_any = False
        while pos < len(clean):
            hit = None
            for w in widths:
                if pos + w <= len(clean):
                    code = int(clean[pos : pos + w], 16)
                    entry = cmap.get(code)
                    if entry is not None and entry[0] == w:
                        hit = (w, entry[1])
                        break
            if hit is not None:
                out.append(hit[1])
                pos += hit[0]
                matched_any = True
            else:
                step = 2 if pos + 2 <= len(clean) else len(clean) - pos
                code = int(clean[pos : pos + step], 16)
                out.append(chr(code) if 32 <= code <= 126 else "")
                pos += step
        if matched_any:
            return "".join(out)
    raw = bytes.fromhex(clean if len(clean) % 2 == 0 else f"{clean}0")
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    if len(raw) >= 2 and len(raw) % 2 == 0 and any(raw[i] == 0 for i in range(0, len(raw), 2)):
        return raw.decode("utf-16-be", errors="replace")
    return raw.decode("cp1252", errors="replace")


def _pdf_scan_text_ops(stream_bytes: bytes, cmap: Dict[int, Tuple[int, str]]) -> List[str]:
    lines: List[str] = []
    cur: List[str] = []
    tokens: List[Tuple[str, Any]] = []
    i = 0
    n = len(stream_bytes)
    while i < n:
        c = stream_bytes[i]
        if c <= 32:
            i += 1
            continue
        if c == 37:  # % comment
            nl = stream_bytes.find(b"\n", i)
            i = n if nl < 0 else nl + 1
            continue
        if len(tokens) >= _PDF_MAX_TOKENS:
            tokens.clear()
        if c == 40:  # ( literal string )
            depth = 1
            j = i + 1
            while j < n and depth > 0:
                b = stream_bytes[j]
                if b == 92:
                    j += 2
                    continue
                if b == 40:
                    depth += 1
                elif b == 41:
                    depth -= 1
                j += 1
            tokens.append(("str", _pdf_decode_literal(stream_bytes[i + 1 : max(i + 1, j - 1)])))
            i = j
            continue
        if c == 60:
            if i + 1 < n and stream_bytes[i + 1] == 60:
                tokens.append(("sym", "<<"))
                i += 2
                continue
            end = stream_bytes.find(b">", i + 1)
            if end < 0:
                break
            tokens.append(("str", _pdf_decode_hex_token(stream_bytes[i + 1 : end].decode("ascii", errors="ignore"), cmap)))
            i = end + 1
            continue
        if c == 91:  # [
            tokens.append(("sym", "["))
            i += 1
            continue
        if c == 93:  # ]
            tokens.append(("sym", "]"))
            i += 1
            continue
        if c == 47:  # /Name
            j = i + 1
            while j < n and stream_bytes[j] > 32 and stream_bytes[j] not in b"()<>[]/%":
                j += 1
            tokens.append(("name", stream_bytes[i:j].decode("latin-1")))
            i = j
            continue
        j = i
        while j < n and stream_bytes[j] > 32 and stream_bytes[j] not in b"()<>[]/%":
            j += 1
        if j == i:
            i += 1
            continue
        word = stream_bytes[i:j].decode("latin-1")
        if word == "Tj":
            if tokens and tokens[-1][0] == "str":
                cur.append(tokens[-1][1])
            tokens.clear()
        elif word == "TJ":
            if tokens and tokens[-1] == ("sym", "]"):
                try:
                    open_idx = len(tokens) - 1 - tokens[::-1].index(("sym", "["))
                except ValueError:
                    open_idx = -1
                if open_idx >= 0:
                    for kind, val in tokens[open_idx + 1 : -1]:
                        if kind == "str":
                            cur.append(val)
                        elif kind == "num" and val < -120 and cur and not cur[-1].endswith(" "):
                            cur.append(" ")
            tokens.clear()
        elif word in ("'", '"'):
            if cur:
                lines.append("".join(cur))
                cur.clear()
            if tokens and tokens[-1][0] == "str":
                cur.append(tokens[-1][1])
            tokens.clear()
        elif word in ("T*", "Td", "TD", "Tm", "ET"):
            if cur:
                lines.append("".join(cur))
                cur.clear()
            tokens.clear()
        else:
            try:
                tokens.append(("num", float(word)))
            except ValueError:
                tokens.append(("sym", word))
        i = j
    if cur:
        lines.append("".join(cur))
    return [ln for ln in (s.strip() for s in lines) if ln]


def extract_pdf_text(
    source: Union[str, os.PathLike[str], bytes, bytearray, Any],
    *,
    ocr: Optional[Callable[[bytes], str]] = None,
    allow_paths: bool = True,
) -> str:
    """Extract readable text from a PDF document, invoking `ocr(pdf_bytes)` when no embedded text is present.

    Supports uncompressed and `FlateDecode` PDF content streams as well as `ToUnicode` CMap tables, literal
    PDF strings, and UTF-16BE / hex glyph strings without external dependencies. Enforces linear scanning and
    resource caps (128 MiB input, 20,000 streams, 64 MiB per decompressed stream, 128 MiB total decompressed,
    65,536 CMap entries).

    Args:
        source: Raw PDF `bytes`/`bytearray`, filesystem path (`str`/`PathLike`), or binary stream supporting `.read(size)`.
        ocr: Optional OCR fallback callback invoked with the raw PDF bytes when embedded text is empty.
        allow_paths: When `False`, reject `str`/`PathLike` filesystem path inputs (pass raw `bytes` or streams when
            handling untrusted inputs to avoid path probing).

    Returns:
        Extracted Unicode text joined with newlines.

    Raises:
        TypeError: If `source` is unsupported or `ocr` returns a non-string object.
        ValueError: If the payload does not start with a `%PDF-` header, exceeds a safety limit, or
            `allow_paths=False` receives a filesystem path.

    Examples:
        >>> from oxide_parse import extract_pdf_text
        >>> pdf = b"%PDF-1.4\\n1 0 obj\\n<< /Length 36 >>\\nstream\\nBT /F1 12 Tf (Hello PDF) Tj ET\\nendstream\\nendobj\\n%%EOF"
        >>> extract_pdf_text(pdf)
        'Hello PDF'
    """
    if isinstance(source, (bytes, bytearray)):
        if len(source) > _PDF_MAX_INPUT_BYTES:
            raise _pdf_limit_error("input size", _PDF_MAX_INPUT_BYTES)
        raw = bytes(source)
    elif isinstance(source, (str, os.PathLike)):
        if isinstance(source, str) and source.startswith("%PDF-"):
            if len(source) > _PDF_MAX_INPUT_BYTES:
                raise _pdf_limit_error("input size", _PDF_MAX_INPUT_BYTES)
            raw = source.encode("latin-1", errors="replace")
        elif not allow_paths:
            raise ValueError("extract_pdf_text(): filesystem paths are disabled when allow_paths=False")
        else:
            path = pathlib.Path(source)
            limit = _PDF_MAX_INPUT_BYTES
            size_hint = max(0, path.stat().st_size)
            if size_hint > limit:
                raise _pdf_limit_error("input size", limit)
            with path.open("rb") as pdf_file:
                # Size the ordinary read to the file, not to the much larger cap.
                raw = pdf_file.read(size_hint + 1)
                if len(raw) > size_hint:
                    # If metadata was stale, read the rest without exceeding the budget.
                    remaining = limit + 1 - len(raw)
                    chunks = [raw]
                    while remaining:
                        chunk = pdf_file.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        remaining -= len(chunk)
                    if remaining == 0:
                        raise _pdf_limit_error("input size", limit)
                    raw = b"".join(chunks)
    elif hasattr(source, "read"):
        # Never retry with unbounded read(), even on a TypeError from the reader.
        # A short read is not necessarily EOF (e.g. a buffered network stream).
        buffer = io.BytesIO()
        while True:
            count = min(1024 * 1024, _PDF_MAX_INPUT_BYTES + 1 - buffer.tell())
            chunk = source.read(count)
            if not isinstance(chunk, (bytes, bytearray, str)):
                raise TypeError("extract_pdf_text() requires a stream with read(size) returning bytes or text")
            if not chunk:
                break
            if len(chunk) > count or buffer.tell() + len(chunk) > _PDF_MAX_INPUT_BYTES:
                raise _pdf_limit_error("input size", _PDF_MAX_INPUT_BYTES)
            buffer.write(chunk.encode("latin-1", errors="replace") if isinstance(chunk, str) else chunk)
        raw = buffer.getvalue()
    else:
        raise TypeError(f"extract_pdf_text() expects bytes, path, or binary stream, got {type(source).__name__}")

    if len(raw) > _PDF_MAX_INPUT_BYTES:
        raise _pdf_limit_error("input size", _PDF_MAX_INPUT_BYTES)
    if not raw.lstrip().startswith(b"%PDF-"):
        raise ValueError("extract_pdf_text(): invalid PDF payload (missing %PDF- header)")

    decompressed_streams: List[bytes] = []
    cmap: Dict[int, Tuple[int, str]] = {}
    total = 0
    for header, payload in _pdf_iter_streams(raw):
        if b"/FlateDecode" in header or b"/Fl" in header:
            inflated = _pdf_inflate(payload, min(_PDF_MAX_STREAM_BYTES, _PDF_MAX_TOTAL_BYTES - total))
            if inflated is None:
                continue
            payload = inflated
        total += len(payload)
        if total > _PDF_MAX_TOTAL_BYTES:
            raise _pdf_limit_error("total stream size", _PDF_MAX_TOTAL_BYTES)
        if b"beginbfchar" in payload or b"beginbfrange" in payload:
            _pdf_parse_cmap(payload, cmap)
        decompressed_streams.append(payload)

    extracted: List[str] = []
    for chunk in decompressed_streams:
        extracted.extend(_pdf_scan_text_ops(chunk, cmap))
    text = "\n".join(extracted).strip()
    if not text and ocr is not None:
        ocr_text = ocr(raw)
        if not isinstance(ocr_text, str):
            raise TypeError(f"extract_pdf_text(): ocr callback must return str, got {type(ocr_text).__name__}")
        return ocr_text
    return text


def _is_response_like(obj: Any) -> bool:
    return (
        not isinstance(obj, (dict, list, tuple, str, bytes, bytearray))
        and hasattr(obj, "headers")
        and (hasattr(obj, "content") or hasattr(obj, "text"))
    )


def _normalize_headers(raw_headers: Any) -> Dict[str, str]:
    items = raw_headers.items() if hasattr(raw_headers, "items") else raw_headers
    out: Dict[str, str] = {}
    for k, v in items:
        key = str(k).lower()
        val = str(v)
        out[key] = f"{out[key]}, {val}" if key in out else val
    return out


def _unpack_envelope(
    payload: Any,
    *,
    meta: Optional[dict] = None,
    encoding: Optional[str] = None,
    is_json: bool = False,
) -> Tuple[Any, Optional[dict]]:
    body: Any = payload
    resp_meta: Dict[str, Any] = {}
    resp_enc: Optional[str] = encoding

    if isinstance(payload, tuple) and len(payload) == 2 and isinstance(payload[1], dict):
        body, raw_meta = payload
        resp_meta = dict(raw_meta)
        if isinstance(resp_meta.get("headers"), dict):
            resp_meta["headers"] = _normalize_headers(resp_meta["headers"])
    elif _is_response_like(payload):
        norm_headers = _normalize_headers(payload.headers)
        resp_meta = {"headers": norm_headers}
        status = getattr(payload, "status_code", getattr(payload, "status", None))
        if status is not None:
            resp_meta["status"] = status
        url = getattr(payload, "url", None)
        if isinstance(url, str) and url:
            resp_meta["base_url"] = url
        raw_content = getattr(payload, "content", None)
        if isinstance(raw_content, (bytes, bytearray)):
            body = bytes(raw_content)
            if resp_enc is None:
                obj_enc = getattr(payload, "encoding", None)
                if isinstance(obj_enc, str) and obj_enc:
                    resp_enc = obj_enc
        else:
            body = payload.text

    merged_meta: Optional[dict]
    if resp_meta and meta:
        merged_meta = {**resp_meta, **meta}
    elif resp_meta:
        merged_meta = resp_meta
    else:
        merged_meta = meta

    headers = merged_meta.get("headers") if isinstance(merged_meta, dict) else None
    content_type = headers.get("content-type") if isinstance(headers, dict) else None

    if isinstance(body, (bytes, bytearray)):
        raw_bytes = bytes(body)
        if is_json:
            ct_enc = _detect_bom_encoding(raw_bytes[:4]) or _resolve_codec(resp_enc, allow_sig=True) or _resolve_codec(_charset_from_content_type(content_type))
            if ct_enc:
                body = raw_bytes.decode(ct_enc, errors="replace")
        elif _bytes_need_python_decode(raw_bytes, encoding=resp_enc, content_type=content_type):
            body = decode_html(raw_bytes, encoding=resp_enc, content_type=content_type)

    return body, merged_meta


def _need_core():
    if _core is None:
        raise ImportError("oxide_parse native extension is not built; run `maturin develop --release`")


_JSONL_BATCH_ROWS = 8192
_JSONL_BATCH_CHARS = 1024 * 1024
_JSONL_LINE_BREAK = re.compile(r"\r\n|[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]")


def _jsonl_text_lines(text: str) -> Iterable[str]:
    """Keep splitlines() semantics without allocating a second copy of every row at once."""
    start = 0
    # Search only around each chunk boundary. Consume CRLF as a single line break.
    while match := _JSONL_LINE_BREAK.search(text, start + _JSONL_BATCH_CHARS):
        yield from text[start:match.end()].splitlines()
        start = match.end()
    yield from text[start:].splitlines()


def _jsonl_batches(
    lines: Iterable[Union[str, bytes, bytearray]], encoding: str, validate_first: bool
) -> Iterable[Tuple[List[str], List[int]]]:
    """Bound the rows retained for Rayon, including streams with very wide records."""
    payloads: List[str] = []
    line_numbers: List[int] = []
    chars = 0
    for line_no, raw in enumerate(lines, 1):
        text = raw.decode(encoding, errors="replace") if isinstance(raw, (bytes, bytearray)) else raw
        payload = text.lstrip("\ufeff").strip()
        if not payload:
            continue
        if validate_first:
            # An input iterator may have side effects. Stop before reading past a syntax error.
            try:
                json.loads(payload)
            except ValueError as exc:
                raise OxideParseError(f"jsonl line {line_no}: {exc}") from exc
        payloads.append(payload)
        line_numbers.append(line_no)
        chars += len(payload)
        if len(payloads) >= _JSONL_BATCH_ROWS or chars >= _JSONL_BATCH_CHARS:
            yield payloads, line_numbers
            payloads, line_numbers, chars = [], [], 0
    if payloads:
        yield payloads, line_numbers


@dataclass(frozen=True)
class Detailed:
    """Extraction result bundled with quarantined record errors, unresolved adaptive misses, and repairs.

    Examples:
        >>> from oxide_parse import T, compile
        >>> plan = compile({"v": T.css("b").map(T.text().int(), on_error="skip")})
        >>> det = plan.extract_detailed("<b>1</b><b>oops</b><b>3</b>")
        >>> det.data, det.errors[0]["path"]
        ({'v': [1, 3]}, '$.v[1]')
    """

    data: Any
    """Extracted Python data."""
    errors: List[Dict[str, str]]
    """Records quarantined by `map(..., on_error="skip" | "null")`, each with `path` and `message`."""
    misses: List[Dict[str, Any]]
    """Adaptive selectors that matched nothing and could not relocate (`{"key", "css", "fingerprint"}`)."""
    repairs: Dict[str, str] = field(default_factory=dict)
    """Selectors supplied by `repair` callbacks or `Session.resume` (`{key: css}`)."""


_REPAIR_TASK = (
    "`css` is an adaptive selector (`key`) that no longer matches. `skeleton` shows the container it used to live in "
    "(`scope: container`) or, if that container was not found, the page (`scope: page`), as it looks now; "
    "`fingerprint` describes the old element and its `samples` are values the selector used to return. Answer with "
    "a new CSS selector for `key`, as {key: css}, or None / {} to give up."
)


_BATCH_TASK = (
    "Several adaptive selectors broke on the same page area. `skeleton` shows it as it looks now (`scope`: the container "
    "they used to live in, or the whole page). For every entry of `fields` (`key`, old `css`, `fingerprint` with "
    "`samples`, `previous_error` if your last selector did not parse) answer with a new CSS selector: {key: css}. "
    "Leave a key out to give up on it."
)


def _group_repairs(ir: Any, repairs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group repair requests by shared container skeleton so broken card fields go in one prompt."""
    groups: Dict[Tuple[Any, Any, Any], Dict[str, Any]] = {}
    for r in repairs:
        gk = (r.get("doc"), r.get("scope"), r.get("container") or hash(r.get("skeleton") or ""))
        g = groups.setdefault(
            gk,
            {
                "doc": r.get("doc"),
                "url": r.get("url"),
                "scope": r.get("scope"),
                "container": r.get("container"),
                "skeleton": r.get("skeleton"),
                "task": _BATCH_TASK,
                "schema": ir,
                "fields": [],
            },
        )
        g["fields"].append(
            {k: r.get(k) for k in ("id", "key", "css", "fingerprint", "previous_error") if r.get(k) is not None}
        )
    return list(groups.values())


class Session:
    """Zero-IO extraction state machine for crawlers mixing network fetches (`follow`/`paginate`) and selector repairs.

    Examples:
        >>> from oxide_parse import T, compile, follow
        >>> pages = {"https://ex.test/1": "<b>7</b>"}
        >>> plan = compile(follow(T.css("a").attr("href").url(), T.css("b").text().int()))
        >>> sess = plan.start("<a href='/1'>x</a>", meta={"base_url": "https://ex.test"})
        >>> while not sess.done:
        ...     sess.resume([(r["id"], pages[r["params"]["url"]]) for r in sess.pending()])
        >>> sess.result()
        7
    """

    def __init__(self, plan: "Plan", core: Any):
        """Wrap a native `_core.Session` handle produced by `Plan.start()`.

        Args:
            plan: Parent compiled `Plan` owning this session.
            core: Underlying native `_core.Session` object.

        Examples:
            >>> from oxide_parse import T, compile
            >>> sess = compile({"h": T.css("h1").text()}).start("<h1>Hi</h1>")
            >>> sess.done
            True
        """
        self._plan = plan
        self._core = core
        self._attempts: Dict[Tuple[Any, str], int] = {}

    def requests(self) -> List[Dict[str, Any]]:
        """Return all open requests: `"fetch"` for `follow`/`paginate` and `"repair"` for broken `adaptive` selectors.

        Returns:
            List of request dictionaries with `"kind"` set to `"fetch"` or `"repair"`.

        Examples:
            >>> from oxide_parse import T, compile, follow
            >>> sess = compile(follow(T.css("a").attr("href"), T.text())).start("<a href='/x'>x</a>")
            >>> sess.requests()[0]["kind"]
            'fetch'
        """
        out = json.loads(self._core.requests_json())
        for r in out:
            if r["kind"] == "repair":
                r["task"] = _REPAIR_TASK
                r["schema"] = self._plan._ir
        return out

    def repair_batches(self) -> List[Dict[str, Any]]:
        """Group open repair requests by shared container (`doc`, `scope`, `container`).

        Answer each field in `batch["fields"]` as `(field["id"], {field["key"]: css})` via `resume()`.

        Returns:
            List of grouped repair batch dictionaries sharing one distilled `skeleton`.

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"a": T.css(".a", adaptive="a", threshold=0.99).text()}, backend="lite")
            >>> _ = p.extract("<div><i class='a'>1</i></div>")
            >>> batches = p.start("<div><u>1</u></div>").repair_batches()
            >>> len(batches), batches[0]["fields"][0]["key"]
            (1, 'a')
        """
        return _group_repairs(self._plan._ir, self.repairs())

    def pending(self) -> List[Dict[str, Any]]:
        """Return only open network fetch requests (`kind == "fetch"`).

        Returns:
            List of fetch request dictionaries (`{"kind": "fetch", "id", "params", "meta", "url"}`).

        Examples:
            >>> from oxide_parse import T, compile, follow
            >>> sess = compile(follow(T.css("a").attr("href"), T.text())).start("<a href='/next'>n</a>")
            >>> sess.pending()[0]["url"]
            '/next'
        """
        return [r for r in self.requests() if r["kind"] == "fetch"]

    def repairs(self) -> List[Dict[str, Any]]:
        """Return only open adaptive selector repair requests (`kind == "repair"`).

        Returns:
            List of repair request dictionaries.

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"a": T.css(".a", adaptive="a", threshold=0.99).text()}, backend="lite")
            >>> _ = p.extract("<i class='a'>1</i>")
            >>> p.start("<u>1</u>").repairs()[0]["key"]
            'a'
        """
        return [r for r in self.requests() if r["kind"] == "repair"]

    @property
    def done(self) -> bool:
        """Whether all fetch requests have been answered (open selector repairs are optional).

        Examples:
            >>> from oxide_parse import T, compile
            >>> compile(T.css("h1").text()).start("<h1>Hi</h1>").done
            True
        """
        return bool(self._core.done())

    @property
    def overrides(self) -> Dict[str, str]:
        """Selectors supplied by repairs so far (`{key: css}`).

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"a": T.css(".a", adaptive="a", threshold=0.99).text()}, backend="lite")
            >>> _ = p.extract("<i class='a'>1</i>")
            >>> sess = p.start("<u>1</u>")
            >>> sess.resume([(sess.repairs()[0]["id"], {"a": "u"})])
            >>> sess.overrides
            {'a': 'u'}
        """
        return dict(self._core.overrides())

    def resume(self, answers: Any) -> None:
        """Submit answers for open requests.

        Args:
            answers: Iterable of `(request_id, document)` fetches (`str`, `bytes`, `bytearray`, `(doc, meta_dict)`, or
                duck-typed HTTP `Response`), `(request_id, {key: css})` repairs, or `(request_id, None)` declines.

        Examples:
            >>> from oxide_parse import T, compile, follow
            >>> sess = compile(follow(T.css("a").attr("href"), T.css("b").text())).start("<a href='/1'>x</a>")
            >>> req_id = sess.pending()[0]["id"]
            >>> sess.resume([(req_id, "<b>ok</b>")])
            >>> sess.result()
            'ok'
        """
        self._core.resume([(i, self._payload(p)) for i, p in answers])

    async def aresume(self, answers: Any) -> None:
        """Async variant of `resume()` that offloads large payloads (>= 64 KiB) to a worker thread.

        Args:
            answers: Iterable of `(request_id, payload)` tuples identical to `resume()`.

        Examples:
            >>> await sess.aresume([(req_id, html_bytes)])  # doctest: +SKIP
        """
        items = [(i, self._payload(p)) for i, p in answers]
        size = sum(len(p[0] if isinstance(p, tuple) else p) for _, p in items if isinstance(p[0] if isinstance(p, tuple) else p, (str, bytes, bytearray)))
        await _maybe_thread(self._core.resume, size, items)

    def fail(self, failures: Any) -> None:
        """Report failed fetch requests `(request_id, error_message)` to apply their `on_error` policy.

        Args:
            failures: Iterable of `(request_id, message)` tuples for fetch requests that failed.

        Examples:
            >>> from oxide_parse import T, compile, follow
            >>> sess = compile(follow(T.css("a").attr("href"), T.text(), on_error="null")).start("<a href='/x'>x</a>")
            >>> sess.fail([(sess.pending()[0]["id"], "HTTP 404")])
            >>> sess.result() is None
            True
        """
        self._core.fail_fetches([(int(i), str(m)) for i, m in failures])

    def _payload(self, p: Any, encoding: Optional[str] = None) -> Any:
        if p is None or isinstance(p, dict):
            return p
        body, extra_meta = _unpack_envelope(p, encoding=encoding, is_json=(self._plan._backend == "json"))
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        else:
            body = self._plan._src(body)
        if extra_meta:
            return (body, json.dumps(extra_meta))
        return body

    def result(self) -> Any:
        """Return the completed extraction result once all pending fetch requests are resolved.

        Returns:
            Extracted Python object/list/scalar.

        Examples:
            >>> from oxide_parse import T, compile
            >>> compile(T.css("b").text()).start("<b>ok</b>").result()
            'ok'
        """
        return self._core.result()

    def detailed(self) -> Detailed:
        """Return `result()` together with quarantined errors, unresolved misses, and repair overrides.

        Returns:
            `Detailed` dataclass instance.

        Examples:
            >>> from oxide_parse import T, compile
            >>> det = compile(T.css("b").map(T.text().int(), on_error="skip")).start("<b>1</b><b>x</b>").detailed()
            >>> det.data, len(det.errors)
            ([1], 1)
        """
        errors = [{"path": p, "message": m} for p, m in self._core.errors()]
        misses = json.loads(self._core.misses_json())
        overrides = self.overrides
        return Detailed(self._core.result(), errors, misses, overrides)


@dataclass(frozen=True)
class RepairResult:
    """Result returned by `Plan.extract_or_repair()`.

    Examples:
        >>> from oxide_parse import T, compile
        >>> p = compile({"x": T.css(".old", adaptive="x", threshold=0.99).text()}, backend="lite")
        >>> _ = p.extract("<div><i class='old'>7</i></div>")
        >>> res = p.extract_or_repair("<div><u>7</u></div>", repair=lambda r: {r["key"]: "u"})
        >>> res.repaired, res.data
        (True, {'x': '7'})
    """

    data: Any
    """Extracted Python data after any applied repairs."""
    plan: "Plan"
    """Resulting `Plan` (a patched copy with rewritten selectors when `repaired` is `True`)."""
    repaired: bool
    """Whether one or more selectors were rewritten during this call."""
    errors: List[Dict[str, str]]
    """Records quarantined by `map(..., on_error="skip" | "null")`."""
    misses: List[Dict[str, Any]]
    """Adaptive selectors that remained unresolved."""


def distill(
    html: "str | bytes | bytearray",
    keep: int = 2,
    max_text: int = 80,
    max_chars: int = 20000,
    *,
    encoding: Optional[str] = None,
) -> str:
    """Shrink an HTML document into a compact structural skeleton for prompts or inspection.

    Strips `<script>`, `<style>`, `<svg>`, and noisy attributes, truncates long text nodes, and folds repeated similar
    sibling elements into `<!-- +N similar ... -->` notes. Requires the `lite` engine in the native build.

    Args:
        html: HTML source (`str`, `bytes`, or `bytearray`).
        keep: Number of similar consecutive siblings kept before folding.
        max_text: Maximum characters kept per text node.
        max_chars: Hard character cap on the returned skeleton.
        encoding: Optional explicit character encoding override for byte inputs.

    Returns:
        Compact HTML skeleton string.

    Raises:
        ImportError: If built without the `lite` feature.

    Examples:
        >>> from oxide_parse import distill
        >>> html = "<div><script>alert(1)</script>" + "<p class='i'>row</p>" * 5 + "</div>"
        >>> out = distill(html)
        >>> "alert" not in out and "+3 similar" in out
        True
    """
    _need_core()
    fn = getattr(_core, "distill", None)
    if fn is None:
        raise ImportError("distill() needs the `lite` engine: maturin develop --release --features lite")
    if isinstance(html, (bytes, bytearray)) and _bytes_need_python_decode(bytes(html), encoding=encoding):
        html = decode_html(html, encoding=encoding)
    return str(fn(html, keep, max_text, max_chars))


def ir_schema() -> Dict[str, Any]:
    """Return the bundled Draft 2020-12 JSON Schema for the `oxide_parse` IR format.

    Returns:
        JSON Schema dictionary.

    Examples:
        >>> from oxide_parse import ir_schema
        >>> ir_schema()["title"]
        'oxide_parse IR'
    """
    import pathlib

    return json.loads(pathlib.Path(__file__).with_name("ir.schema.json").read_text(encoding="utf-8"))


def _validation_plan(ir: dict, backend: Backend, *, engine_strict: bool = False) -> "Plan":
    """Compile without discovery or imports. Never execute the resulting plan."""
    return Plan(ir, backend, engine_strict=engine_strict, _ir=True, _extensions=_declared_extensions(ir))


def _declared_extensions(ir: dict) -> Dict[str, Any]:
    from .extensions import _references, _snapshot

    body, items = _unwrap(ir)
    extensions = _snapshot(body) or {}
    if items:
        declared = {item.name for item in items}
        for name in _references(body):
            if name.partition(":")[0] in declared:
                extensions.setdefault(name, _validation_stub)
    return extensions


class _ExportOnly:
    """Allow inspection of an authored plan, never execute validation stubs."""

    def __init__(self, core: Any, missing: list[str]) -> None:
        self.backend = core.backend
        self.fallback_reason = core.fallback_reason
        self.explain = core.explain
        self.missing = missing

    def __getattr__(self, name: str) -> Any:
        raise MissingIntegrationError(
            f"Missing {', '.join(self.missing)}. Save the locked plan and reload it "
            "after plugins sync or with auto_install=True"
        )


def _validation_stub(*args: Any) -> None:
    raise RuntimeError("validation-only extension cannot be executed")


def validate_ir(ir: Any, backend: Backend = "auto", *, engine_strict: bool = False) -> List[str]:
    """Validate a schema or IR without stopping on the first error, returning every issue with its path.

    Accepts a raw IR dict, a JSON string, or a DSL schema containing `T` expressions. Checks structural rules in Python
    and, when the native extension is loaded, compiles against `backend` to catch invalid CSS/XPath or unsupported ops.
    Declared plugins are checked with placeholders. This never downloads, imports or executes them
    and does not certify their availability. Never raises.

    Args:
        ir: Schema (`dict`, `list`, `Expr`), IR dict, or IR JSON string.
        backend: Target engine (`"auto"`, `"html"`, `"stream"`, `"lite"`, `"scraper"`, `"json"`).
        engine_strict: When `True`, reject `auto` schemas that cannot stream cleanly without DOM fallback.

    Returns:
        List of human-readable error strings (`$.items[1].map.price: ...`), or `[]` when valid.

    Examples:
        >>> from oxide_parse import T, validate_ir
        >>> validate_ir({"title": T.css("h1").text()})
        []
        >>> validate_ir({"object": {"x": {"pipe": ["bogus"]}}})
        ["$.x[0]: unknown operation 'bogus'"]
    """
    from . import ir_spec
    from .expr import Expr, to_ir
    from .integrations import _Packaged

    def contains_expr(value: Any) -> bool:
        if isinstance(value, (Expr, _Packaged)):
            return True
        if isinstance(value, dict):
            return any(contains_expr(item) for item in value.values())
        if isinstance(value, (list, tuple)):
            return any(contains_expr(item) for item in value)
        return False

    value: Any = ir
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError) as e:
            return [f"$: not valid JSON ({e})"]
    try:
        if contains_expr(value):
            value = to_ir(value)
    except Exception as e:
        return [f"$: {e}"]
    errors = ir_spec.validate_structure(value)
    if errors:
        return errors
    try:
        _need_core()
    except Exception:
        return []  # No native module available: structural check is complete.
    try:
        _validation_plan(value, backend, engine_strict=engine_strict)
    except Exception as e:
        return [f"$: {e}"]
    return []


def markdown(
    html: "str | bytes | bytearray",
    selector: str = "body",
    *,
    without: Optional[str] = None,
    main: bool = False,
    backend: Backend = "html",
    encoding: Optional[str] = None,
) -> str:
    """Convert an HTML document (or element matching `selector`) into Markdown for LLM/RAG pipelines.

    Requires a DOM engine (`html`, `lite`, or `scraper`). Returns `""` if `selector` matches nothing.

    Args:
        html: HTML source document (`str`, `bytes`, or `bytearray`).
        selector: CSS selector of the root element to render (default `"body"`). Ignored when `main=True`.
        without: Optional CSS selector of subtrees to exclude (e.g., `".ad, .share"`).
        main: When `True`, locate the primary article container automatically via `T.main_content()`.
        backend: Engine used for rendering (default `"html"`).
        encoding: Optional character encoding override when `html` is bytes.

    Returns:
        Rendered Markdown string.

    Examples:
        >>> from oxide_parse import markdown
        >>> markdown("<article><h1>Title</h1><div class='ad'>Ad</div><p>Body</p></article>", "article", without=".ad")
        '# Title\\n\\nBody'
    """
    from .expr import T

    target = T.main_content() if main else T.css(selector)
    out = Plan(target.markdown(without=without), backend).extract(html, encoding=encoding)
    return "" if out is None else str(out)


def _replace_adaptive(node: Any, mapping: Dict[str, str], seen: set) -> Any:
    if isinstance(node, dict):
        out: Dict[str, Any] = {}
        for k, v in node.items():
            if k == "adaptive" and isinstance(v, dict) and v.get("key") in mapping:
                seen.add(v["key"])
                v = {**v, "css": mapping[v["key"]]}
            out[k] = _replace_adaptive(v, mapping, seen)
        return out
    if isinstance(node, list):
        return [_replace_adaptive(x, mapping, seen) for x in node]
    return node


@dataclass(frozen=True)
class EngineInfo:
    """Metadata describing an extraction engine compiled into the native extension.

    Examples:
        >>> from oxide_parse import engines
        >>> any(e.name == "lite" and e.xpath for e in engines())
        True
    """

    name: str
    """Backend identifier (`"scraper"`, `"lite"`, `"stream"`, or `"json"`)."""
    kind: str
    """Execution model: `"dom"`, `"stream"`, or `"data"`."""
    xpath: bool
    """Whether XPath 1.0 queries are supported."""
    description: str
    """Short summary of the engine."""


def engines() -> List[EngineInfo]:
    """List all extraction engines compiled into the active native extension.

    Returns:
        List of `EngineInfo` records.

    Examples:
        >>> from oxide_parse import engines
        >>> "json" in {e.name for e in engines()}
        True
    """
    _need_core()
    return [EngineInfo(*e) for e in _core.engines()]


class Plan:
    """Compiled, immutable extraction plan built once from a schema and reused across documents.

    Examples:
        >>> from oxide_parse import Plan, T
        >>> plan = Plan({"title": T.css("h1").text().strip()}, backend="auto")
        >>> plan.extract("<h1> Shop </h1>")
        {'title': 'Shop'}
    """

    def __init__(
        self,
        schema: Any,
        backend: Backend = "html",
        *,
        adaptive_store: "Optional[str | os.PathLike[str]]" = None,
        adaptive_state: Optional[str] = None,
        engine_strict: bool = False,
        warn_fallback: bool = False,
        integrations: Optional[Iterable[Integration]] = None,
        auto_install: bool = False,
        lock: bool = False,
        _extensions: Optional[Dict[str, Any]] = None,
        _ir: bool = False,
    ):
        """Compile `schema` into an immutable extraction plan.

        Args:
            schema: DSL `T` expression, nested dict/list schema, or serialized IR when `_ir=True`.
            backend: Target backend (`"html"`, `"auto"`, `"stream"`, `"lite"`, `"scraper"`, `"xml"`, or `"json"`).
            adaptive_store: Optional path to a JSON file persisting `adaptive` selector fingerprints across runs.
            adaptive_state: Optional JSON string from `export_adaptive_store()` for stateless environments (Redis, S3).
            engine_strict: When `True` on `backend="auto"` (or `"html"`), raise `OxideParseError` instead of falling
                back to a slower DOM engine at compile time or runtime.
            warn_fallback: When `True` and `backend="auto"` falls back to a DOM engine at compile time, emit an
                `OxideParseFallbackWarning` explaining why.
            integrations: Trusted integration declarations to include in the schema.
            auto_install: Explicitly allow installing missing, pinned plugins from trusted sources.
            lock: Pin source archives or index wheels for export without installing or importing plugins.
                If functions are missing, save the plan and reload it before extraction.
            _ir: Internal flag indicating `schema` is already IR (prefer `Plan.from_ir()`).

        Examples:
            >>> from oxide_parse import Plan, T
            >>> plan = Plan({"n": T.css("b").text().int()}, backend="auto")
            >>> plan.engine
            'stream'
        """
        _need_core()
        ir = schema if _ir else to_ir(schema)
        self._ir = _pack(ir, integrations) if integrations is not None else ir
        if type(lock) is not bool:
            raise TypeError("lock must be a boolean")
        if lock:
            if auto_install is not False:
                raise ValueError("lock and auto_install are separate operations")
            self._ir = _lock_ir(self._ir)
            _extensions = _declared_extensions(self._ir)
        body, self.integrations = _unwrap(self._ir)
        self._backend = backend
        self._engine_strict = bool(engine_strict)
        store = None if adaptive_store is None else os.fspath(adaptive_store)
        self._adaptive_store = store
        encoded = json.dumps(body)
        self._extensions = _resolve(body, self.integrations, auto_install) if _extensions is None else _extensions
        self._core: Union[_core.Plan, _ExportOnly] = _core.Plan(
            encoded, backend, store, adaptive_state, self._engine_strict, self._extensions or None
        )
        if _extensions:
            missing = sorted(key for key, func in _extensions.items() if func is _validation_stub)
            if missing:
                self._core = _ExportOnly(self._core, missing)
        if warn_fallback and self._core.fallback_reason is not None:
            warnings.warn(
                f"backend='auto' fell back to DOM engine {self.engine!r}: {self._core.fallback_reason}",
                OxideParseFallbackWarning,
                stacklevel=2,
            )

    # -- persistence -------------------------------------------------------
    @property
    def ir(self) -> dict:
        """Compiled schema represented as a JSON-serializable IR dictionary.

        Examples:
            >>> from oxide_parse import T, compile
            >>> compile(T.css("h1").text()).ir
            {'pipe': [{'css': 'h1'}, 'text']}
        """
        return self._ir

    def dumps(self, format: str = "json", *, lock: bool = False, **options: Any) -> str:
        """Serialize this plan's compiled IR using any codec registered in `FORMATS`.

        Built-in formats are `"json"`, `"yaml"` (`"yml"`), `"toml"`, and `"python"` (`"py"`). Additional custom
        formats can be added with `oxide_parse.register_format()`.

        Args:
            format: Registered format name, alias, or filename extension (default `"json"`).
            lock: Pin missing plugin hashes in the output without changing the plan.
            **options: Keyword options forwarded to the codec's serializer (e.g., `indent=2`, `name="my_schema"`).

        Returns:
            Serialized schema representation string.

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"title": T.css("h1").text()})
            >>> raw = p.dumps("toml")
            >>> Plan.loads(raw, "toml").ir == p.ir
            True
        """
        if type(lock) is not bool:
            raise TypeError("lock must be a boolean")
        return FORMATS.dumps(_lock_ir(self._ir) if lock else self._ir, format, **options)

    def dump(
        self,
        target: Union[str, os.PathLike[str], Any],
        *,
        format: Optional[str] = None,
        encoding: str = "utf-8",
        **options: Any,
    ) -> None:
        """Serialize and write this plan's IR to a file path or writable stream via `FORMATS`.

        Args:
            target: Destination file path (`str`/`PathLike`) or writable text object implementing `.write(...)`.
            format: Format name override; when `None`, inferred from `target` suffix (or `"json"` for streams).
            encoding: Text encoding when writing to a filesystem path (default `"utf-8"`).
            **options: Keyword options forwarded to `Plan.dumps()`.

        Examples:
            >>> import io
            >>> from oxide_parse import T, compile
            >>> buf = io.StringIO()
            >>> compile({"h": T.css("h1").text()}).dump(buf, format="toml")
            >>> "css" in buf.getvalue() and "h1" in buf.getvalue()
            True
        """
        if hasattr(target, "write"):
            target.write(self.dumps(format or "json", **options))
            return
        fmt = format or FORMATS.for_path(target).name
        pathlib.Path(target).write_text(self.dumps(fmt, **options), encoding=encoding)

    def to_json(self, indent: Optional[int] = None) -> str:
        """Serialize the compiled schema IR as a JSON string.

        Args:
            indent: Optional indentation width passed to `json.dumps`.

        Returns:
            JSON-serialized IR string.

        Examples:
            >>> from oxide_parse import T, compile
            >>> compile(T.css("h1").text()).to_json()
            '{"pipe": [{"css": "h1"}, "text"]}'
        """
        return self.dumps("json", indent=indent)

    def to_yaml(self) -> str:
        """Serialize the compiled schema IR as YAML (requires `pyyaml`).

        Returns:
            YAML-formatted IR string.

        Examples:
            >>> from oxide_parse import T, compile
            >>> compile(T.css("h1").text()).to_yaml()  # doctest: +SKIP
            'pipe:\\n- css: h1\\n- text\\n'
        """
        return self.dumps("yaml")

    def to_toml(self) -> str:
        """Serialize the compiled schema IR as a TOML string.

        Uses `tomli-w` when installed or the built-in pure-Python TOML writer, encoding `None` leaves losslessly.

        Returns:
            TOML-formatted IR string.

        Examples:
            >>> from oxide_parse import T, compile
            >>> "css" in compile(T.css("h1").text()).to_toml()
            True
        """
        return self.dumps("toml")

    def to_python(self, name: str = "schema") -> str:
        """Decompile this plan back into runnable Python DSL source code.

        Args:
            name: Variable name assigned in generated code (default `"schema"`).

        Returns:
            Python code defining `name`.

        Examples:
            >>> from oxide_parse import T, compile
            >>> "T.css('h1').text()" in compile({"t": T.css("h1").text()}).to_python()
            True
        """
        return self.dumps("python", name=name)

    @classmethod
    def from_ir(cls, ir: Dict[str, Any], backend: Backend = "html", **kw: Any) -> "Plan":
        """Compile a serialized IR dictionary directly without running `to_ir()`.

        Args:
            ir: IR dictionary produced by `to_ir()` or loaded from JSON/YAML/TOML.
            backend: Target backend engine name.
            **kw: Additional `Plan` keyword options (`adaptive_store`, `adaptive_state`).

        Returns:
            Compiled `Plan`.

        Examples:
            >>> from oxide_parse import Plan
            >>> Plan.from_ir({"pipe": [{"css": "h1"}, "text"]}).extract("<h1>OK</h1>")
            'OK'
        """
        return cls(ir, backend, _ir=True, **kw)

    @classmethod
    def loads(
        cls,
        text: Union[str, bytes, bytearray],
        format: str = "json",
        backend: Backend = "html",
        *,
        format_options: Optional[Dict[str, Any]] = None,
        **kw: Any,
    ) -> "Plan":
        """Deserialize and compile a plan from any codec registered in `FORMATS`.

        Args:
            text: Serialized IR (`str` or UTF-8 `bytes`) in `format`.
            format: Registered format name, alias, or filename extension (default `"json"`).
            backend: Target backend engine name.
            format_options: Optional keyword arguments forwarded to the codec's `loads` callback.
            **kw: Additional `Plan` keyword options (`adaptive_store`, `adaptive_state`).

        Returns:
            Compiled `Plan`.

        Raises:
            ValueError: If `format` is unknown or deserialized payload is not an IR dict.

        Examples:
            >>> from oxide_parse import Plan, T, compile
            >>> raw = compile({"t": T.css("h1").text()}).dumps("toml")
            >>> Plan.loads(raw, "toml").extract("<h1>OK</h1>")
            {'t': 'OK'}
        """
        ir = FORMATS.loads(text, format, **(format_options or {}))
        if not isinstance(ir, dict):
            raise ValueError(f"expected schema IR dict from {format!r}, got {type(ir).__name__}")
        return cls.from_ir(ir, backend, **kw)

    @classmethod
    def load(
        cls,
        source: Union[str, os.PathLike[str], Any],
        *,
        format: Optional[str] = None,
        backend: Backend = "html",
        encoding: str = "utf-8",
        format_options: Optional[Dict[str, Any]] = None,
        **kw: Any,
    ) -> "Plan":
        """Load and compile a serialized schema from a file path or readable stream via `FORMATS`.

        Args:
            source: Path (`str`/`PathLike`) to a schema file or readable file-like object implementing `.read()`.
            format: Format name override; when `None`, inferred from filename suffix (or `"json"` for streams).
            backend: Target backend engine name.
            encoding: Text encoding when reading from a path (default `"utf-8"`).
            format_options: Optional keyword arguments forwarded to the codec's `loads` callback.
            **kw: Additional `Plan` keyword options (`adaptive_store`, `adaptive_state`).

        Returns:
            Compiled `Plan`.

        Examples:
            >>> import io
            >>> from oxide_parse import Plan, T, compile
            >>> buf = io.StringIO(compile({"t": T.css("h1").text()}).dumps("toml"))
            >>> Plan.load(buf, format="toml").extract("<h1>OK</h1>")
            {'t': 'OK'}
        """
        opts = dict(format_options or {})
        if hasattr(source, "read"):
            raw = source.read()
            fmt = format or "json"
        else:
            path_obj = pathlib.Path(source)
            fmt = format or FORMATS.for_path(path_obj).name
            raw = path_obj.read_text(encoding=encoding)
            if FORMATS.get(fmt).name == "python" and "filename" not in opts:
                opts["filename"] = str(path_obj)
        return cls.loads(raw, fmt, backend, format_options=opts, **kw)

    @classmethod
    def from_json(cls, text: str, backend: Backend = "html", **kw: Any) -> "Plan":
        """Compile a plan from a JSON-encoded IR string.

        Args:
            text: JSON IR string produced by `Plan.to_json()`.
            backend: Target backend engine name.
            **kw: Additional `Plan` keyword options.

        Returns:
            Compiled `Plan`.

        Examples:
            >>> from oxide_parse import Plan
            >>> Plan.from_json('{"pipe": [{"css": "h1"}, "text"]}').extract("<h1>OK</h1>")
            'OK'
        """
        return cls.loads(text, "json", backend, **kw)

    @classmethod
    def from_yaml(cls, text: str, backend: Backend = "html", **kw: Any) -> "Plan":
        """Compile a plan from a YAML-encoded IR string (requires `pyyaml`).

        Args:
            text: YAML IR text.
            backend: Target backend engine name.
            **kw: Additional `Plan` keyword options.

        Returns:
            Compiled `Plan`.

        Examples:
            >>> Plan.from_yaml("pipe:\\n- css: h1\\n- text\\n")  # doctest: +SKIP
        """
        return cls.loads(text, "yaml", backend, **kw)

    @classmethod
    def from_toml(cls, text: str, backend: Backend = "html", **kw: Any) -> "Plan":
        """Compile a plan from a TOML-encoded IR string.

        Args:
            text: TOML IR text produced by `Plan.to_toml()` or `Plan.dumps("toml")`.
            backend: Target backend engine name.
            **kw: Additional `Plan` keyword options.

        Returns:
            Compiled `Plan`.

        Examples:
            >>> from oxide_parse import Plan, T, compile
            >>> toml_text = compile(T.css("h1").text()).to_toml()
            >>> Plan.from_toml(toml_text).extract("<h1>OK</h1>")
            'OK'
        """
        return cls.loads(text, "toml", backend, **kw)

    @classmethod
    def from_python(
        cls,
        code: str,
        backend: Backend = "html",
        *,
        name: Optional[str] = None,
        allow_exec: bool = False,
        **kw: Any,
    ) -> "Plan":
        """Compile a plan directly from Python DSL source defining `schema` (or `name`).

        Args:
            code: Python source string defining `schema` (`to_python()` output or hand-written DSL).
            backend: Target backend engine name.
            name: Optional variable name to extract (defaults to `"schema"` / `"SCHEMA"`).
            allow_exec: When `False` (default), restrict `.py` loading to safe AST DSL evaluation. Set `True`
                only for trusted scripts that require full Python execution.
            **kw: Additional `Plan` keyword options.

        Returns:
            Compiled `Plan`.

        Examples:
            >>> from oxide_parse import Plan
            >>> Plan.from_python("from oxide_parse import T\\nschema = {'t': T.css('h1').text()}").extract("<h1>Hi</h1>")
            {'t': 'Hi'}
        """
        opts: Dict[str, Any] = {}
        if name is not None:
            opts["name"] = name
        if allow_exec:
            opts["allow_exec"] = True
        return cls.loads(code, "python", backend, format_options=opts or None, **kw)

    @classmethod
    def from_file(cls, path: Union[str, os.PathLike[str]], backend: Backend = "html", **kw: Any) -> "Plan":
        """Load and compile a serialized schema file (`.json`, `.yaml`/`.yml`, `.toml`, `.py`, or custom format).

        Args:
            path: Path to the schema file on disk.
            backend: Target backend engine name.
            **kw: Additional `Plan` keyword options.

        Returns:
            Compiled `Plan`.

        Examples:
            >>> plan = Plan.from_file("schema.toml", backend="auto")  # doctest: +SKIP
        """
        return cls.load(path, backend=backend, **kw)

    @property
    def engine(self) -> str:
        """Resolved execution engine name (e.g. `backend="auto"` resolves to `"stream"`, `"lite"`, or `"scraper"`).

        Examples:
            >>> from oxide_parse import T, compile
            >>> compile({"h1": T.css("h1").text()}, backend="auto").engine
            'stream'
        """
        return str(self._core.backend)

    @property
    def fallback_reason(self) -> Optional[str]:
        """Human-readable reason why `backend="auto"` fell back to a DOM engine (`None` when streaming or non-`auto`).

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"h1": T.xpath("//h1/text()")}, backend="auto")
            >>> "schema cannot be streamed" in (p.fallback_reason or "")
            True
        """
        return self._core.fallback_reason

    def explain(self) -> str:
        """Return a human-readable execution plan showing selectors, peephole optimizations, and streaming passes.

        Returns:
            Multi-line plan explanation string.

        Examples:
            >>> from oxide_parse import T, compile
            >>> "select_first" in compile(T.css("h1").text(), backend="lite").explain()
            True
        """
        return str(self._core.explain())

    # -- helpers -----------------------------------------------------------
    def _src(self, source: Any, encoding: Optional[str] = None) -> Any:
        if isinstance(source, str):
            return source
        if isinstance(source, (bytes, bytearray)):
            if self._backend != "json" and _bytes_need_python_decode(bytes(source), encoding=encoding):
                return decode_html(source, encoding=encoding)
            if self._backend == "json" and encoding is not None:
                return bytes(source).decode(encoding, errors="replace")
            return source
        if self._backend == "json":
            return json.dumps(source)
        raise TypeError(f"{self._backend} backend expects str/bytes, got {type(source).__name__}")

    def _prepare_source(
        self,
        source: Any,
        meta: Optional[dict],
        encoding: Optional[str],
    ) -> Tuple[Any, Optional[dict]]:
        body, merged_meta = _unpack_envelope(
            source,
            meta=meta,
            encoding=encoding,
            is_json=(self._backend == "json"),
        )
        return self._src(body, encoding=encoding), merged_meta

    @staticmethod
    def _meta(meta: Optional[dict]) -> Optional[str]:
        return None if meta is None else json.dumps(meta)

    # -- sync --------------------------------------------------------------
    def start(self, source: Any, *, meta: Optional[dict] = None, encoding: Optional[str] = None) -> Session:
        """Begin a stateful `Session` for schemas using `follow`, `paginate`, or manual `adaptive` repair.

        Args:
            source: Document (`str`, `bytes`, `bytearray`, `(doc, meta_dict)`, HTTP `Response`, or JSON object when
                `backend="json"`).
            meta: Optional metadata dictionary accessible via `T.meta(...)` and `.url()`.
            encoding: Optional character encoding override when `source` is bytes.

        Returns:
            Initialized `Session`.

        Examples:
            >>> from oxide_parse import T, compile
            >>> sess = compile({"h1": T.css("h1").text()}).start("<h1>Go</h1>")
            >>> sess.done, sess.result()
            (True, {'h1': 'Go'})
        """
        src, merged_meta = self._prepare_source(source, meta, encoding)
        return Session(self, self._core.start(src, self._meta(merged_meta)))

    def extract(
        self,
        source: Any,
        *,
        meta: Optional[dict] = None,
        fetch: Optional[Callable[..., Any]] = None,
        repair: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        repair_batch: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        validate_repair: Optional[Union[Callable[..., Any], Dict[str, Any]]] = None,
        encoding: Optional[str] = None,
    ) -> Any:
        """Extract data from a single document (with the GIL released during native parsing/execution).

        Args:
            source: HTML `str`/`bytes`/`bytearray`, HTTP `Response`/`(body, meta)` envelope, or JSON data on
                `backend="json"`.
            meta: Optional metadata dictionary (e.g., `{"base_url": "https://shop.test"}`).
            fetch: Sync callback `fetch(**request) -> str | bytes | (body, meta) | Response` for `follow`/`paginate`.
            repair: Callback `repair(req) -> {key: css} | None` called once per unhealed `adaptive` selector.
            repair_batch: Callback `repair_batch(batch) -> {key: css}` grouping broken fields by container skeleton.
            validate_repair: Optional post-repair validator: a `{key: type | regex | fn}` mapping or callable
                `validator(data)` / `validator(key, value)` that returns `True`/`None` on valid repaired values and
                `False`/reason string (or raises `ValueError`/`TypeError`/`AssertionError`) to roll back and retry.
            encoding: Optional explicit character encoding override when `source` is bytes.

        Returns:
            Extracted Python value matching the compiled schema structure.

        Examples:
            >>> from oxide_parse import T, compile
            >>> compile({"h": T.css("h1").text().strip()}).extract("<h1> Hi </h1>")
            {'h': 'Hi'}
            >>> from oxide_parse import T, compile, follow
            >>> pages = {"https://ex.test/2": "<b>ok</b>"}
            >>> p = compile({"x": follow(T.css("a").attr("href").url(), T.css("b").text())})
            >>> p.extract("<a href='/2'>go</a>", meta={"base_url": "https://ex.test"}, fetch=lambda url, **_: pages[url])
            {'x': 'ok'}
        """
        if fetch is None and repair is None and repair_batch is None and encoding is None and meta is None:
            if type(source) is str:
                return self._core.extract(source)
            if type(source) is bytes and (self._backend == "json" or not _bytes_need_python_decode(source)):
                return self._core.extract(source)
        if fetch is None and repair is None and repair_batch is None:
            src, merged_meta = self._prepare_source(source, meta, encoding)
            return self._core.extract(src, self._meta(merged_meta))
        return self._drive(
            source,
            meta,
            fetch,
            repair,
            repair_batch=repair_batch,
            validate_repair=validate_repair,
            encoding=encoding,
        ).result()

    @staticmethod
    def _validate_repairs(
        validate_repair: Optional[Union[Callable[..., Any], Dict[str, Any]]],
        answers: List[Tuple[int, Any]],
        overrides: Dict[str, str],
        data: Any,
    ) -> List[Tuple[int, str]]:
        if validate_repair is None:
            return []
        repaired: List[Tuple[int, str, str]] = []
        for rid, payload in answers:
            if isinstance(payload, dict) and payload:
                for key, css in payload.items():
                    if isinstance(css, str) and overrides.get(key) == css.strip():
                        repaired.append((rid, key, css.strip()))
        if not repaired:
            return []

        def _check_spec(spec: Any, key: str, css: str, val: Any) -> Optional[str]:
            if isinstance(spec, type) or (isinstance(spec, tuple) and spec and all(isinstance(t, type) for t in spec)):
                types = spec if isinstance(spec, tuple) else (spec,)
                if isinstance(val, bool) and bool not in types:
                    return f"repair for {key!r} ({css!r}) produced {val!r} (bool), expected {spec}"
                if not isinstance(val, spec):
                    return f"repair for {key!r} ({css!r}) produced {val!r} ({type(val).__name__}), expected {spec}"
                return None
            if isinstance(spec, (str, re.Pattern)):
                if not isinstance(val, str) or re.search(spec, val) is None:
                    return f"repair for {key!r} ({css!r}) produced {val!r}, matching failed against pattern {spec!r}"
                return None
            if callable(spec):
                try:
                    res = spec(val)
                except (ValueError, TypeError, AssertionError) as exc:
                    return f"repair validation failed for {key!r}: {exc}"
                if res is False:
                    return f"repair validation rejected value {val!r} for {key!r}"
                if isinstance(res, str):
                    return res
                return None
            return None

        rejections: List[Tuple[int, str]] = []
        if isinstance(validate_repair, dict):
            for rid, key, css in repaired:
                if key in validate_repair:
                    val = data.get(key) if isinstance(data, dict) else data
                    reason = _check_spec(validate_repair[key], key, css, val)
                    if reason is not None:
                        rejections.append((rid, reason))
            return rejections

        try:
            params = list(inspect.signature(validate_repair).parameters.values())
            pos_count = sum(
                1 for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            )
            has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
        except (ValueError, TypeError):
            pos_count, has_varargs = 1, False

        if not has_varargs and pos_count >= 2:
            for rid, key, css in repaired:
                val = data.get(key) if isinstance(data, dict) and key in data else data
                try:
                    res = validate_repair(key, val)
                except (ValueError, TypeError, AssertionError) as exc:
                    rejections.append((rid, f"repair validation failed for {key!r}: {exc}"))
                    continue
                if res is False:
                    rejections.append((rid, f"repair validation rejected value {val!r} for {key!r}"))
                elif isinstance(res, str):
                    rejections.append((rid, res))
            return rejections

        try:
            res = validate_repair(data)
            reason = None
            if res is False:
                reason = "repair validation rejected extracted output"
            elif isinstance(res, str):
                reason = res
        except (ValueError, TypeError, AssertionError) as exc:
            reason = f"repair validation failed: {exc}"
        if reason is not None:
            seen_ids = set()
            for rid, _key, _css in repaired:
                if rid not in seen_ids:
                    seen_ids.add(rid)
                    rejections.append((rid, reason))
        return rejections

    def _drive(
        self,
        source: Any,
        meta: Optional[dict],
        fetch: Optional[Callable[..., Any]],
        repair: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        repair_attempts: int = 2,
        repair_batch: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        validate_repair: Optional[Union[Callable[..., Any], Dict[str, Any]]] = None,
        legacy_repair_payload: bool = False,
        encoding: Optional[str] = None,
    ) -> Session:
        sess = self.start(source, meta=meta, encoding=encoding)
        tries: Dict[Tuple[Any, str], int] = {}
        wants_repairs = repair is not None or repair_batch is not None
        while True:
            reqs = sess.requests()
            fetches = [r for r in reqs if r["kind"] == "fetch"]
            repairs = [r for r in reqs if r["kind"] == "repair"] if wants_repairs else []
            if not fetches and not repairs:
                return sess
            if fetches and fetch is None:
                raise OxideParseError("schema contains follow/paginate(...) but no `fetch` was given")
            fetch_policy = {r["id"]: r.get("on_error", "raise") for r in fetches}
            answers: List[Tuple[int, Any]] = []
            failures: List[Tuple[int, str]] = []
            for r in fetches:
                try:
                    raw = fetch(**r["params"])  # type: ignore[misc]
                    answers.append((r["id"], sess._payload(raw, encoding=encoding)))
                except Exception as exc:
                    if fetch_policy.get(r["id"], "raise") != "raise":
                        failures.append((r["id"], f"{type(exc).__name__}: {exc}"))
                    else:
                        raise
            # Decline after `repair_attempts` so invalid answers from a model never loop forever.
            live: List[Dict[str, Any]] = []
            for r in repairs:
                slot = (r.get("doc"), r["key"])
                tries[slot] = tries.get(slot, 0) + 1
                if tries[slot] > repair_attempts:
                    answers.append((r["id"], None))
                else:
                    live.append(r)
            if repair_batch is not None:
                for batch in _group_repairs(self._ir, live):
                    mapping = repair_batch(batch) or {}
                    for f in batch["fields"]:
                        answers.append((f["id"], {f["key"]: mapping[f["key"]]} if f["key"] in mapping else None))
            elif repair is not None:
                for r in live:
                    if legacy_repair_payload:
                        miss = {k: r[k] for k in ("key", "css", "fingerprint")}
                        errors = [{"path": p, "message": m} for p, m in sess._core.errors()]
                        r = {**r, "misses": [miss], "errors": errors}
                    answers.append((r["id"], repair(r)))
            if failures:
                sess.fail(failures)
            if answers:
                sess._core.resume([(i, sess._payload(p, encoding=encoding) if isinstance(p, dict) or p is None else p) for i, p in answers])
            if validate_repair is not None and sess.done and any(isinstance(p, dict) and p for _, p in answers):
                rejections = self._validate_repairs(validate_repair, answers, sess.overrides, sess._core.peek_result())
                if rejections:
                    sess._core.reject_repairs(rejections)

    @staticmethod
    def _detailed(sess: Session) -> Detailed:
        return sess.detailed()

    def extract_detailed(
        self,
        source: Any,
        *,
        meta: Optional[dict] = None,
        fetch: Optional[Callable[..., Any]] = None,
        repair: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        repair_batch: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        validate_repair: Optional[Union[Callable[..., Any], Dict[str, Any]]] = None,
        encoding: Optional[str] = None,
    ) -> Detailed:
        """Extract data and return `Detailed(data, errors, misses, repairs)`.

        Args:
            source: Input document.
            meta: Optional metadata dictionary.
            fetch: Fetch callback for `follow`/`paginate`.
            repair: Per-key selector repair callback.
            repair_batch: Container-grouped selector repair callback.
            validate_repair: Optional post-repair validator mapping or callable.
            encoding: Optional character encoding override for byte inputs.

        Returns:
            `Detailed` result object.

        Examples:
            >>> from oxide_parse import T, compile
            >>> det = compile(T.css("b").map(T.text().int(), on_error="skip")).extract_detailed("<b>1</b><b>x</b>")
            >>> det.data, det.errors[0]["path"]
            ([1], '$[1]')
        """
        return self._drive(
            source,
            meta,
            fetch,
            repair,
            repair_batch=repair_batch,
            validate_repair=validate_repair,
            encoding=encoding,
        ).detailed()

    # -- adaptive fingerprints without files ---------------------------------
    def export_adaptive_store(self, *, versioned: bool = False) -> str:
        """Export all learned `adaptive` selector fingerprints as a JSON string for Redis/DB/queue storage.

        Args:
            versioned: When `True`, wrap the entries in a `{"version": ..., "fingerprints": {...}}` envelope
                matching on-disk `adaptive_store` files.

        Returns:
            JSON string representing the fingerprint store.

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"t": T.css("h1", adaptive="t").text()})
            >>> _ = p.extract("<h1>Hello</h1>")
            >>> '"t"' in p.export_adaptive_store()
            True
        """
        return str(self._core.export_adaptive_store(versioned))

    def import_adaptive_store(self, state: str) -> int:
        """Load or merge fingerprints previously produced by `export_adaptive_store()` into this plan.

        Args:
            state: JSON fingerprint store string.

        Returns:
            Number of fingerprint entries imported.

        Examples:
            >>> from oxide_parse import T, compile
            >>> schema = {"t": T.css("h1", adaptive="t").text()}
            >>> src = compile(schema)
            >>> _ = src.extract("<h1>Hello</h1>")
            >>> dst = compile(schema)
            >>> dst.import_adaptive_store(src.export_adaptive_store())
            1
        """
        return int(self._core.import_adaptive_store(state))

    # -- self-healing without IO ---------------------------------------------
    def with_selectors(self, mapping: Dict[str, str]) -> "Plan":
        """Return a new `Plan` with rewritten `adaptive` CSS selectors for the specified keys.

        Clears stale baseline and `#healed` fingerprints for rewritten keys (including on disk when `adaptive_store` is
        configured) while keeping learned fingerprints for untouched keys.

        Args:
            mapping: Dictionary mapping `{adaptive_key: new_css_selector}`.

        Returns:
            Freshly compiled `Plan` copy.

        Raises:
            KeyError: If any key in `mapping` does not match an `adaptive` selector in this schema.

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"price": T.css(".old", adaptive="price").text()})
            >>> p2 = p.with_selectors({"price": ".new"})
            >>> p2.extract("<span class='new'>$5</span>")
            {'price': '$5'}
        """
        seen: set = set()
        ir = _replace_adaptive(self._ir, mapping, seen)
        unknown = set(mapping) - seen
        if unknown:
            raise KeyError(f"no adaptive selector with key(s): {sorted(unknown)}")
        state = self.export_adaptive_store() if self._adaptive_store is None else None
        plan = Plan(ir, self._backend, adaptive_store=self._adaptive_store, adaptive_state=state, engine_strict=self._engine_strict, _ir=True, _extensions=self._extensions)
        plan._core.forget_adaptive_keys(list(mapping))
        plan._import_sample_state(self._export_sample_state())
        return plan

    def _export_sample_state(self) -> Optional[str]:
        fn = getattr(self._core, "export_sample_state", None)
        return str(fn()) if fn is not None else None

    def _import_sample_state(self, state: Optional[str]) -> None:
        if state is None:
            return
        fn = getattr(self._core, "import_sample_state", None)
        if fn is not None:
            fn(state)

    def repair_request(self, source: Any, *, meta: Optional[dict] = None, max_chars: int = 20000) -> Optional[Dict[str, Any]]:
        """Run extraction and build a ready-to-send repair payload dictionary if any `adaptive` selector missed.

        Args:
            source: Document to inspect.
            meta: Optional metadata dictionary.
            max_chars: Character cap passed to `distill()` for the returned page `skeleton`.

        Returns:
            Repair request dict (`misses`, `errors`, `skeleton`, `schema`), or `None` if everything matched.

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"x": T.css(".missing", adaptive="x").text()}, backend="lite")
            >>> req = p.repair_request("<div><p>hello</p></div>")
            >>> req is not None and req["misses"][0]["key"] == "x"
            True
        """
        return self._request_from(self.extract_detailed(source, meta=meta), source, max_chars)

    def _request_from(self, det: Detailed, source: Any, max_chars: int = 20000) -> Optional[Dict[str, Any]]:
        if not det.misses:
            return None
        try:
            skeleton: Optional[str] = distill(source, max_chars=max_chars)
        except ImportError:
            skeleton = None
        except TypeError:
            skeleton = distill(self._src(source), max_chars=max_chars)
        return {
            "task": "Each entry in `misses` is a CSS selector that no longer matches. Using `skeleton` (the page as it "
            "looks now) and the old `fingerprint` of the element (its `samples` are values the selector used to return), "
            "answer with a new CSS selector per key.",
            "misses": det.misses,
            "errors": det.errors,
            "skeleton": skeleton,
            "schema": self._ir,
        }

    def extract_or_repair(
        self,
        source: Any,
        repair: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        *,
        meta: Optional[dict] = None,
        fetch: Optional[Callable[..., Any]] = None,
        repair_batch: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        validate_repair: Optional[Union[Callable[..., Any], Dict[str, Any]]] = None,
        contract: Any = None,
        validation_samples: Optional[Sequence[Any]] = None,
        protect_fingerprints: bool = False,
        on_reject: Literal["pre_repair", "null", "raise"] = "pre_repair",
        dedup_fetch: bool = False,
    ) -> RepairResult:
        """Extract `source`, invoke `repair` / `repair_batch` on broken selectors, re-run, and return a patched `Plan`.

        When `contract`, `validation_samples`, or `protect_fingerprints=True` are provided, repair candidates are
        evaluated in an isolated in-memory `Plan` copy and rejected before mutating `self` or `adaptive_store` if
        classification, holdout samples, or the `DataContract` fail.

        Args:
            source: Input document.
            repair: Single-field repair callback receiving a repair request dict and returning `{key: css}` or `None`.
            meta: Optional metadata dictionary.
            fetch: Fetch callback if the schema uses `follow` or `paginate`.
            repair_batch: Batch repair callback grouping fields by container skeleton.
            validate_repair: Optional post-repair validator mapping or callable.
            contract: Optional `DataContract` (or dict spec) that repaired output must satisfy before promotion.
            validation_samples: Optional holdout documents that a repaired selector mapping must also pass on.
            protect_fingerprints: When `True`, block `auth_wall` / `challenge_stub` / `incomplete_shell` inputs and avoid
                mutating learned fingerprints on `empty_results` pages.
            on_reject: Policy when a repair or post-check violates `contract` / `validation_samples`:
                `"pre_repair"` (default, returns pre-repair output), `"null"` (returns `None`), or `"raise"`
                (raises `ContractViolationError`).
            dedup_fetch: When `False` (default), identical `fetch` requests replay by occurrence index within this
                call so independent `follow` fields keep distinct responses. Exceptions also consume a position.
                Set `True` to share the first response or exception across identical requests in this call.

        Returns:
            `RepairResult(data, plan, repaired, errors, misses)`.

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"price": T.css(".old", adaptive="price", threshold=0.99).text()}, backend="lite")
            >>> _ = p.extract("<div><span class='old'>$5</span></div>")
            >>> res = p.extract_or_repair("<div><em class='new'>$5</em></div>", repair=lambda r: {r["key"]: ".new"})
            >>> res.repaired, res.data, res.plan.extract("<div><em class='new'>$9</em></div>")
            (True, {'price': '$5'}, {'price': '$9'})
        """
        def _iso_copy(ir_doc: Any, state: Optional[str], sample_state: Optional[str] = None) -> "Plan":
            copy = Plan(
                ir_doc,
                self._backend,
                adaptive_store=None,
                adaptive_state=state,
                engine_strict=self._engine_strict,
                _ir=True,
                _extensions=self._extensions,
            )
            copy._import_sample_state(sample_state)
            return copy

        def _promote_state(src_plan: "Plan", dst_plan: "Plan", base_json: str) -> None:
            new_json = src_plan.export_adaptive_store()
            if new_json != base_json:
                dst_plan.import_adaptive_store(new_json)
            dst_plan._import_sample_state(src_plan._export_sample_state())

        if protect_fingerprints and self._backend != "json" and isinstance(source, (str, bytes, bytearray)):
            from .resilience import classify_document

            pcls = classify_document(decode_html(source))
            if not pcls.is_valid_sample:
                return RepairResult(
                    None,
                    self,
                    False,
                    [{"path": "$", "message": f"blocked {pcls.kind}: {pcls.reason}"}],
                    [],
                )
            if pcls.kind == "empty_results":
                empty_fetch = _FetchReplay(fetch, dedup=True).pass_fetcher() if dedup_fetch else fetch
                iso_det = (
                    _iso_copy(self._ir, self.export_adaptive_store(), self._export_sample_state())
                    ._drive(source, meta, empty_fetch, None)
                    .detailed()
                )
                return RepairResult(iso_det.data, self, False, iso_det.errors, [])

        if contract is None and validation_samples is None:
            direct_fetch = _FetchReplay(fetch, dedup=True).pass_fetcher() if dedup_fetch else fetch
            det = self._drive(
                source,
                meta,
                direct_fetch,
                repair,
                repair_batch=repair_batch,
                validate_repair=validate_repair,
                legacy_repair_payload=True,
            ).detailed()
            if det.repairs:
                return RepairResult(det.data, self.with_selectors(det.repairs), True, det.errors, det.misses)
            return RepairResult(det.data, self, False, det.errors, det.misses)

        from .resilience import ContractViolationError, DataContract, _invalid_holdout, evaluate_contract

        dc = DataContract.from_dict(contract) if isinstance(contract, dict) else contract
        source_replay = _FetchReplay(fetch, dedup=dedup_fetch)
        base_state = self.export_adaptive_store()
        base_sample_state = self._export_sample_state()
        pre_plan = _iso_copy(self._ir, base_state, base_sample_state)
        pre_det = pre_plan._drive(source, meta, source_replay.pass_fetcher(), None).detailed()
        if not pre_det.misses:
            if dc is not None:
                pre_rep = evaluate_contract(dc, pre_det)
                if not pre_rep.passed:
                    self._import_sample_state(pre_plan._export_sample_state())
                    msg = f"contract violation: {'; '.join(pre_rep.reasons)}"
                    errs = [*pre_det.errors, {"path": "$", "message": msg}]
                    out_val = None if on_reject == "null" else pre_det.data
                    if on_reject == "raise":
                        raise ContractViolationError(
                            msg,
                            report=pre_rep,
                            detailed=Detailed(out_val, errs, pre_det.misses, {}),
                        )
                    return RepairResult(out_val, self, False, errs, pre_det.misses)
            _promote_state(pre_plan, self, base_state)
            return RepairResult(pre_det.data, self, False, pre_det.errors, pre_det.misses)

        if protect_fingerprints and self._backend != "json" and validation_samples:
            rejection = _invalid_holdout(validation_samples)
            if rejection:
                self._import_sample_state(pre_plan._export_sample_state())
                message = f"repair rejected: {rejection}"
                errors = [*pre_det.errors, {"path": "$", "message": message}]
                data = None if on_reject == "null" else pre_det.data
                if on_reject == "raise":
                    raise ContractViolationError(message, detailed=Detailed(data, errors, pre_det.misses, {}))
                return RepairResult(data, self, False, errors, pre_det.misses)

        iso_det = (
            _iso_copy(self._ir, base_state, base_sample_state)
            ._drive(
                source,
                meta,
                source_replay.pass_fetcher(),
                repair,
                repair_batch=repair_batch,
                validate_repair=validate_repair,
                legacy_repair_payload=True,
            )
            .detailed()
        )
        if not iso_det.repairs:
            self._import_sample_state(pre_plan._export_sample_state())
            if dc is not None:
                miss_rep = evaluate_contract(dc, pre_det)
                if not miss_rep.passed:
                    msg = f"contract violation: {'; '.join(miss_rep.reasons)}"
                    errs = [*pre_det.errors, {"path": "$", "message": msg}]
                    out_val = None if on_reject == "null" else pre_det.data
                    if on_reject == "raise":
                        raise ContractViolationError(
                            msg,
                            report=miss_rep,
                            detailed=Detailed(out_val, errs, pre_det.misses, {}),
                        )
                    return RepairResult(out_val, self, False, errs, pre_det.misses)
            return RepairResult(pre_det.data, self, False, pre_det.errors, pre_det.misses)

        reject_reason: Optional[str] = None
        last_rep: Optional[Any] = None
        verified_source_det: Optional[Detailed] = None
        verified_cand_state: Optional[str] = None
        verified_sample_state: Optional[str] = None
        try:
            seen: set = set()
            cand_ir = _replace_adaptive(self._ir, iso_det.repairs, seen)
            cand_plan = _iso_copy(cand_ir, base_state, base_sample_state)
            cand_plan._core.forget_adaptive_keys(list(iso_det.repairs))
            samples = [source, *(validation_samples or ())]
            for idx, sample_doc in enumerate(samples):
                sample_fetch = (
                    source_replay.pass_fetcher()
                    if idx == 0
                    else _FetchReplay(fetch, dedup=dedup_fetch).pass_fetcher()
                )
                sample_det = cand_plan._drive(sample_doc, meta, sample_fetch, None).detailed()
                if idx == 0:
                    verified_source_det = sample_det
                    verified_cand_state = cand_plan.export_adaptive_store()
                    verified_sample_state = cand_plan._export_sample_state()
                else:
                    verified_sample_state = cand_plan._export_sample_state()
                if dc is not None:
                    rep = evaluate_contract(dc, sample_det)
                    if not rep.passed:
                        last_rep = rep
                        reject_reason = f"sample {idx}: {'; '.join(rep.reasons)}"
                        break
                elif sample_det.errors or sample_det.misses or sample_det.data in (None, [], {}):
                    reject_reason = f"sample {idx}: validation extraction returned incomplete or empty output"
                    break
        except (ValueError, KeyError, RuntimeError) as exc:
            reject_reason = str(exc)

        if reject_reason is not None or verified_source_det is None:
            self._import_sample_state(pre_plan._export_sample_state())
            reject_msg = f"repair rejected: {reject_reason or 'validation did not complete'}"
            errs = [*pre_det.errors, {"path": "$", "message": reject_msg}]
            out_val = None if on_reject == "null" else pre_det.data
            if on_reject == "raise":
                raise ContractViolationError(
                    reject_msg,
                    report=last_rep,
                    detailed=Detailed(out_val, errs, pre_det.misses, {}),
                )
            return RepairResult(out_val, self, False, errs, pre_det.misses)

        patched = self.with_selectors(iso_det.repairs)
        if verified_cand_state:
            patched.import_adaptive_store(verified_cand_state)
        patched._import_sample_state(verified_sample_state)
        return RepairResult(
            verified_source_det.data,
            patched,
            True,
            verified_source_det.errors,
            verified_source_det.misses,
        )

    def run_native(self, source: Any) -> int:
        """Parse and extract in Rust without constructing Python objects, returning extracted value count.

        Useful in benchmarks to isolate native parsing/execution time from Python object allocation cost.

        Args:
            source: Input document.

        Returns:
            Count of leaf/container values produced in Rust.

        Examples:
            >>> from oxide_parse import T, compile
            >>> compile({"a": T.css("b").text(), "b": T.css("i").text()}).run_native("<b>1</b><i>2</i>")
            3
        """
        return int(self._core.run_native(self._src(source)))

    def _batch_sources(self, sources: Iterable[Any], encoding: Optional[str] = None) -> Any:
        """Keep `list` or `tuple` inputs zero-copy when valid; consume other iterables in one pass."""
        if encoding is None and type(sources) in (list, tuple):
            if self._backend != "json" and all(
                type(s) is str or (type(s) is bytes and not _bytes_need_python_decode(s))
                for s in sources
            ):
                return sources
            if self._backend == "json" and all(isinstance(s, (str, bytes, bytearray)) for s in sources):
                return sources
        return [self._src(s, encoding=encoding) for s in sources]

    @overload
    def extract_batch(self, sources: Iterable[Any], *, threads: Optional[int] = None, errors: Literal["raise"] = "raise", encoding: Optional[str] = None) -> List[Any]: ...
    @overload
    def extract_batch(self, sources: Iterable[Any], *, threads: Optional[int] = None, errors: Literal["collect"], encoding: Optional[str] = None) -> Tuple[List[Any], List[Dict[str, Any]]]: ...
    @overload
    def extract_batch(self, sources: Iterable[Any], *, threads: Optional[int] = None, errors: str = "raise", encoding: Optional[str] = None) -> Any: ...

    def extract_batch(
        self,
        sources: Iterable[Any],
        *,
        threads: Optional[int] = None,
        errors: str = "raise",
        encoding: Optional[str] = None,
    ) -> Any:
        """Extract many documents in parallel on a Rayon thread pool with the GIL released.

        Args:
            sources: Iterable of documents (`list` and `tuple` run zero-copy; generators consume in a single pass).
            threads: Worker thread count (default: all logical CPU cores).
            errors: `"raise"` (default) raises on the first failed document and returns `results`; `"collect"` returns
                `(results, failures)` with `None` at failed indices and `{"index", "message"}` failure entries.
            encoding: Optional character encoding override for byte inputs.

        Returns:
            Result list when `errors="raise"`, or `(results, failures)` tuple when `errors="collect"`.

        Raises:
            ValueError: If `errors` is not `"raise"` or `"collect"`.

        Examples:
            >>> from oxide_parse import T, compile
            >>> plan = compile({"n": T.css("b").text().int()}, backend="auto")
            >>> plan.extract_batch(["<b>1</b>", "<b>2</b>"], threads=2)
            [{'n': 1}, {'n': 2}]
            >>> plan.extract_batch((s for s in ["<b>1</b>", "<b>bad</b>"]), errors="collect")[0]
            [{'n': 1}, None]
        """
        if errors not in ("raise", "collect"):
            raise ValueError('errors must be "raise" or "collect"')
        data, failed = self._core.extract_batch(self._batch_sources(sources, encoding=encoding), threads, errors == "collect")
        if errors == "raise":
            return data
        return data, [{"index": i, "message": m} for i, m in failed]

    def extract_many(self, sources: Iterable[Any], *, encoding: Optional[str] = None) -> list:
        """Extract many documents in parallel using Rayon's global thread pool (GIL released).

        Args:
            sources: Iterable of documents (`list`/`tuple` stay zero-copy; iterators consume in a single pass).
            encoding: Optional character encoding override for byte inputs.

        Returns:
            List of extracted results aligned with `sources`.

        Examples:
            >>> from oxide_parse import T, compile
            >>> compile({"n": T.css("b").text().int()}).extract_many(["<b>1</b>", b"<b>2</b>"])
            [{'n': 1}, {'n': 2}]
        """
        return self._core.extract_many(self._batch_sources(sources, encoding=encoding))

    @overload
    def extract_jsonl(self, source: Union[str, bytes, bytearray, Iterable[Union[str, bytes]]], *, errors: Literal["raise"] = "raise", encoding: str = "utf-8") -> List[Any]: ...
    @overload
    def extract_jsonl(self, source: Union[str, bytes, bytearray, Iterable[Union[str, bytes]]], *, errors: Literal["collect"], encoding: str = "utf-8") -> Tuple[List[Any], List[Dict[str, Any]]]: ...
    @overload
    def extract_jsonl(self, source: Union[str, bytes, bytearray, Iterable[Union[str, bytes]]], *, errors: str = "raise", encoding: str = "utf-8") -> Any: ...

    def extract_jsonl(
        self,
        source: Union[str, bytes, bytearray, Iterable[Union[str, bytes]]],
        *,
        errors: str = "raise",
        encoding: str = "utf-8",
    ) -> Any:
        """Extract every non-blank line of a JSON Lines (NDJSON) document or stream with a `json` plan.

        Args:
            source: JSONL `str`, `bytes`, `bytearray`, or line iterable (such as an open text/binary file handle).
            errors: `"raise"` (default) raises on invalid JSON or extraction failure; `"collect"` returns
                `(results, failures)` with `None` at failed indices and `{"index", "line", "message"}` error dicts.
            encoding: Encoding used to decode byte inputs or byte lines (default `"utf-8"`).

        Returns:
            List of extracted records when `errors="raise"`, or `(results, failures)` when `errors="collect"`.

        Raises:
            OxideParseError: If the plan does not use `backend="json"` or an error occurs with `errors="raise"`.
            ValueError: If `errors` is not `"raise"` or `"collect"`.

        Examples:
            >>> from oxide_parse import T, compile
            >>> p = compile({"id": T["id"].int()}, backend="json")
            >>> p.extract_jsonl('{"id": 1}\\n{"id": "2"}\\n')
            [{'id': 1}, {'id': 2}]
        """
        if errors not in ("raise", "collect"):
            raise ValueError('errors must be "raise" or "collect"')
        if self._backend != "json":
            raise OxideParseError('extract_jsonl() requires a plan compiled with backend="json"')
        lines: Iterable[Union[str, bytes, bytearray]]
        eff_enc = "utf-8-sig" if encoding.lower() in ("utf-8", "utf8") else encoding
        if isinstance(source, (bytes, bytearray)):
            lines = _jsonl_text_lines(source.decode(eff_enc, errors="replace"))
        elif isinstance(source, str):
            lines = _jsonl_text_lines(source)
        else:
            lines = source

        validate_first = errors == "raise" and not isinstance(source, (str, bytes, bytearray))
        results: List[Any] = []
        failures: List[Dict[str, Any]] = []
        first_error: Optional[str] = None
        for payloads, line_numbers in _jsonl_batches(lines, eff_enc, validate_first):
            offset = len(results)
            batch, failed = self.extract_batch(payloads, errors="collect")
            results.extend(batch)
            for failure in failed:
                index = failure["index"]
                line_no = line_numbers[index]
                message = failure["message"]
                # Rust parses each document. Only reparse failed rows for Python's
                # syntax diagnostics, which take precedence over extraction errors.
                if not validate_first:
                    try:
                        json.loads(payloads[index])
                    except ValueError as exc:
                        if errors == "raise":
                            raise OxideParseError(f"jsonl line {line_no}: {exc}") from exc
                        message = str(exc)
                if errors == "raise":
                    if first_error is None:
                        first_error = f"jsonl line {line_no}: {message}"
                else:
                    failures.append({"index": offset + index, "line": line_no, "message": message})
        if first_error is not None:
            raise OxideParseError(first_error)
        return (results, failures) if errors == "collect" else results

    @overload
    def extract_csv(self, source: Union[str, bytes, bytearray, Iterable[str]], *, delimiter: str = ",", quotechar: str = '"', fieldnames: Optional[Sequence[str]] = None, errors: Literal["raise"] = "raise", encoding: str = "utf-8") -> List[Any]: ...
    @overload
    def extract_csv(self, source: Union[str, bytes, bytearray, Iterable[str]], *, delimiter: str = ",", quotechar: str = '"', fieldnames: Optional[Sequence[str]] = None, errors: Literal["collect"], encoding: str = "utf-8") -> Tuple[List[Any], List[Dict[str, Any]]]: ...
    @overload
    def extract_csv(self, source: Union[str, bytes, bytearray, Iterable[str]], *, delimiter: str = ",", quotechar: str = '"', fieldnames: Optional[Sequence[str]] = None, errors: str = "raise", encoding: str = "utf-8") -> Any: ...

    def extract_csv(
        self,
        source: Union[str, bytes, bytearray, Iterable[str]],
        *,
        delimiter: str = ",",
        quotechar: str = '"',
        fieldnames: Optional[Sequence[str]] = None,
        errors: str = "raise",
        encoding: str = "utf-8",
    ) -> Any:
        """Extract rows of a CSV document (preserving quoted newlines and commas) using a `json` plan.

        Args:
            source: CSV `str`, `bytes`, `bytearray`, or text line iterable accepted by `csv.DictReader`.
            delimiter: Field separator character (default `","`).
            quotechar: Quoting character (default `'"'`).
            fieldnames: Optional column names; when `None`, the first CSV row supplies header keys.
            errors: `"raise"` (default) raises on extraction failure; `"collect"` returns `(results, failures)`.
            encoding: Encoding used when `source` is bytes (default `"utf-8"`).

        Returns:
            List of extracted row dicts/values when `errors="raise"`, or `(results, failures)` when `"collect"`.

        Raises:
            OxideParseError: If the plan does not use `backend="json"` or row extraction fails under `errors="raise"`.
            ValueError: If `errors` is not `"raise"` or `"collect"`.

        Examples:
            >>> from oxide_parse import T, compile
            >>> csv_src = 'name,note\\n"Ada","line 1\\nline 2, ok"\\n'
            >>> compile({"name": T["name"], "note": T["note"]}, backend="json").extract_csv(csv_src)
            [{'name': 'Ada', 'note': 'line 1\\nline 2, ok'}]
        """
        if errors not in ("raise", "collect"):
            raise ValueError('errors must be "raise" or "collect"')
        if self._backend != "json":
            raise OxideParseError('extract_csv() requires a plan compiled with backend="json"')
        stream: Iterable[str]
        eff_enc = "utf-8-sig" if encoding.lower() in ("utf-8", "utf8") else encoding
        if isinstance(source, (bytes, bytearray)):
            stream = io.StringIO(bytes(source).decode(eff_enc, errors="replace"), newline="")
        elif isinstance(source, str):
            stream = io.StringIO(source.lstrip("\ufeff"), newline="")
        else:
            stream = source

        raw_reader = csv.reader(stream, delimiter=delimiter, quotechar=quotechar)
        if fieldnames is not None:
            raw_headers = list(fieldnames)
        else:
            header_row = next(raw_reader, None)
            if header_row is None:
                return ([], []) if errors == "collect" else []
            raw_headers = header_row

        headers: List[str] = []
        seen_headers: Dict[str, int] = {}
        for col_idx, raw_h in enumerate(raw_headers):
            h = (raw_h.lstrip("\ufeff") if col_idx == 0 else raw_h).strip()
            if not h:
                h = f"col_{col_idx}"
            if h in seen_headers:
                n = seen_headers[h] + 1
                while f"{h}_{n}" in seen_headers:
                    n += 1
                seen_headers[h] = n
                h = f"{h}_{n}"
            seen_headers[h] = 1
            headers.append(h)

        results: List[Any] = []
        failures: List[Dict[str, Any]] = []
        ncols = len(headers)
        for idx, vals in enumerate(raw_reader):
            row_dict: Dict[str, Any] = {
                headers[c]: (vals[c] if c < len(vals) else None) for c in range(ncols)
            }
            if len(vals) > ncols:
                row_dict["_extra"] = vals[ncols:]
            try:
                results.append(self.extract(row_dict))
            except Exception as exc:
                if errors == "raise":
                    raise
                results.append(None)
                failures.append({"index": idx, "message": str(exc)})
        if errors == "raise":
            return results
        return results, failures

    # -- async -------------------------------------------------------------
    async def astart(self, source: Any, *, meta: Optional[dict] = None, encoding: Optional[str] = None) -> Session:
        """Async variant of `start()`, offloading parsing of large documents (>= 64 KiB) to a worker thread.

        Args:
            source: Document input.
            meta: Optional metadata dictionary.
            encoding: Optional character encoding override for byte inputs.

        Returns:
            Initialized `Session`.

        Examples:
            >>> sess = await plan.astart(html)  # doctest: +SKIP
        """
        text, merged_meta = self._prepare_source(source, meta, encoding)
        core = await _maybe_thread(self._core.start, len(text), text, self._meta(merged_meta))
        return Session(self, core)

    async def aextract(
        self,
        source: Any,
        *,
        meta: Optional[dict] = None,
        fetch: Optional[Callable[..., Any]] = None,
        repair: Optional[Callable[[Dict[str, Any]], Any]] = None,
        repair_batch: Optional[Callable[[Dict[str, Any]], Any]] = None,
        validate_repair: Optional[Union[Callable[..., Any], Dict[str, Any]]] = None,
        encoding: Optional[str] = None,
    ) -> Any:
        """Async extraction driver; runs pending fetches and repairs concurrently per round via `asyncio.gather`.

        Args:
            source: Document input.
            meta: Optional metadata dictionary.
            fetch: Sync or async `fetch(**request)` callback for `follow`/`paginate`.
            repair: Sync or async per-key repair callback.
            repair_batch: Sync or async container-grouped repair callback.
            validate_repair: Optional post-repair validator mapping or callable.
            encoding: Optional character encoding override for byte inputs.

        Returns:
            Extracted Python value.

        Examples:
            >>> data = await plan.aextract(html, fetch=afetch)  # doctest: +SKIP
        """
        sess = await self._adrive(
            source,
            meta,
            fetch,
            repair,
            repair_batch=repair_batch,
            validate_repair=validate_repair,
            encoding=encoding,
        )
        return sess.result()

    async def aextract_detailed(
        self,
        source: Any,
        *,
        meta: Optional[dict] = None,
        fetch: Optional[Callable[..., Any]] = None,
        repair: Optional[Callable[[Dict[str, Any]], Any]] = None,
        repair_batch: Optional[Callable[[Dict[str, Any]], Any]] = None,
        validate_repair: Optional[Union[Callable[..., Any], Dict[str, Any]]] = None,
        encoding: Optional[str] = None,
    ) -> Detailed:
        """Async variant of `extract_detailed()`.

        Args:
            source: Document input.
            meta: Optional metadata dictionary.
            fetch: Sync or async fetch callback.
            repair: Sync or async repair callback.
            repair_batch: Sync or async batch repair callback.
            validate_repair: Optional post-repair validator mapping or callable.
            encoding: Optional character encoding override for byte inputs.

        Returns:
            `Detailed` result object.

        Examples:
            >>> det = await plan.aextract_detailed(html, fetch=afetch)  # doctest: +SKIP
        """
        return (
            await self._adrive(
                source,
                meta,
                fetch,
                repair,
                repair_batch=repair_batch,
                validate_repair=validate_repair,
                encoding=encoding,
            )
        ).detailed()

    async def _adrive(
        self,
        source: Any,
        meta: Optional[dict],
        fetch: Optional[Callable[..., Any]],
        repair: Optional[Callable[[Dict[str, Any]], Any]] = None,
        repair_attempts: int = 2,
        repair_batch: Optional[Callable[[Dict[str, Any]], Any]] = None,
        validate_repair: Optional[Union[Callable[..., Any], Dict[str, Any]]] = None,
        encoding: Optional[str] = None,
    ) -> Session:
        sess = await self.astart(source, meta=meta, encoding=encoding)
        tries: Dict[Tuple[Any, str], int] = {}

        async def call(fn: Callable[..., Any], *args: Any, **kw: Any) -> Any:
            r = fn(*args, **kw)
            if inspect.isawaitable(r):
                r = await r
            return r

        wants_repairs = repair is not None or repair_batch is not None
        while True:
            reqs = sess.requests()
            fetches = [r for r in reqs if r["kind"] == "fetch"]
            repairs = [r for r in reqs if r["kind"] == "repair"] if wants_repairs else []
            if not fetches and not repairs:
                return sess
            if fetches and fetch is None:
                raise OxideParseError("schema contains follow/paginate(...) but no `fetch` was given")

            live: List[Dict[str, Any]] = []
            declined: List[Tuple[int, Any]] = []
            for r in repairs:
                slot = (r.get("doc"), r["key"])
                tries[slot] = tries.get(slot, 0) + 1
                if tries[slot] > repair_attempts:
                    declined.append((r["id"], None))
                else:
                    live.append(r)

            async def one_fetch(r: Dict[str, Any]) -> Tuple[str, int, Any]:
                try:
                    raw = await call(fetch, **r["params"])  # type: ignore[arg-type]
                    return ("ok", r["id"], sess._payload(raw, encoding=encoding))
                except Exception as exc:
                    if r.get("on_error", "raise") != "raise":
                        return ("fail", r["id"], f"{type(exc).__name__}: {exc}")
                    raise

            async def one_repair(r: Dict[str, Any]) -> List[Tuple[str, int, Any]]:
                return [("ok", r["id"], await call(repair, r))]  # type: ignore[arg-type]

            async def one_batch(batch: Dict[str, Any]) -> List[Tuple[str, int, Any]]:
                mapping = (await call(repair_batch, batch)) or {}  # type: ignore[arg-type]
                return [("ok", f["id"], {f["key"]: mapping[f["key"]]} if f["key"] in mapping else None) for f in batch["fields"]]

            jobs = [one_fetch(r) for r in fetches]
            if repair_batch is not None:
                repair_jobs = [one_batch(b) for b in _group_repairs(self._ir, live)]
            else:
                repair_jobs = [one_repair(r) for r in live]
            results = await asyncio.gather(*jobs, *repair_jobs)
            answers: List[Tuple[int, Any]] = list(declined)
            failures: List[Tuple[int, str]] = []
            for res in results:
                if isinstance(res, list):
                    for _, rid, payload in res:
                        answers.append((rid, payload))
                else:
                    tag, rid, payload = res
                    if tag == "fail":
                        failures.append((rid, payload))
                    else:
                        answers.append((rid, payload))
            if failures:
                sess.fail(failures)
            if answers:
                size = sum(
                    len(p[0] if isinstance(p, tuple) else p)
                    for _, p in answers
                    if isinstance(p[0] if isinstance(p, tuple) else p, (str, bytes, bytearray))
                )
                await _maybe_thread(sess._core.resume, size, answers)
            if validate_repair is not None and sess.done and any(isinstance(p, dict) and p for _, p in answers):
                rejections = self._validate_repairs(validate_repair, answers, sess.overrides, sess._core.peek_result())
                if rejections:
                    sess._core.reject_repairs(rejections)


async def _maybe_thread(fn, size, *args):
    if size >= _OFFLOAD_BYTES:
        return await asyncio.to_thread(fn, *args)
    return fn(*args)


def compile(schema: Any, backend: Backend = "html", **kw: Any) -> Plan:  # noqa: A001
    """Compile a schema (`dict`, `list`, `T` expression, or literal) into a reusable `Plan`.

    Args:
        schema: Extraction schema.
        backend: Execution backend (`"html"`, `"auto"`, `"stream"`, `"lite"`, `"scraper"`, or `"json"`).
        **kw: Additional `Plan` keyword options (`adaptive_store`, `adaptive_state`).

    Returns:
        Compiled `Plan`.

    Examples:
        >>> from oxide_parse import T, compile
        >>> plan = compile({"title": T.css("h1").text()}, backend="auto")
        >>> plan.extract("<h1>Hello</h1>")
        {'title': 'Hello'}
    """
    return Plan(schema, backend, **kw)


def extract(source: Any, schema: Any, **kw: Any) -> Any:
    """Convenience one-shot extraction that compiles `schema` for a single document.

    For repeated calls, prefer compiling once with `compile(schema)` and calling `plan.extract(doc)`.

    Args:
        source: Input document.
        schema: Extraction schema.
        **kw: `backend` (default `"html"`) plus any keyword arguments accepted by `Plan.extract()`.

    Returns:
        Extracted Python value.

    Examples:
        >>> from oxide_parse import T, extract
        >>> extract("<h1>Hi</h1>", {"h1": T.css("h1").text()}, backend="auto")
        {'h1': 'Hi'}
    """
    backend = kw.pop("backend", "html")
    return Plan(schema, backend).extract(source, **kw)
