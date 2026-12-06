"""Security regression tests covering audit findings F-01 through F-07."""

from __future__ import annotations

import asyncio
import io
import json
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, Dict, List

import pytest

import oxide_parse as op
from oxide_parse import (
    FORMATS,
    OxideParseError,
    Plan,
    T,
    acrawl,
    canonicalize_url,
    coalesce,
    compile,
    crawl,
    extract,
    follow,
    guard_fetch,
    if_,
    paginate,
    to_ir,
    validate_fetch_url,
)
from oxide_parse.__main__ import main as cli_main
from oxide_parse.formats import load_python_schema


def _run_cli(*argv: str) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_main(list(argv))
    return rc, out.getvalue(), err.getvalue()


# ---------------------------------------------------------------------------
# F-01: HTML5 / scraper DoS guards (deep nesting + huge attribute counts)
# ---------------------------------------------------------------------------


def test_f01_scraper_rejects_excessive_nesting_and_attr_count_quickly() -> None:
    deep_html = "<div>" * 20_000 + "ok" + "</div>" * 20_000
    attr_html = "<div " + " ".join(f"a{i}=1" for i in range(3_000)) + ">ok</div>"
    plan_default = compile(T.css("div").text())  # default backend="html" -> scraper
    plan_scraper = compile(T.css("div").text(), backend="scraper")
    plan_auto_dom = compile(T.css("div:has(> span)").text(), backend="auto")

    for payload in (deep_html, attr_html):
        for p in (plan_default, plan_scraper):
            t0 = time.perf_counter()
            with pytest.raises(OxideParseError):
                p.extract(payload)
            assert time.perf_counter() - t0 < 1.0

    # When auto escalates to scraper (e.g. :has()), the same limit applies.
    t0 = time.perf_counter()
    with pytest.raises(OxideParseError):
        plan_auto_dom.extract(deep_html)
    assert time.perf_counter() - t0 < 1.0


def test_f01_scraper_allows_valid_flat_and_moderate_nesting_while_lite_and_stream_stay_fast() -> None:
    flat_html = "".join(f"<p>item {i}</p>" for i in range(2_000))
    table_html = "<table>" + "<tr><td>cell</td></tr>" * 1_500 + "</table>"
    moderate_html = "<div>" * 200 + "leaf" + "</div>" * 200
    deep_html = "<div>" * 20_000 + "ok" + "</div>" * 20_000

    assert len(extract(flat_html, T.css("p").map(T.text()), backend="scraper")) == 2_000
    assert len(extract(table_html, T.css("td").map(T.text()), backend="scraper")) == 1_500
    assert extract(moderate_html, T.css("div").text(), backend="scraper") is not None

    for b in ("lite", "stream"):
        t0 = time.perf_counter()
        res = extract(deep_html, {"d": T.css("div").text()}, backend=b)
        assert res["d"] is not None
        assert time.perf_counter() - t0 < 1.0


# ---------------------------------------------------------------------------
# F-02: Safe AST evaluation of .py schemas (no arbitrary exec by default)
# ---------------------------------------------------------------------------


def test_f02_python_schema_blocks_arbitrary_code_execution_by_default(tmp_path: Path) -> None:
    marker = tmp_path / "pwned.txt"
    malicious = (
        f"open({str(marker)!r}, 'w').write('pwn')\n"
        "from oxide_parse import T\n"
        "schema = T.css('a').text()\n"
    )
    py_file = tmp_path / "malicious_schema.py"
    py_file.write_text(malicious, encoding="utf-8")

    with pytest.raises(ValueError):
        FORMATS.loads(malicious, "python")
    assert not marker.exists()

    with pytest.raises(ValueError):
        Plan.from_python(malicious)
    assert not marker.exists()

    with pytest.raises(ValueError):
        Plan.load(py_file)
    assert not marker.exists()

    html_file = tmp_path / "page.html"
    html_file.write_text("<a>ok</a>", encoding="utf-8")
    for argv in (
        ("validate", str(py_file)),
        ("decompile", str(py_file)),
        ("run", str(py_file), str(html_file)),
    ):
        rc, _out, _err = _run_cli(*argv)
        assert rc == 1
        assert not marker.exists()


