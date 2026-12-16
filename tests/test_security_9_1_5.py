"""Security regression tests for 9.1.5 audit findings (V-1 through V-6)."""
from __future__ import annotations

import io
import pathlib
import time
import traceback
import zlib

import pytest

from oxide_parse import (
    OxideParseError,
    T,
    canonicalize_url,
    compile,
    crawl,
    decode_html,
    extract_pdf_text,
    validate_fetch_url,
)
from oxide_parse import plan as plan_mod


def _pdf(body: bytes, header: bytes = b"<< >>") -> bytes:
    return b"%PDF-1.4\n1 0 obj\n" + header + b"\nstream\n" + body + b"\nendstream\nendobj\n"


def _bounded(fn, seconds: float):
    t = time.perf_counter()
    try:
        return fn()
    finally:
        elapsed = time.perf_counter() - t
        assert elapsed < seconds, f"took {elapsed:.2f}s (limit {seconds:.2f}s)"


# -- V-1: PDF extraction correctness and linear/bounded resource limits --------------------------------------------------
def test_pdf_plain_and_flate_still_extract() -> None:
    plain = _pdf(b"BT /F1 12 Tf (Hello PDF) Tj ET")
    assert extract_pdf_text(plain) == "Hello PDF"
    flate = _pdf(zlib.compress(b"BT (Compressed) Tj ET"), b"<< /Filter /FlateDecode >>")
    assert extract_pdf_text(flate) == "Compressed"


def test_pdf_tounicode_cmap_still_works() -> None:
    cmap = b"beginbfchar\n<0001> <0048>\n<0002> <0069>\nendbfchar\nbeginbfrange\n<0010> <0012> <0041>\nendbfrange\n"
    content = b"BT <00010002> Tj <001000110012> Tj ET"
    assert extract_pdf_text(_pdf(cmap) + _pdf(content)).replace("\n", "") == "HiABC"


@pytest.mark.parametrize("body", [b" " * 400_000, b"stream\n" * 60_000, b"x stream\n" * 40_000, b"<< " * 100_000])
def test_pdf_stream_scanner_is_linear(body: bytes) -> None:
    assert _bounded(lambda: extract_pdf_text(b"%PDF-1.4\n" + body), 2.0) == ""


def test_pdf_comment_stream_before_real_object_does_not_swallow_stream() -> None:
    real_obj = b"1 0 obj\n<< /Filter /FlateDecode >>\nstream\n" + zlib.compress(b"BT (OK) Tj ET") + b"\nendstream\nendobj\n"
    pdf = b"%PDF-1.4\n% comment containing stream\n" + real_obj + b"%%EOF\n"
    assert extract_pdf_text(pdf) == "OK"


def test_pdf_flate_bomb_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_mod, "_PDF_MAX_STREAM_BYTES", 4 * 1024 * 1024)
    co = zlib.compressobj(9)
    z = b"".join(co.compress(b"\0" * (1 << 20)) for _ in range(64)) + co.flush()
    with pytest.raises(ValueError, match="safety limit"):
        _bounded(lambda: extract_pdf_text(_pdf(z, b"<< /Filter /FlateDecode >>")), 5.0)


def test_pdf_cmap_entry_budget() -> None:
    rows = b"\n".join(b"<%08X> <%08X> <0041>" % (0x10000 + i * 0x1000, 0x10FFF + i * 0x1000) for i in range(2000))
    pdf = _pdf(b"beginbfrange\n" + rows + b"\nendbfrange\n")
    with pytest.raises(ValueError, match="safety limit"):
        _bounded(lambda: extract_pdf_text(pdf), 5.0)


def test_pdf_cmap_wide_codes_and_many_tokens_are_bounded() -> None:
    ents = b"\n".join(b"<" + b"A" * w + b"> <0041>" for w in range(1, 1200))
    content = b"BT <" + b"00" * 20_000 + b"> Tj ET"
    _bounded(lambda: extract_pdf_text(_pdf(b"beginbfchar\n" + ents + b"\nendbfchar\n" + content)), 3.0)

    many_literals = b" ".join(b"(a)" for _ in range(150_000))
    _bounded(lambda: extract_pdf_text(_pdf(b"BT " + many_literals + b" (end) Tj ET")), 3.0)


