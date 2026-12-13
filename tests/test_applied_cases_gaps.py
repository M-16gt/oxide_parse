"""Comprehensive applied-cases regression suite across all 14 documented coverage areas.

Includes:
- Multi-hop catalog -> detail -> JSON API chains with partial errors
- WPT corrupt HTML tables + live headless Edge CDP DOM comparison
- Conflicting metadata & Next.js Pages/App Router RSC state extraction
- Static CSS Selectors L4, fragment/scripting modes, and live :hover/:focus in Edge CDP
- WHATWG encoding conflict matrix, BOM-less UTF-16, bogus label fallback
- WHATWG srcset validation & deduplication
- XML namespaces & XML XPath
- JSON/JSONL/CSV edge cases (BOM, empty/duplicate headers, ragged rows)
- Multi-locale currency/number normalization & cross-engine parity
- Partial failure tolerance on follow/paginate & crawl(..., sort_query=False)
- Adaptive sequential redesigns, sample tie-breaking, concurrent FileStore locking
- CommonMark Markdown fidelity
- Migration & competitor parity (lxml, parsel, beautifulsoup4, selectolax)
- Live headless Edge CDP dynamics (click pagination, Shadow DOM, iframe) & binary PDF/OCR extraction
"""
from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import http.server
import json
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
import zlib

import pytest

from oxide_parse import (
    Plan,
    T,
    acrawl,
    canonicalize_url,
    compile,
    crawl,
    decode_html,
    extract_pdf_text,
    follow,
    markdown,
    paginate,
)
from oxide_parse.migrate import from_crawl4ai, from_selector_map


# ---------------------------------------------------------------------------
# Pure-stdlib headless Edge CDP harness (RFC 6455 WebSocket + ThreadingHTTPServer)
# ---------------------------------------------------------------------------