def test_f02_python_schema_allows_rich_dsl_and_explicit_allow_exec(tmp_path: Path) -> None:
    dsl_schema = """
from oxide_parse import T, Expr, if_, coalesce, follow, paginate, to_ir
import oxide_parse as op

link = T.css("a.next").attr("href").url(schemes=("http", "https"))
title = coalesce(T.css("h1").text(), T.css("title").text()).strip()
items = T.css("li").map(T.text())[:2]
flags = T.css(".badge").exists() & ~T.css(".hidden").exists() | (T.css(".n").count() == 0)
cond = if_(flags, "yes", "no")

schema = {
    "title": title,
    "next": link,
    "items": items,
    "cond": cond,
    "paged": paginate(T.css("li").map(T.text()), next=link, max_pages=2),
    "followed": follow(T.css("a.detail").attr("href"), {"h": T.css("h1").text()}),
    "via_op": op.T.css("p").text(),
}
"""
    loaded = load_python_schema(dsl_schema)
    ir = to_ir(loaded)
    assert "object" in ir
    assert any(
        isinstance(op_item, dict) and op_item.get("resolve_url", {}).get("schemes") == ["http", "https"]
        for op_item in ir["object"]["next"]["pipe"]
    )

    p = Plan.from_python(dsl_schema)
    out = p.extract(
        "<h1>  Hi </h1><span class='badge'>1</span><a class='next' href='https://ex.test/p2'>next</a><ul><li>a</li><li>b</li><li>c</li></ul>",
        fetch=lambda **_: "<ul><li>d</li></ul>",
    )
    assert out["title"] == "Hi"
    assert out["next"] == "https://ex.test/p2"
    assert out["items"] == ["a", "b"]
    assert out["cond"] == "yes"
    assert out["paged"] == ["a", "b", "c", "d"]

    # Explicit opt-in allow_exec continues to support arbitrary Python schemas.
    marker = tmp_path / "allowed.txt"
    opt_in = (
        f"open({str(marker)!r}, 'w').write('ok')\n"
        "from oxide_parse import T\n"
        "schema = T.css('p').text()\n"
    )
    py_file = tmp_path / "opt_in.py"
    py_file.write_text(opt_in, encoding="utf-8")
    html_file = tmp_path / "page.html"
    html_file.write_text("<p>hello</p>", encoding="utf-8")

    p2 = Plan.from_python(opt_in, allow_exec=True)
    assert p2.extract("<p>hello</p>") == "hello"
    assert marker.read_text(encoding="utf-8") == "ok"

    marker.unlink()
    rc, stdout, stderr = _run_cli("run", "--allow-exec", str(py_file), str(html_file))
    assert rc == 0, stderr
    assert json.loads(stdout) == "hello"
    assert marker.read_text(encoding="utf-8") == "ok"


# ---------------------------------------------------------------------------
# F-03: SSRF guards (validate_fetch_url, guard_fetch, crawl/acrawl defaults)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "file:///C:/Windows/win.ini",
        "gopher://127.0.0.1:6379/_PING",
        "http://127.0.0.1:8080/",
        "http://[::1]:8080/",
        "http://[::ffff:169.254.169.254]/",
        "http://0x7f000001/",
        "http://2130706433/",
        "http://localhost/",
        "https://user:pass@example.com/",
    ],
)
def test_f03_ssrf_guards_block_internal_and_unsafe_urls(bad_url: str) -> None:
    with pytest.raises(OxideParseError):
        validate_fetch_url(bad_url)

    seen: List[str] = []
    guarded = guard_fetch(lambda url: seen.append(url) or f"body:{url}")
    with pytest.raises(OxideParseError):
        guarded(bad_url)
    assert seen == []


def test_f03_guard_fetch_sync_async_and_crawl_defaults() -> None:
    assert validate_fetch_url("https://ex.test/p") == "https://ex.test/p"

    # Guard handles positional url, keyword url, and async fetchers.
    calls: List[str] = []
    sync_fn = guard_fetch(lambda **req: calls.append(req["url"]) or "ok")
    assert sync_fn(url="https://ex.test/a") == "ok"
    with pytest.raises(OxideParseError):
        sync_fn(url="http://127.0.0.1/secret")

    async def _raw_async(url: str) -> str:
        return f"async:{url}"

    async_fn = guard_fetch(_raw_async)

    async def _run() -> None:
        assert await async_fn("https://ex.test/b") == "async:https://ex.test/b"
        with pytest.raises(OxideParseError):
            await async_fn("http://169.254.169.254/latest/meta-data/")

    asyncio.run(_run())
    assert calls == ["https://ex.test/a"]

    # crawl() and acrawl() block private/non-HTTP links by default (allow_private=False).
    fetched: List[str] = []
    pages = {
        "https://ex.test/": (
            '<a href="http://169.254.169.254/latest/meta-data/">imds</a>'
            '<a href="http://127.0.0.1:8080/">loopback</a>'
            '<a href="file:///etc/passwd">file</a>'
            '<a href="https://public.test/ok">ok</a>'
        ),
        "https://public.test/ok": "<p>done</p>",
    }

    def fetch(url: str) -> str:
        fetched.append(url)
        return pages[url]

    out = crawl("https://ex.test/", T.css("p").text(), fetch=fetch, same_domain=False, max_pages=10)
    assert fetched == ["https://ex.test/", "https://public.test/ok"]
    assert len(out) == 2

    fetched_async: List[str] = []

    async def afetch(url: str) -> str:
        fetched_async.append(url)
        return pages[url]

    out_async = asyncio.run(
        acrawl("https://ex.test/", T.css("p").text(), fetch=afetch, same_domain=False, max_pages=10)
    )
    assert fetched_async == ["https://ex.test/", "https://public.test/ok"]
    assert len(out_async) == 2