def test_pdf_input_limits_on_bytes_path_and_stream(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plan_mod, "_PDF_MAX_INPUT_BYTES", 1024)
    oversized = b"%PDF-1.4\n" + b"A" * 2048
    for source in (oversized, bytearray(oversized), oversized.decode("latin-1")):
        with pytest.raises(ValueError, match="safety limit"):
            extract_pdf_text(source)
    pdf_file = tmp_path / "big.pdf"
    pdf_file.write_bytes(oversized)
    with pytest.raises(ValueError, match="safety limit"):
        extract_pdf_text(pdf_file)
    with pytest.raises(ValueError, match="safety limit"):
        extract_pdf_text(io.BytesIO(oversized))


def test_pdf_stream_never_retries_unbounded_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenReader:
        def read(self, size: int = -1) -> bytes:
            assert size > 0
            raise TypeError("reader failed")

    with pytest.raises(TypeError, match="reader failed"):
        extract_pdf_text(BrokenReader())

    class ShortReader(io.BytesIO):
        def read(self, size: int = -1) -> bytes:
            assert size > 0
            return super().read(min(7, size))

    pdf = _pdf(b"BT (Short reads) Tj ET")
    monkeypatch.setattr(plan_mod, "_PDF_MAX_INPUT_BYTES", len(pdf))
    assert extract_pdf_text(ShortReader(pdf)) == "Short reads"
    with pytest.raises(ValueError, match="safety limit"):
        extract_pdf_text(ShortReader(pdf + b"x"))


@pytest.mark.parametrize("size_hint", [None, 0, 8])
def test_pdf_path_uses_bounded_read(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, size_hint: int | None
) -> None:
    payload = _pdf(b"BT (Document) Tj ET")
    observed_size = len(payload) if size_hint is None else size_hint
    path = tmp_path / "document.pdf"
    path.write_bytes(payload[:observed_size])
    budget = len(payload) + 9
    monkeypatch.setattr(plan_mod, "_PDF_MAX_INPUT_BYTES", budget - 1)
    reads: list[tuple[int, int]] = []

    class TrackingReader(io.BytesIO):
        def read(self, size: int = -1) -> bytes:
            data = super().read(size)
            reads.append((size, len(data)))
            return data

    with monkeypatch.context() as scoped:
        scoped.setattr(pathlib.Path, "open", lambda *_args, **_kwargs: TrackingReader(payload))
        assert extract_pdf_text(path) == "Document"
    assert reads[0][0] == observed_size + 1
    assert (len(reads) == 1) == (size_hint is None)
    bytes_read = 0
    for requested, consumed in reads:
        assert 0 < requested <= budget - bytes_read
        bytes_read += consumed
    assert bytes_read == len(payload)


# -- V-6: opt-out filesystem path resolution on untrusted str/Path inputs -----------------------------------------------
def test_pdf_allow_paths_false_blocks_path_lookup(tmp_path: pathlib.Path) -> None:
    secret = tmp_path / "doc.pdf"
    secret.write_bytes(_pdf(b"BT (Secret) Tj ET"))
    with pytest.raises(ValueError, match="allow_paths=False"):
        extract_pdf_text(str(secret), allow_paths=False)
    with pytest.raises(ValueError, match="allow_paths=False"):
        extract_pdf_text(tmp_path / "does_not_exist.pdf", allow_paths=False)
    assert extract_pdf_text(secret.read_bytes(), allow_paths=False) == "Secret"
    assert extract_pdf_text(_pdf(b"BT (Inline) Tj ET").decode("latin-1"), allow_paths=False) == "Inline"


# -- V-2: unsafe/non-WHATWG charset smuggling ----------------------------------------------------------------------------
@pytest.mark.parametrize(
    "label",
    ["utf-7", "UTF-7", "utf7", "unicode-1-1-utf-7", "unicode_escape", "raw_unicode_escape", "punycode", "rot13"],
)
def test_unsafe_charsets_are_ignored(label: str) -> None:
    raw = f'<meta charset="{label}"><p>+ADw-script+AD4-alert(1)+ADw-/script+AD4-</p>\\u003cb\\u003e'.encode()
    out = decode_html(raw)
    assert "<script>" not in out and "<b>" not in out
    assert "+ADw-script+AD4-" in out
    assert "<script>" not in decode_html(b"<p>+ADw-script+AD4-</p>", content_type=f"text/html; charset={label}")
    assert "<script>" not in decode_html(b"<p>+ADw-script+AD4-</p>", encoding=label)
    assert "<script>" not in decode_html(f'<?xml version="1.0" encoding="{label}"?><p>+ADw-script+AD4-</p>'.encode())
    extracted = compile(T.css("p").html()).extract(raw)
    assert "<script>" not in extracted and "<b>" not in extracted