def _find_browser_exe() -> pathlib.Path | None:
    candidates = [
        pathlib.Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        pathlib.Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        pathlib.Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ]
    for path in candidates:
        if path.exists():
            return path
    for name in ("msedge", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return pathlib.Path(found)
    return None


class _MiniCdpClient:
    def __init__(self, ws_url: str) -> None:
        assert ws_url.startswith("ws://")
        rest = ws_url[5:]
        host_port, path = rest.split("/", 1)
        host, port_s = host_port.split(":", 1)
        self.sock = socket.create_connection((host, int(port_s)), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self.sock.sendall(req)
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake closed unexpectedly")
            buf.extend(chunk)
        header_end = buf.index(b"\r\n\r\n") + 4
        head_str = buf[:header_end].decode("latin-1")
        if " 101 " not in head_str.splitlines()[0]:
            raise RuntimeError(f"WebSocket handshake rejected: {head_str.splitlines()[0]}")
        self._rx = bytearray(buf[header_end:])
        self._msg_id = 0

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def _read_exact(self, n: int) -> bytes:
        while len(self._rx) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("CDP socket closed while reading")
            self._rx.extend(chunk)
        out = bytes(self._rx[:n])
        del self._rx[:n]
        return out

    def _send_frame(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask_key = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack(">H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack(">Q", length))
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i & 3] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> dict:
        chunks = bytearray()
        while True:
            b1, b2 = self._read_exact(2)
            fin = (b1 & 0x80) != 0
            opcode = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if masked else b""
            data = self._read_exact(length)
            if masked:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if opcode == 0x8:
                raise RuntimeError("CDP WebSocket closed by browser")
            if opcode == 0x9:
                # Pong
                continue
            chunks.extend(data)
            if fin:
                return json.loads(chunks.decode("utf-8"))

    def call(self, method: str, params: dict | None = None) -> dict:
        self._msg_id += 1
        cid = self._msg_id
        self._send_frame(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            msg = self._recv_message()
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                return msg.get("result", {})

    def eval_js(self, expr: str):
        res = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")


def _launch_cdp_browser(routes: dict[str, bytes]):
    exe = _find_browser_exe()
    if exe is None:
        pytest.skip("Headless Chromium/Edge binary not available")

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            body = routes.get(path)
            if body is None:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            ctype = "application/json; charset=utf-8" if path.endswith(".json") else "text/html; charset=utf-8"
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port_http = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    tmp_dir = tempfile.mkdtemp(prefix="oxide_cdp_")
    proc = subprocess.Popen(
        [
            str(exe),
            "--headless=new",
            "--remote-debugging-port=0",
            f"--user-data-dir={tmp_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--remote-allow-origins=*",
            "--disable-gpu",
            "--disable-extensions",
            "--disable-background-networking",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client: _MiniCdpClient | None = None
    try:
        active_file = pathlib.Path(tmp_dir) / "DevToolsActivePort"
        deadline = time.monotonic() + 15.0
        # Edge can hold an exclusive write handle briefly after creating the file.
        while True:
            try:
                lines = active_file.read_text(encoding="utf-8").splitlines()
            except (FileNotFoundError, PermissionError):
                lines = []
            if len(lines) >= 2 and lines[0].strip().isdigit():
                cdp_port = int(lines[0].strip())
                break
            if time.monotonic() > deadline:
                raise TimeoutError("Timed out waiting for DevToolsActivePort")
            time.sleep(0.05)
        # Discover page target WebSocket URL
        ws_url = None
        for _ in range(40):
            with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=2) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
            page_targets = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")]
            if page_targets:
                ws_url = page_targets[0]["webSocketDebuggerUrl"]
                break
            time.sleep(0.05)
        assert ws_url is not None
        client = _MiniCdpClient(ws_url)
        client.call("Page.enable")
        client.call("Runtime.enable")
        client.call("DOM.enable")
        client.call("CSS.enable")
        return client, f"http://127.0.0.1:{port_http}", lambda: _cleanup_cdp(client, proc, server, tmp_dir)
    except Exception:
        _cleanup_cdp(client, proc, server, tmp_dir)
        raise


def _cleanup_cdp(client, proc, server, tmp_dir: str) -> None:
    if client is not None:
        client.close()
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        server.shutdown()
        server.server_close()
    except Exception:
        pass
    shutil.rmtree(tmp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Row 1: Catalogs & Cards (multi-hop network + format switch + partial errors)
# ---------------------------------------------------------------------------

def test_row1_catalog_chain_with_format_switch_and_partial_errors():
    pages = {
        "https://shop.test/cat/1": (
            "<article class='card' data-sku='S1'><a href='/item/1'>One</a></article>"
            "<article class='card' data-sku='S2'><a href='/item/bad'>Two</a></article>"
            "<a class='next' href='/cat/2'>Next</a>"
        ),
        "https://shop.test/cat/2": "<article class='card' data-sku='S3'><a href='/item/3'>Three</a></article>",
        "https://shop.test/item/1": "<h1>One</h1><script id='api' type='application/json'>{\"stockUrl\":\"/api/stock/1\"}</script>",
        "https://shop.test/item/3": "<h1>Three</h1><script id='api' type='application/json'>{\"stockUrl\":\"/api/stock/3\"}</script>",
        "https://shop.test/api/stock/1": '{"qty": 7, "ok": true}',
        # /api/stock/3 will raise 503 during fetch -> tolerated via on_error="null" + default(-1)
    }

    def fetch(url: str, **_):
        if url not in pages:
            raise RuntimeError(f"HTTP 503 for {url}")
        return pages[url]

    item_schema = {
        "name": T.css("h1").text(),
        "stock": follow(
            T.css("#api").text().parse_json()["stockUrl"].url(),
            T["qty"].int(),
            format="json",
            on_error="null",
        ).default(-1),
    }
    schema = paginate(
        T.css(".card").map(
            {
                "sku": T.attr("data-sku"),
                "detail": follow(T.css("a").attr("href").url(), item_schema, on_error="null"),
            }
        ),
        T.css("a.next").attr("href").url(),
        on_error="stop",
    )

    det = compile(schema, backend="lite").extract_detailed(
        pages["https://shop.test/cat/1"],
        meta={"base_url": "https://shop.test/cat/1"},
        fetch=fetch,
    )
    assert det.data == [
        {"sku": "S1", "detail": {"name": "One", "stock": 7}},
        {"sku": "S2", "detail": None},
        {"sku": "S3", "detail": {"name": "Three", "stock": -1}},
    ]
    assert len(det.errors) == 2
    assert any("503" in e["message"] for e in det.errors)


# ---------------------------------------------------------------------------
# Row 2: Text & Tables (corrupt WPT tables + live browser DOM verification)
# ---------------------------------------------------------------------------

def test_row2_broken_wpt_tables_and_browser_dom_parity():
    html_tfoot_order = """
    <html><body>
      <table id="t1">
        <tfoot><tr><td>Footer</td><td>99</td></tr></tfoot>
        <tbody><tr><td>Item A</td><td colspan="2px">10</td></tr></tbody>
        <thead><tr><th>Name</th><th>Val</th></tr></thead>
      </table>
      <table id="t2">
        <tr><td rowspan="2">Grp</td><td>R1</td></tr>
        <td>StrayCell</td>
      </table>
    </body></html>
    """
    for eng in ("lite", "scraper"):
        p = compile(
            {
                "t1_records": T.css("#t1").table(mode="records"),
                "t1_grid": T.css("#t1").table(mode="grid"),
                "t2_split": T.css("#t2").table(mode="split"),
            },
            backend=eng,
        )
        res = p.extract(html_tfoot_order)
        # <thead> precedes <tbody> which precedes <tfoot> in logical row order (<td colspan="2px"> expands col_2):
        assert res["t1_records"] == [
            {"Name": "Item A", "Val": "10", "col_2": "10"},
            {"Name": "Footer", "Val": "99", "col_2": ""},
        ]
        # Trailing padded colspan="2px" -> span 2 cleanly truncated/represented in grid
        assert res["t1_grid"][0][:2] == ["Name", "Val"]
        assert res["t1_grid"][1][:2] == ["Item A", "10"]
        assert res["t1_grid"][-1][:2] == ["Footer", "99"]
        assert len(res["t2_split"]["rows"]) == 2

    # Verify live Edge DOM table section row order matches oxide_parse
    routes = {
        "/tbl.html": html_tfoot_order.encode("utf-8"),
    }
    client, base_url, cleanup = _launch_cdp_browser(routes)
    try:
        client.call("Page.navigate", {"url": f"{base_url}/tbl.html"})
        time.sleep(0.3)
        browser_rows = client.eval_js(
            "Array.from(document.querySelector('#t1').rows).map(r => Array.from(r.cells).map(c => c.textContent.trim()))"
        )
        assert browser_rows == [["Name", "Val"], ["Item A", "10"], ["Footer", "99"]]
        oxide_grid = compile(T.css("#t1").table(mode="grid"), backend="scraper").extract(html_tfoot_order)
        assert [row[:2] for row in oxide_grid] == browser_rows
    finally:
        cleanup()


# ---------------------------------------------------------------------------
# Row 3: Conflicting metadata & multi-version Next.js Pages/App Router RSC
# ---------------------------------------------------------------------------

def test_row3_conflicting_metadata_and_spa_rsc_payloads():
    html = """
    <html><head>
      <meta property="og:price:amount" content="19.99">
      <meta name="twitter:data1" content="24.99">
      <script type="application/ld+json">
      {"@context":"https://schema.org","@graph":[{"@id":"#org","name":"StoreCo"},{"@type":"Product","name":"Widget","brand":{"@id":"#org"}}]}
      </script>
      <script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"sku":"PG-1"}}}</script>
      <script>(self.__next_f=self.__next_f||[]).push([1,"5:[\\"$\\",\\"div\\",null,{\\"created\\":\\"$D2026-01-02T00:00:00Z\\",\\"bigId\\":\\"$n9007199254740995\\"}]\\n"])</script>
    </head><body>
      <div itemscope itemtype="https://schema.org/Offer" itemref="shared-cur"><meta itemprop="price" content="18.50"></div>
      <span id="shared-cur" itemprop="priceCurrency">USD</span>
    </body></html>
    """
    schema = {
        "meta_price": T.css("head").meta_tags(["og:price:"]).key("og:price:amount").float(),
        "ld": T.json_ld("Product", resolve_refs=True),
        "micro": T.microdata("Offer").at(0),
        "pages_sku": T.css("#__NEXT_DATA__").text().parse_json()["props"]["pageProps"]["sku"],
        "rsc": T.next_flight(),
    }
    out = compile(schema, backend="lite").extract(html)
    assert out["meta_price"] == 19.99
    assert out["ld"][0]["brand"]["name"] == "StoreCo"
    assert out["micro"]["priceCurrency"] == "USD"
    assert out["pages_sku"] == "PG-1"
    # App Router RSC $D and $n tokens decoded cleanly without $D/$n prefix corruption
    rsc_str = json.dumps(out["rsc"])
    assert "2026-01-02T00:00:00Z" in rsc_str
    assert "9007199254740995" in rsc_str


# ---------------------------------------------------------------------------
# Row 4: HTML & CSS in browser (static L4 + live :focus / :hover)
# ---------------------------------------------------------------------------

def test_row4_browser_live_focus_hover_and_static_css_l4():
    doc = """<!doctype html><html><head><style>
      button:focus { outline: 2px solid red; }
      div.card:hover { background-color: rgb(1, 2, 3); }
    </style></head><body>
      <form><input id="inp" required placeholder="Email"><input id="opt"></form>
      <div class="card"><button id="btn">Click</button></div>
    </body></html>"""
    # Static CSS L4 checks (form pseudos implemented in lite/stream native engine)
    assert compile(T.css("input:required").attr("id"), backend="lite").extract(doc) == "inp"
    assert compile(T.css("input:placeholder-shown").attr("id"), backend="lite").extract(doc) == "inp"

    client, base_url, cleanup = _launch_cdp_browser({"/css.html": doc.encode("utf-8")})
    try:
        client.call("Emulation.setFocusEmulationEnabled", {"enabled": True})
        client.call("Page.navigate", {"url": f"{base_url}/css.html"})
        time.sleep(0.25)
        # Live :focus via JS focus()
        assert client.eval_js("document.getElementById('inp').focus(); document.querySelector('input:focus').id") == "inp"
        # Live :hover via CDP CSS.forcePseudoState
        root_node = client.call("DOM.getDocument")["root"]["nodeId"]
        card_node = client.call("DOM.querySelector", {"nodeId": root_node, "selector": "div.card"})["nodeId"]
        client.call("CSS.forcePseudoState", {"nodeId": card_node, "forcedPseudoClasses": ["hover"]})
        hovered = client.eval_js("document.querySelector('div.card:hover') !== null")
        assert hovered is True
    finally:
        cleanup()


# ---------------------------------------------------------------------------
# Row 5: WHATWG Encoding Conflict Matrix
# ---------------------------------------------------------------------------

def test_row5_encoding_conflict_matrix():
    # 1. BOM beats HTTP Content-Type and <meta charset>
    utf8_bom = b"\xef\xbb\xbf<meta charset='windows-1251'><p>\xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82</p>"
    assert "Привет" in decode_html(utf8_bom, content_type="text/html; charset=windows-1251")

    # 2. HTTP Content-Type beats <meta charset>
    ct_vs_meta = '<meta charset="windows-1251"><p>Café €</p>'.encode("cp1252")
    assert "€" in decode_html(ct_vs_meta, content_type="text/html; charset=windows-1252")

    # 3. Bogus HTTP Content-Type charset falls through to valid <meta>
    bogus_ct = '<meta charset="windows-1251"><p>Тест</p>'.encode("windows-1251")
    assert "Тест" in decode_html(bogus_ct, content_type="text/html; charset=not-a-real-charset")

    # 4. Commented-out <meta> is ignored in favor of active <meta>
    commented_meta = (
        b"<!-- <meta charset='windows-1251'> -->"
        + '<meta charset="utf-8"><p>Привет</p>'.encode("utf-8")
    )
    assert "Привет" in decode_html(commented_meta)

    # 5. WHATWG ISO-8859-1 -> windows-1252 mapping decodes byte 0x80 as Euro sign '€'
    latin1_euro = b"<meta charset='iso-8859-1'><p>\x80 10</p>"
    assert "€ 10" in decode_html(latin1_euro)

    # 6. BOM-less UTF-16BE and UTF-16LE auto-detection
    src_u16 = "<html><body><p>Привет</p></body></html>"
    assert "Привет" in decode_html(src_u16.encode("utf-16-be"))
    assert "Привет" in decode_html(src_u16.encode("utf-16-le"))


# ---------------------------------------------------------------------------
# Row 6: Links & Media (WHATWG srcset edge cases + <base href>)
# ---------------------------------------------------------------------------

def test_row6_srcset_whatwg_validation_and_base_href():
    html = """
    <base href="https://cdn.example/assets/">
    <img id="ok" srcset="small.jpg 100w, small-dup.jpg 100w, big.jpg 400w, data:image/png;base64,AAA,BBB 2x">
    <img id="bad" srcset="conflict.jpg 100w 2x, heightonly.jpg 200h, neg.jpg -50w, zero.jpg 0x, valid.jpg 2x">
    """
    for eng in ("stream", "lite", "scraper"):
        out = compile(
            {
                "max_ok": T.css("#ok").attr("srcset").parse_srcset("max").key("url").url(),
                "min_ok": T.css("#ok").attr("srcset").parse_srcset("min").key("url").url(),
                "dedup_100": T.css("#ok").attr("srcset").parse_srcset(min_width=90).key("url").url(),
                "all_ok": T.css("#ok").attr("srcset").parse_srcset().map(T.key("url").url()),
                "bad_valid": T.css("#bad").attr("srcset").parse_srcset("max").key("url").url(),
                "data_uri": T.css("#ok").attr("srcset").parse_srcset(min_density=1.5).key("url"),
            },
            backend=eng,
        ).extract(html)
        assert out["max_ok"] == "https://cdn.example/assets/big.jpg"
        assert out["min_ok"] == "https://cdn.example/assets/small.jpg"
        # First-wins dedup on 100w -> small.jpg, 400w -> big.jpg
        assert out["dedup_100"] == "https://cdn.example/assets/small.jpg"
        assert len(out["all_ok"]) == 3
        assert out["bad_valid"] == "https://cdn.example/assets/valid.jpg"
        assert out["data_uri"] == "data:image/png;base64,AAA,BBB"


# ---------------------------------------------------------------------------
# Row 7: XML, Feeds & Sitemaps (namespaces & case sensitivity)
# ---------------------------------------------------------------------------

def test_row7_xml_namespaces_feeds_and_xpath():
    rss = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
      <channel>
        <item CaseAttr="YES">
          <title>Feed 1</title>
          <content:encoded><![CDATA[<p>Rich <b>HTML</b></p>]]></content:encoded>
        </item>
      </channel>
    </rss>"""
    p = compile(
        {
            "title": T.xpath("//item/title/text()"),
            "attr_val": T.xpath("//item/@CaseAttr"),
            "attr_all": T.xpath("//item/@*"),
            "ns_local": T.xpath("local-name(//*[namespace-uri()='http://purl.org/rss/1.0/modules/content/'])"),
            "rich_bold": T.xpath("//*[local-name()='encoded']/text()").at(0).parse_html(T.css("b").text()),
            "case_miss": T.xpath("//ITEM/title/text()"),
        },
        backend="xml",
    )
    out = p.extract(rss)
    assert out["title"] == ["Feed 1"]
    assert out["attr_val"] == ["YES"]
    assert out["attr_all"] == ["YES"]
    assert out["ns_local"] == "encoded"
    assert out["rich_bold"] == "HTML"
    assert out["case_miss"] == []


# ---------------------------------------------------------------------------
# Row 8: JSON, JSONL, CSV Edge Cases (BOM, duplicate/empty headers, ragged rows)
# ---------------------------------------------------------------------------

def test_row8_json_jsonl_csv_edge_cases():
    p_jsonl = compile({"id": T["id"].int(), "tag": T["tag"].default("none")}, backend="json")
    bom_jsonl = "\ufeff" + '{"id": 1}\n\n{"id": "2", "tag": "x"}\n'
    assert p_jsonl.extract_jsonl(bom_jsonl.encode("utf-8")) == [{"id": 1, "tag": "none"}, {"id": 2, "tag": "x"}]
    assert p_jsonl.extract_jsonl(bom_jsonl) == [{"id": 1, "tag": "none"}, {"id": 2, "tag": "x"}]

    csv_bom_dups = "\ufeffid,,price,price\n1,A,10,20,extra1,extra2\n2,B\n".encode("utf-8")
    p_csv = compile(
        {
            "id": T["id"].int(),
            "col1": T["col_1"],
            "p1": T["price"],
            "p2": T["price_2"],
            "extra": T["_extra"],
        },
        backend="json",
    )
    assert p_csv.extract_csv(csv_bom_dups) == [
        {"id": 1, "col1": "A", "p1": "10", "p2": "20", "extra": ["extra1", "extra2"]},
        {"id": 2, "col1": "B", "p1": None, "p2": None, "extra": None},
    ]


# ---------------------------------------------------------------------------
# Row 9: Multi-locale Currencies, Accounting Negatives, Cross-Engine Parity
# ---------------------------------------------------------------------------

def test_row9_prices_accounting_and_engine_parity():
    samples = [
        ("($19.99)", -19.99, "USD"),
        ("49,- €", 49.0, "EUR"),
        ("19.-- CHF", 19.0, "CHF"),
        ("1'234.50 zł", 1234.5, "PLN"),
        ("1\u2019234,50 Kč", 1234.5, "CZK"),
        ("NT$ 1_200", 1200.0, "TWD"),
        ("RM 88.50", 88.5, "MYR"),
        ("Rp 15,000", 15000.0, "IDR"),
        ("100 ₫", 100.0, "VND"),
        ("฿250", 250.0, "THB"),
        ("₱500", 500.0, "PHP"),
        ("1200円", 1200.0, "JPY"),
    ]
    html = "".join(f"<i>{raw}</i>" for raw, _, _ in samples)
    schema = {"items": T.css("i").map(T.text().price())}
    expected = [{"amount": amt, "currency": cur} for _, amt, cur in samples]
    for eng in ("stream", "lite", "scraper", "auto"):
        assert compile(schema, backend=eng).extract(html)["items"] == expected

    # European thousand-dot hint (`decimal=","`) parses "Rp 15.000" as 15000.0 across engines
    assert compile(T.css("i").map(T.text().price(decimal=",")), backend="lite").extract("<i>Rp 15.000</i>") == [
        {"amount": 15000.0, "currency": "IDR"}
    ]

    # Float parser matches accounting & European zero-cents identically
    float_schema = T.css("i").map(T.text().float())
    assert compile(float_schema, backend="lite").extract("<i>($19.99)</i><i>49,-</i><i>19.--</i>") == [-19.99, 49.0, 19.0]


# ---------------------------------------------------------------------------
# Row 10: Navigation, Session.fail, Async Partial Failures, sort_query=False
# ---------------------------------------------------------------------------

def test_row10_navigation_partial_errors_and_sort_query():
    # Direct Session.fail() + aextract_detailed
    p = compile(
        paginate(T.css("li").map(T.text()), T.css("a.n").attr("href").url(), on_error="stop"),
        backend="lite",
    )
    sess = p.start("<li>1</li><a class='n' href='https://ex.test/p2'>n</a>")
    sess.fail([(sess.pending()[0]["id"], "timeout")])
    det = sess.detailed()
    assert det.data == ["1"]
    assert len(det.errors) == 1

    async def afetch(url: str, **_):
        raise ConnectionError(f"down: {url}")

    det_async = asyncio.run(p.aextract_detailed("<li>A</li><a class='n' href='https://ex.test/p2'>n</a>", fetch=afetch))
    assert det_async.data == ["A"]
    assert "down:" in det_async.errors[0]["message"]

    # sort_query=False vs sort_query=True on canonicalize_url / crawl / acrawl
    u1 = "https://ex.test/items?z=9&a=1"
    u2 = "https://ex.test/items?a=1&z=9"
    assert canonicalize_url(u1, sort_query=False) == u1
    graph = {
        u1: f"<a href='{u2}'>dup-diff-order</a><p>first</p>",
        u2: "<p>second</p>",
    }
    res_sorted = crawl(u1, T.css("p").text(), fetch=lambda u: graph[u], max_depth=1, sort_query=True)
    res_unsorted = crawl(u1, T.css("p").text(), fetch=lambda u: graph[u], max_depth=1, sort_query=False)
    res_aunsorted = asyncio.run(acrawl(u1, T.css("p").text(), fetch=lambda u: graph[u], max_depth=1, sort_query=False))
    assert [x.data for x in res_sorted] == ["second"]
    assert [x.data for x in res_unsorted] == ["first", "second"]
    assert [x.data for x in res_aunsorted] == ["first", "second"]


# ---------------------------------------------------------------------------
# Row 11: Adaptive Redesigns, Sample Tie-Breaking, Concurrent FileStore Locking
# ---------------------------------------------------------------------------

def test_row11_adaptive_sequential_tiebreak_and_concurrent_filestore(tmp_path):
    v1 = "<div><span class='lbl'>Widget</span><span class='p'>$19.99</span><span class='sku'>SKU-42</span></div>"
    # Identical redesign classes for both price and sku — disambiguated by value shape / sample tiebreak!
    v2 = "<div><em class='a'>Widget</em><strong class='b'>$29.50</strong><strong class='c'>SKU-99</strong></div>"

    store_path = tmp_path / "adaptive.json"
    schema = {
        "price": T.css(".p", adaptive="price", threshold=0.35).text(),
        "sku": T.css(".sku", adaptive="sku", threshold=0.35).text(),
    }
    plan = compile(schema, backend="lite", adaptive_store=store_path)
    assert plan.extract(v1) == {"price": "$19.99", "sku": "SKU-42"}
    assert plan.extract(v2) == {"price": "$29.50", "sku": "SKU-99"}

    # Concurrent multi-thread writes to the same FileStore path must never drop keys or corrupt JSON
    def worker(idx: int) -> dict:
        w_plan = compile({f"k{idx}": T.css(f".k{idx}", adaptive=f"key_{idx}").text()}, backend="lite", adaptive_store=store_path)
        return w_plan.extract(f"<div class='k{idx}'>val-{idx}</div>")

    with ThreadPoolExecutor(max_workers=6) as pool:
        outs = list(pool.map(worker, range(12)))
    assert all(f"k{i}" in outs[i] for i in range(12))
    saved = json.loads(store_path.read_text(encoding="utf-8"))
    for i in range(12):
        assert f"key_{i}" in saved["fingerprints"]


# ---------------------------------------------------------------------------
# Row 12: CommonMark Markdown Fidelity
# ---------------------------------------------------------------------------

def test_row12_commonmark_markdown_fidelity():
    nested_ol = "<ol>" + "".join(f"<li>item {i}" + ("<ul><li>sub</li></ul>" if i == 10 else "") + "</li>" for i in range(1, 11)) + "</ol>"
    md_list = markdown(nested_ol)
    assert "\n10. item 10\n    - sub" in md_list

    code_html = (
        '<p>Use <code>`a ``b`</code> and '
        '<a href="https://ex.test/my path(1)" title="My &quot;Doc&quot;">see [unbalanced link</a></p>'
        '<pre><code class="language-python">x = """```"""\nprint(x)\n</code></pre>'
    )
    md_out = markdown(code_html)
    assert "``` `a ``b` ```" in md_out
    assert '<https://ex.test/my path(1)> "My \\"Doc\\""' in md_out
    assert "see \\[unbalanced link" in md_out
    assert "````python\nx = \"\"\"```\"\"\"\nprint(x)\n````" in md_out


# ---------------------------------------------------------------------------
# Row 13: Migration & Competitor Library Parity
# ---------------------------------------------------------------------------

def test_row13_migration_and_competitor_parity():
    parsel = pytest.importorskip("parsel")
    bs4 = pytest.importorskip("bs4")
    from selectolax.lexbor import LexborHTMLParser

    ir_c4 = from_crawl4ai(
        {
            "baseSelector": ".item",
            "fields": [
                {"name": "tags", "selector": ".tag", "type": "list"},
                {"name": "meta", "selector": ".meta", "type": "nested", "default": {"a": "none"}, "fields": [{"name": "a", "selector": ".a", "type": "text"}]},
            ],
        }
    )
    ir_c4_xp = from_crawl4ai(
        {
            "baseSelector": "//div[@class='item']",
            "fields": [
                {"name": "has_ok", "selector": "boolean(.//i[@class='flag'])", "type": "text"},
            ],
        },
        kind="xpath",
    )
    html = "<div class='item'><span class='tag'>t1</span><span class='tag'>t2</span><i class='flag'>1</i></div>"
    assert Plan.from_ir(ir_c4).extract(html) == [{"tags": ["t1", "t2"], "meta": {"a": "none"}}]
    assert Plan.from_ir(ir_c4_xp).extract(html) == [{"has_ok": "true"}]

    # Selector parity across oxide_parse, parsel, bs4, and selectolax
    ir_map = from_selector_map({"links": ["a.go::attr(href)"]})
    sample = "<a class='go' href='/p1'>1</a><a href='/skip'>skip</a><a class='go' href='/p2'>2</a>"
    ox = Plan.from_ir(ir_map).extract(sample)["links"]
    assert ox == parsel.Selector(sample).xpath("//a[contains(concat(' ', normalize-space(@class), ' '), ' go ')]/@href").getall()
    assert ox == [el.get("href") for el in bs4.BeautifulSoup(sample, "html.parser").select("a.go")]
    assert ox == [n.attributes.get("href") for n in LexborHTMLParser(sample).css("a.go")]


# ---------------------------------------------------------------------------
# Row 14: Live Browser Dynamics (pagination, Shadow DOM, iframe) + Binary PDF/OCR
# ---------------------------------------------------------------------------

def test_row14_live_browser_pagination_shadow_dom_and_iframe():
    main_html = """<!doctype html><html><body>
      <div id="pager-list"><li>Init-1</li></div>
      <button id="next-btn" onclick="document.getElementById('pager-list').innerHTML='<li>Page-2</li><li>Page-3</li>'">Next</button>
      <div id="host"></div>
      <iframe id="fr" src="/frame.html"></iframe>
      <iframe id="sd" srcdoc="<p class='in-sd'>FromSrcdoc</p>"></iframe>
      <script>
        const sh = document.getElementById('host').attachShadow({mode: 'open'});
        sh.innerHTML = '<span class="sh-price">$55.00</span>';
      </script>
    </body></html>"""
    frame_html = "<!doctype html><html><body><h2 class='ftitle'>Inside Iframe</h2></body></html>"

    client, base_url, cleanup = _launch_cdp_browser({
        "/app.html": main_html.encode("utf-8"),
        "/frame.html": frame_html.encode("utf-8"),
    })
    try:
        client.call("Page.navigate", {"url": f"{base_url}/app.html"})
        time.sleep(0.4)

        # 1. Click pagination inside live browser -> parse mutated DOM
        before_html = client.eval_js("document.getElementById('pager-list').innerHTML")
        assert compile(T.css("li").map(T.text()), backend="lite").extract(before_html, meta={"fragment": "ul"}) == ["Init-1"]
        client.eval_js("document.getElementById('next-btn').click()")
        after_html = client.eval_js("document.getElementById('pager-list').innerHTML")
        assert compile(T.css("li").map(T.text()), backend="lite").extract(after_html, meta={"fragment": "ul"}) == ["Page-2", "Page-3"]

        # 2. Extract open Shadow DOM subtree via browser serialization
        shadow_html = client.eval_js("document.getElementById('host').shadowRoot.innerHTML")
        assert compile(T.css(".sh-price").text().float(), backend="lite").extract(shadow_html) == 55.0

        # 3. Live same-origin <iframe> + srcdoc .parse_html()
        frame_dom = client.eval_js("document.getElementById('fr').contentDocument.documentElement.outerHTML")
        assert compile(T.css(".ftitle").text(), backend="lite").extract(frame_dom) == "Inside Iframe"
        assert compile(T.css("#sd").attr("srcdoc").parse_html(T.css(".in-sd").text()), backend="lite").extract(main_html) == "FromSrcdoc"
    finally:
        cleanup()


def _build_pdf(streams: list[tuple[bytes, bytes]]) -> bytes:
    parts = [b"%PDF-1.4\n"]
    offsets = []
    for idx, (hdr, payload) in enumerate(streams, start=1):
        offsets.append(sum(len(p) for p in parts))
        obj = f"{idx} 0 obj\n".encode("ascii") + hdr + b"\nstream\n" + payload + b"\nendstream\nendobj\n"
        parts.append(obj)
    parts.append(b"%%EOF\n")
    return b"".join(parts)


def test_row14_binary_pdf_flate_tounicode_and_ocr():
    # 1. Uncompressed literal string + TJ kerning
    pdf_plain = _build_pdf([(b"<< /Length 42 >>", b"BT /F1 12 Tf [(Hello) -200 (World)] TJ ET")])
    assert extract_pdf_text(pdf_plain) == "Hello World"

    # 2. FlateDecode compressed stream + ToUnicode CMap mapping <0001><0002> -> "Пр", <0003>.. -> "ив"
    cmap_stream = zlib.compress(
        b"/CIDInit /ProcSet findresource begin\n"
        b"2 beginbfchar\n<0001> <041F>\n<0002> <0440>\nendbfchar\n"
        b"1 beginbfrange\n<0003> <0004> <0438>\nendbfrange\nend"
    )
    content_stream = zlib.compress(b"BT /F1 12 Tf <000100020003> Tj ET")
    pdf_flate = _build_pdf(
        [
            (b"<< /Filter /FlateDecode >>", cmap_stream),
            (b"<< /Filter /FlateDecode >>", content_stream),
        ]
    )
    assert extract_pdf_text(pdf_flate) == "При"

    # 3. Scanned image-only PDF falls back to ocr callback
    pdf_scanned = _build_pdf([(b"<< /Subtype /Image >>", b"\xff\xd8\xff\xe0\x00")])
    assert extract_pdf_text(pdf_scanned, ocr=lambda raw: f"ocr:{len(raw)}") == f"ocr:{len(pdf_scanned)}"