# ---------------------------------------------------------------------------
# F-04: crawl(allow_prefixes=...) URL-component boundary checks
# ---------------------------------------------------------------------------


def test_f04_crawl_allow_prefixes_enforces_authority_and_path_boundaries() -> None:
    pages = {
        "https://example.com/docs": (
            '<a href="https://example.com@evil.test/docs">userinfo</a>'
            '<a href="https://example.com.evil.test/docs">lookalike</a>'
            '<a href="https://example.com:8443/docs">port</a>'
            '<a href="https://example.com/docs-evil">sibling</a>'
            '<a href="https://example.com/docs/a">valid</a>'
        ),
        "https://example.com/docs/a": "<h1>A</h1>",
    }
    visited: List[str] = []

    def fetch(url: str) -> str:
        visited.append(url)
        return pages.get(url, "")

    res = crawl(
        "https://example.com/docs",
        T.css("h1").text(),
        fetch=fetch,
        same_domain=False,
        allow_prefixes=["https://example.com/docs"],
        max_pages=10,
    )
    assert visited == ["https://example.com/docs", "https://example.com/docs/a"]
    assert [r.url for r in res] == ["https://example.com/docs", "https://example.com/docs/a"]


# ---------------------------------------------------------------------------
# F-05: canonicalize_url IPv6 brackets, userinfo stripping, invalid port
# ---------------------------------------------------------------------------


def test_f05_canonicalize_url_ipv6_userinfo_and_invalid_port() -> None:
    assert canonicalize_url("http://[::1]:8080/a?b=2&a=1#f") == "http://[::1]:8080/a?a=1&b=2"
    assert canonicalize_url("http://[2001:DB8::1]:80/") == "http://[2001:db8::1]/"
    assert canonicalize_url("https://user:pass@Example.com/p") == "https://example.com/p"
    assert canonicalize_url("http://example.com:99999/p") is None
    assert canonicalize_url("javascript:alert(1)") is None


# ---------------------------------------------------------------------------
# F-06: XPath descendant chain linear / polynomial blowup guard
# ---------------------------------------------------------------------------


def test_f06_xpath_deep_descendant_chain_completes_quickly() -> None:
    html = "<div>" * 3_000 + "x" + "</div>" * 3_000
    t0 = time.perf_counter()
    res = compile(T.xpath("//div" * 12), backend="lite").extract(html)
    elapsed = time.perf_counter() - t0
    assert isinstance(res, list)
    assert len(res) == 2_989
    assert elapsed < 1.0


# ---------------------------------------------------------------------------
# F-07: T.url(schemes=...) filtering and paginate javascript/data/vbscript stop
# ---------------------------------------------------------------------------


def test_f07_url_schemes_filter_and_paginate_noop_schemes() -> None:
    html = (
        '<a id="js" href="javascript:alert(1)">js</a>'
        '<a id="data" href="data:text/html,x">data</a>'
        '<a id="file" href="file:///etc/passwd">file</a>'
        '<a id="rel" href="next?x=1">rel</a>'
    )
    filtered_schema = {
        "js": T.css("#js").attr("href").url(schemes=("http", "https")),
        "data": T.css("#data").attr("href").url(schemes=("http", "https")),
        "file": T.css("#file").attr("href").url(schemes=("http", "https")),
        "rel": T.css("#rel").attr("href").url(schemes=("http", "https")),
    }
    for b in ("stream", "lite", "scraper"):
        out = compile(filtered_schema, backend=b).extract(html, meta={"base_url": "https://example.com/a/"})
        assert out == {
            "js": None,
            "data": None,
            "file": None,
            "rel": "https://example.com/a/next?x=1",
        }

    # Backwards compatibility: default T.url() still preserves RFC 3986 schemes.
    assert extract(html, T.css("#js").attr("href").url()) == "javascript:alert(1)"

    # paginate treats javascript:, vbscript:, and data: as no-op and stops without fetching.
    fetched: List[str] = []
    schema = paginate(T.css("p").map(T.text()), next=T.css("a.next").attr("href"), max_pages=5)
    res = compile(schema, backend="lite").extract(
        '<p>p1</p><a class="next" href="javascript:void(0)">next</a>',
        fetch=lambda **req: fetched.append(req["url"]) or "<p>bad</p>",
    )
    assert fetched == []
    assert res == ["p1"]


def test_public_exports_still_present() -> None:
    for sym in ("validate_fetch_url", "guard_fetch", "canonicalize_url", "crawl", "acrawl"):
        assert hasattr(op, sym)