def test_regular_charsets_still_work() -> None:
    raw = '<meta charset="windows-1251"><p>Привет</p>'.encode("windows-1251")
    assert "Привет" in decode_html(raw)
    assert "Привет" in decode_html("Привет".encode("koi8-r"), encoding="koi8-r")


# -- V-3: Unicode-dot / fullwidth host guard bypass ---------------------------------------------------------------------
@pytest.mark.parametrize(
    ("url", "reason", "redacted"),
    [
        ("https://test-name:test-secret@ok.example/", "userinfo", ("test-name", "test-secret")),
        ("https://ok.example:invalid-port/?token=test-secret", "malformed URL", ("invalid-port", "test-secret")),
        ("ftp://ok.example/?token=test-secret", "scheme", ("test-secret",)),
    ],
)
def test_fetch_validation_errors_redact_url_data(url: str, reason: str, redacted: tuple[str, ...]) -> None:
    with pytest.raises(OxideParseError, match=reason) as caught:
        validate_fetch_url(url)
    error = caught.value
    formatted = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    assert all(part not in formatted for part in redacted)


@pytest.mark.parametrize(
    "url",
    [
        "http://127\u30020\u30020\u30021/",
        "http://127\uff0e0\uff0e0\uff0e1/",
        "http://127\uff611\uff611\uff611/",
        "http://\uff11\uff12\uff17.0.0.1/",
        "http://localhost\u3002/",
        "http://169\u3002254\u3002169\u3002254/latest/meta-data/",
    ],
)
def test_unicode_dot_hosts_are_private(url: str) -> None:
    with pytest.raises(OxideParseError):
        validate_fetch_url(url)


def test_idn_public_hosts_still_allowed() -> None:
    assert validate_fetch_url("https://ok.example/") == "https://ok.example/"
    assert validate_fetch_url("https://пример.рф/") == "https://пример.рф/"
    assert validate_fetch_url("https://пример.рф/", allowed_hosts=["пример.рф"]) == "https://пример.рф/"
    assert validate_fetch_url("https://пример.рф/", allowed_hosts=["xn--e1afmkfd.xn--p1ai"]) == "https://пример.рф/"


def test_canonicalize_normalizes_idna_host() -> None:
    assert canonicalize_url("http://127\u30020\u30020\u30021/x") == "http://127.0.0.1/x"
    assert canonicalize_url("https://Пример.РФ/a") == "https://xn--e1afmkfd.xn--p1ai/a"


def test_crawl_does_not_follow_unicode_dot_loopback() -> None:
    pages = {"https://example.com/": '<a href="http://127\u30020\u30020\u30021/secret">x</a><a href="/ok">ok</a>'}
    seen: list[str] = []

    def fetch(url: str) -> str:
        seen.append(url)
        return pages.get(url, "<p>x</p>")

    crawl("https://example.com/", T.css("p").text().default(""), fetch=fetch, same_domain=False, max_depth=1)
    assert seen == ["https://example.com/", "https://example.com/ok"]


# -- V-5: XPath root-path memoization & safety step budget --------------------------------------------------------------
@pytest.mark.parametrize("backend", ["lite", "scraper"])
def test_xpath_root_subpath_is_memoized(backend: str) -> None:
    pytest.importorskip("oxide_parse._core")
    doc = "<html><body>" + "<span>x</span>" * 4000 + "</body></html>"
    plan = compile(T.xpath("count(//span[count(//span)>0])"), backend=backend)
    val = _bounded(lambda: plan.extract(doc), 1.5)
    assert val == 4000.0


def test_xpath_correlated_path_hits_safety_budget() -> None:
    pytest.importorskip("oxide_parse._core")
    doc = "<html><body>" + "<i>x</i>" * 1500 + "</body></html>"
    plan = compile(T.xpath("count(//i[preceding::i[following::i]])"), backend="lite")
    with pytest.raises(OxideParseError, match="safety budget"):
        _bounded(lambda: plan.extract(doc), 2.5)
