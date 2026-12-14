"""Acceptance and regression tests for Oxide Parse 9.1.6 (OP-01 through OP-09)."""
from __future__ import annotations

import base64
import builtins
import json
import pathlib
import struct

import pytest

from oxide_parse import (
    FORMATS,
    DataContract,
    DiagnosticReport,
    FieldSpec,
    OxideParseError,
    SchemaRegistry,
    SmartPlan,
    T,
    browser_visibility_script,
    classify_document,
    compile,
    decompile,
    follow,
    to_ir,
    validate_ir,
)

pytest.importorskip("oxide_parse._core")


def _make_png_bytes(width: int, height: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", len(ihdr)) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"


# Anonymized catalog fixtures mirroring Samples A, B, and C from the report
_PNG_134_B64 = base64.b64encode(_make_png_bytes(134, 134)).decode("ascii")
_SWATCH_HTML = '<ul class="swatches"><li data-color="red">Ruby</li><li data-color="blue">Navy</li></ul>'
_GALLERY_HTML = '<div class="gallery">' + "".join(f'<img src="https://cdn.ex.test/p/{i}.jpg">' for i in range(7)) + "</div>"
_CTRL_HTML = '<div id="content"><p>Confirm human action:</p><button class="act" onclick="openBook(\'BK-1\')">OK</button></div>'

FIXTURE_A_SWATCH = (
    '<html lang="en"><head><title>Swatch Shell</title></head><body>'
    '<div id="content">Loading…</div>'
    f'<script>window.__SWATCH_HTML__ = {json.dumps(_SWATCH_HTML)};</script>'
    "</body></html>"
)
FIXTURE_B_IMAGES = (
    '<html lang="ru"><head><title>Gallery Shell</title></head><body>'
    '<div id="content">Loading…</div>'
    f'<img id="hero" src="data:image/png;base64,{_PNG_134_B64}">'
    f'<script type="application/json" id="gal">{json.dumps({"html": _GALLERY_HTML})}</script>'
    "</body></html>"
)
FIXTURE_C_ACTION = (
    '<html lang="ru"><head><title>Action</title></head><body>'
    f"{_CTRL_HTML}"
    f'<div data-html="{base64.b64encode(_CTRL_HTML.encode("utf-8")).decode("ascii")}"></div>'
    "</body></html>"
)


# ---------------------------------------------------------------------------
# OP-01 & OP-02: Diagnostic Read, Isolation, Field Error Paths & Classifier
# ---------------------------------------------------------------------------


def test_op01_op02_diagnostic_isolation_and_strict_field_paths(tmp_path: pathlib.Path):
    store_file = tmp_path / "adaptive.json"
    schema = {
        "sku": T.css("main[data-sku]").attr("data-sku"),
        "label": T.css("#content p", adaptive="label").text(),
    }
    dc = DataContract(
        kind="object",
        fields={
            "sku": FieldSpec(type="string", required=True),
            "label": FieldSpec(type="string", required=True),
        },
    )
    sp = SmartPlan(schema, backend="lite", contract=dc, adaptive_store=store_file, on_violation="null")

    # 1. Train baseline adaptive fingerprint on a valid product page
    valid_card = '<main data-sku="42"><div id="content"><p>Available now</p></div></main>'
    assert sp.extract(valid_card) == {"sku": "42", "label": "Available now"}

    fetch_calls = 0
    repair_calls = 0

    def _never_fetch(**_kw):
        nonlocal fetch_calls
        fetch_calls += 1
        return "<p>x</p>"

    def _never_repair(_req):
        nonlocal repair_calls
        repair_calls += 1
        return {"label": ".x"}

    # 2. Loading stub (Fixture B): blocked in normal mode, readable in isolated diagnose mode without training
    norm_b = sp.inspect(FIXTURE_B_IMAGES, fetch=_never_fetch)
    assert isinstance(norm_b, DiagnosticReport)
    assert norm_b.classification.kind == "incomplete_shell"
    assert norm_b.decision == "blocked"
    assert norm_b.allow_training is False

    diag_b = sp.diagnose(FIXTURE_B_IMAGES)
    assert diag_b.decision == "diagnostic"
    assert diag_b.classification.kind == "incomplete_shell"
    assert diag_b.diagnostic_data is not None
    assert diag_b.diagnostic_data["title"] == "Gallery Shell"
    assert diag_b.diagnostic_data["lang"] == "ru"
    assert "Loading" in diag_b.diagnostic_data["message"]
    assert diag_b.allow_training is False

    # Also test Fixture A & C diagnostic / inspect paths
    assert sp.diagnose(FIXTURE_A_SWATCH).diagnostic_data["title"] == "Swatch Shell"
    diag_c = sp.inspect(FIXTURE_C_ACTION, mode="diagnose")
    assert diag_c.diagnostic_data["message"] == "Confirm human action:"

    # Custom diagnostic schema works and disallows follow/paginate
    custom_diag = sp.diagnose(FIXTURE_B_IMAGES, schema={"meta_img": T.css("#hero").attr("src").parse_data_uri()["width"]})
    assert custom_diag.diagnostic_data == {"meta_img": 134}
    with pytest.raises(ValueError, match="follow"):
        sp.diagnose(FIXTURE_B_IMAGES, schema={"x": follow(T.css("a").attr("href"), T.css("h1").text())})

    # 3. Missing required field reports exact field path + kind, while optional field returns None cleanly
    no_label_doc = '<main data-sku="42"></main>'
    rep_missing = sp.inspect(no_label_doc, fetch=_never_fetch)
    assert rep_missing.decision == "violation"
    assert rep_missing.allow_training is False
    assert any(e.get("path") == "$.label" and e.get("kind") == "missing_required" for e in rep_missing.errors)

    opt_dc = DataContract(
        kind="object",
        fields={"sku": FieldSpec(type="string", required=True), "label": FieldSpec(type="string", required=False)},
    )
    sp_opt = SmartPlan(schema, backend="lite", contract=opt_dc)
    assert sp_opt.extract(no_label_doc) == {"sku": "42", "label": None}

    # 4. State preservation on memory, disk, and sample tracker + zero repair/fetch calls across diagnose / blocked inspect
    before_diag_mem = sp.plan.export_adaptive_store()
    before_diag_disk = store_file.read_text(encoding="utf-8")
    before_diag_sample = sp.plan._export_sample_state()
    sp.repair = _never_repair
    _ = sp.diagnose(FIXTURE_B_IMAGES)
    _ = sp.inspect(FIXTURE_C_ACTION, mode="diagnose")
    _ = sp.inspect('<form><input type="password"></form>', mode="normal", fetch=_never_fetch)
    assert fetch_calls == 0
    assert repair_calls == 0
    assert sp.plan.export_adaptive_store() == before_diag_mem
    assert store_file.read_text(encoding="utf-8") == before_diag_disk
    assert sp.plan._export_sample_state() == before_diag_sample
    assert sp.extract(valid_card) == {"sku": "42", "label": "Available now"}


def test_op01_classifier_ru_en_variants_and_no_single_word_false_blocks():
    # Technical article & bare CAPTCHA heading stay content (not blocked by a single word or file length)
    assert classify_document("<h1>CAPTCHA</h1>").kind == "content"
    long_article = "<article><h1>About CAPTCHA systems</h1><p>" + ("Enable JavaScript verification explained. " * 20) + "</p></article>"
    assert classify_document(long_article).kind == "content"

    # Normal product card with an embedded widget stays content
    product_with_widget = (
        '<script type="application/ld+json">{"@type":"Product","name":"Book"}</script>'
        '<article><span itemprop="price">499</span><div class="g-recaptcha"></div></article>'
    )
    assert classify_document(product_with_widget).kind == "content"

    # RU & EN service gates
    assert classify_document('<div>Проверка браузера... Включите JavaScript</div>').kind == "challenge_stub"
    assert classify_document('<div>Checking your browser... Enable JavaScript</div>').kind == "challenge_stub"
    assert classify_document('<form><input type="password"></form>').kind == "auth_wall"
    assert classify_document('<div>Войти в аккаунт</div>').kind == "auth_wall"
    assert classify_document('<p>Ничего не найдено</p>').kind == "empty_results"
    assert classify_document('<div id="content">Loading…</div>').kind == "incomplete_shell"


# ---------------------------------------------------------------------------
# OP-03: DOM Presence vs Static Visibility vs Live Edge Browser Visibility
# ---------------------------------------------------------------------------


def test_op03_static_visibility_rules_and_uncertainty():
    html = """<style>.archived {display:none}</style>
<button onclick="openBook('BK-42')">Book</button>
<button class="archived" onclick="openBook('BK-43')">Archive</button>
<section style="display:none"><button onclick="openBook('BK-44')">Draft</button></section>
<button style="display:none" onclick="openBook('BK-45')">Hidden</button>"""

    plain_schema = {"books": T.css("button").map(T.attr("onclick").js_call().arg(0))}
    for eng in ("lite", "scraper", "stream"):
        assert compile(plain_schema, backend=eng).extract(html) == {
            "books": ["BK-42", "BK-43", "BK-44", "BK-45"]
        }

    # Preserve per-card record alignment without zip shift when filtering visible elements
    vis_schema = {
        "books": T.css("button").visible().map(
            {
                "id": T.attr("onclick").js_call().arg(0),
                "label": T.text(),
                "badge": T.attr("data-badge"),
            }
        )
    }
    for eng in ("lite", "scraper", "auto"):
        p = compile(vis_schema, backend=eng)
        assert p.extract(html) == {"books": [{"id": "BK-42", "label": "Book", "badge": None}]}
    with pytest.raises(OxideParseError):
        compile(vis_schema, backend="stream")
    assert "Dom" in compile(vis_schema, backend="auto").explain() or compile(vis_schema, backend="auto").fallback_reason

    # Additional CSS rules: hidden attr, visibility:hidden/visible override, opacity:0, specificity & !important, mixed case
    rich_html = """<style>
      button.btn { display: block; }
      #btn-imp { DISPLAY: NONE !IMPORTANT; }
      .v-hide { visibility: hidden; }
      .v-show { visibility: visible; }
      .ghost { opacity: 0; }
    </style>
    <button hidden class="btn" data-id="A">OverriddenHidden</button>
    <button hidden data-id="B">AttrHidden</button>
    <div class="v-hide"><button class="v-show" data-id="C">Same</button><button data-id="D">Same</button></div>
    <button class="ghost" data-id="E">ZeroOpacity</button>
    <button id="btn-imp" style="display: inline-block" data-id="F">ImportantHidden</button>"""

    for eng in ("lite", "scraper"):
        shown = compile(T.css("button").visible().map(T.attr("data-id")), backend=eng).extract(rich_html)
        assert shown == ["A", "C"]
        ghost_vis = compile(T.css('[data-id="E"]').visibility(), backend=eng).extract(rich_html)
        assert ghost_vis["state"] == "hidden" and ghost_vis["in_layout"] is True
        imp_vis = compile(T.css("#btn-imp").visibility(), backend=eng).extract(rich_html)
        assert imp_vis["state"] == "hidden" and imp_vis["in_layout"] is False

    # Uncertainty: external stylesheet, @media query, or executable script must report unknown cleanly
    for u_html, reason in [
        ('<link rel="stylesheet" href="/site.css"><button>One</button>', "external_stylesheet"),
        ("<style>@media (max-width: 600px) { button { display: none; } }</style><button>One</button>", "media_query_unresolved"),
        ("<script>console.log(1)</script><button>One</button>", "script_may_mutate_styles"),
    ]:
        for eng in ("lite", "scraper"):
            rep = compile(T.css("button").visibility(), backend=eng).extract(u_html)
            assert rep["state"] == "unknown"
            assert reason in rep["reasons"]
            assert compile(T.css("button").visible().map(T.text()), backend=eng).extract(u_html) == []
            assert compile(T.css("button").visible(include_unknown=True).map(T.text()), backend=eng).extract(u_html) == ["One"]


def test_op03_live_browser_cdp_desktop_and_mobile_visibility_parity():
    from tests.test_applied_cases_gaps import _launch_cdp_browser

    page_html = """<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><style>
      .desktop-only { display: block; }
      .mobile-only { display: none; }
      @media (max-width: 600px) {
        .desktop-only { display: none; }
        .mobile-only { display: block; }
      }
      .archived { display: none; }
    </style></head><body>
      <button class="desktop-only" data-id="D1">Desktop</button>
      <button class="mobile-only" data-id="M1">Mobile</button>
      <button class="archived" data-id="H1">Archived</button>
      <button style="opacity:0" data-id="O1">ZeroOpacity</button>
      <button style="visibility:hidden" data-id="V1">VisHidden</button>
    </body></html>"""

    client, base_url, cleanup = _launch_cdp_browser({"/vis.html": page_html.encode("utf-8")})
    try:
        script = browser_visibility_script()
        results = {}
        for vp_name, w, h in [("desktop", 1280, 720), ("mobile", 375, 812)]:
            client.call("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": vp_name == "mobile"})
            client.call("Page.navigate", {"url": f"{base_url}/vis.html"})
            # Wait briefly for load event / body ready
            for _ in range(40):
                ready = client.eval_js("document.readyState")
                if ready == "complete":
                    break
            rendered_html = client.eval_js("document.documentElement.outerHTML")
            snap = client.eval_js(script)
            assert snap["viewport"]["width"] == w
            for eng in ("lite", "scraper"):
                ids = compile(T.css("button").visible("browser").map(T.attr("data-id")), backend=eng).extract(
                    rendered_html, meta={"visibility": snap}
                )
                results[(vp_name, eng)] = ids
        assert results[("desktop", "lite")] == ["D1"]
        assert results[("desktop", "scraper")] == ["D1"]
        assert results[("mobile", "lite")] == ["M1"]
        assert results[("mobile", "scraper")] == ["M1"]
    finally:
        cleanup()


# ---------------------------------------------------------------------------
# OP-04: Static JS Handler Arguments
# ---------------------------------------------------------------------------


def test_op04_js_call_literals_escapes_unicode_and_dynamic_diagnostics():
    html = r"""
    <button id="b1" onclick="openBook('BK-42')">1</button>
    <button id="b2" onclick='openBook( "BK-43" )'>2</button>
    <button id="b3" onclick="showEdition('Vol. 1, part 2')">3</button>
    <button id="b4" onclick="openBook(currentBook.id)">4</button>
    <button id="b5">5</button>
    <button id="b6" onclick='fmt("0042", "A\\B \"Q\" \u00e9", "", null)'>6</button>
    """
    for eng in ("lite", "scraper", "stream"):
        p_strict = compile({"v": T.css("#b4").attr("onclick").js_call(strict=True).arg(0)}, backend=eng)
        p = compile(
            {
                "b1": T.css("#b1").attr("onclick").js_call().arg(0),
                "b2": T.css("#b2").attr("onclick").js_call().arg(0),
                "b3": T.css("#b3").attr("onclick").js_call().arg(0),
                "b4_info": T.css("#b4").attr("onclick").js_call(),
                "b4_arg": T.css("#b4").attr("onclick").js_call().arg(0),
                "b5": T.css("#b5").attr("onclick").js_call().arg(0),
                "b6_zero": T.css("#b6").attr("onclick").js_call().arg(0),
                "b6_str": T.css("#b6").attr("onclick").js_call().arg(1),
                "b6_empty": T.css("#b6").attr("onclick").js_call().arg(2),
                "b6_null": T.css("#b6").attr("onclick").js_call().arg(3),
            },
            backend=eng,
        )
        out = p.extract(html)
        assert out["b1"] == "BK-42"
        assert out["b2"] == "BK-43"
        assert out["b3"] == "Vol. 1, part 2"
        assert out["b4_info"]["static"] is False and out["b4_info"]["dynamic_args"] == [0]
        assert out["b4_arg"] is None
        assert out["b5"] is None
        assert out["b6_zero"] == "0042" and isinstance(out["b6_zero"], str)
        assert out["b6_str"] == 'A\\B "Q" é'
        assert out["b6_empty"] == ""
        assert out["b6_null"] is None
        with pytest.raises(OxideParseError):
            p_strict.extract(html)


# ---------------------------------------------------------------------------
# OP-05: Equivalent Embedded HTML Sources & Base64 Safety Limits
# ---------------------------------------------------------------------------


def test_op05_equivalent_html_sources_js_string_and_base64_limits():
    full_sources = (
        '<article><h2>Book</h2></article>'
        '<script type="application/json" id="data">{"html":"<h2>Book</h2>"}</script>'
        '<div data-html="PGgyPkJvb2s8L2gyPg=="></div>'
        '<iframe srcdoc="&lt;h2&gt;Book&lt;/h2&gt;"></iframe>'
    )
    sub = T.css("h2").text()
    alt_schema = {
        "dom": T.css("article").parse_html(sub) if False else T.css("article h2").text(),
        "json": T.css("#data").text().parse_json()["html"].parse_html(sub),
        "b64": T.css("[data-html]").attr("data-html").base64_decode().parse_html(sub),
        "srcdoc": T.css("iframe").attr("srcdoc").parse_html(sub),
        "merged": T.coalesce(
            T.css("article h2").text(),
            T.css("#data").text().parse_json()["html"].parse_html(sub),
            T.css("[data-html]").attr("data-html").base64_decode().parse_html(sub),
            T.css("iframe").attr("srcdoc").parse_html(sub),
        ),
        "unique_vals": T.css("article, #data, [data-html]").map(
            T.coalesce(
                T.css("h2").text(),
                T.attr("data-html").base64_decode().parse_html(sub),
                T.text().parse_json()["html"].parse_html(sub),
            )
        ).unique(),
    }
    p = compile(alt_schema, backend="lite")
    res_full = p.extract(full_sources)
    assert res_full == {
        "dom": "Book",
        "json": "Book",
        "b64": "Book",
        "srcdoc": "Book",
        "merged": "Book",
        "unique_vals": ["Book"],
    }

    # Remove direct <article> to guarantee no false positives from DOM, and test priority under conflict ("Book 2")
    no_article = full_sources.replace("<article><h2>Book</h2></article>", "").replace("PGgyPkJvb2s8L2gyPg==", base64.b64encode(b"<h2>Book 2</h2>").decode("ascii"))
    res_no_art = p.extract(no_article)
    assert res_no_art["dom"] is None
    assert res_no_art["json"] == "Book"
    assert res_no_art["b64"] == "Book 2"
    assert res_no_art["merged"] == "Book"

    # Base64 edge cases: Cyrillic, invalid alphabet, truncated, invalid UTF-8, empty, missing attr, size limit without leaking secret
    cyr_b64 = base64.b64encode("<h2>Книга</h2>".encode("utf-8")).decode("ascii")
    assert compile(T["v"].base64_decode().parse_html(sub), backend="json").extract({"v": cyr_b64}) == "Книга"
    assert compile(T["v"].base64_decode(), backend="json").extract({"v": ""}) == ""
    assert compile(T["v"].base64_decode(), backend="json").extract({}) is None

    for bad_val in ("SGVs$G8=", "SGVsbG", base64.b64encode(b"\xff\xfe\xfd").decode("ascii")):
        with pytest.raises(OxideParseError):
            compile(T["v"].base64_decode(), backend="json").extract({"v": bad_val})
        assert compile(T["v"].base64_decode(on_error="null"), backend="json").extract({"v": bad_val}) is None

    secret_b64 = base64.b64encode(b"TOP_SECRET_SHOULD_NOT_LEAK").decode("ascii")
    with pytest.raises(OxideParseError) as cap:
        compile(T["v"].base64_decode(max_bytes=4), backend="json").extract({"v": secret_b64})
    assert "TOP_SECRET" not in str(cap.value) and secret_b64 not in str(cap.value)

    # Static js_string literal HTML (rejects template interpolation)
    js_p = compile(T.css("script").text().js_string("window.__HTML__").parse_html(sub), backend="lite")
    assert js_p.extract("<script>window.__HTML__ = '<h2>Book</h2>';</script>") == "Book"
    with pytest.raises(OxideParseError):
        js_p.extract("<script>window.__HTML__ = `<h2>${x}</h2>`;</script>")


# ---------------------------------------------------------------------------
# OP-06 & OP-07: Data URI, Base64URL, Unverified JWT, URL/Form, Hex
# ---------------------------------------------------------------------------


def test_op06_op07_data_uri_jwt_url_and_hex_table():
    schema = compile(
        {
            "txt_b64": T["txt_b64"].parse_data_uri(encoding="utf-8"),
            "txt_b64_no_enc": T["txt_b64"].parse_data_uri(),
            "txt_plain": T["txt_plain"].parse_data_uri(),
            "fake_png": T["fake_png"].parse_data_uri(),
            "real_png": T["real_png"].parse_data_uri(verify_format=True),
            "j_page": T["j_b64"].base64_decode(urlsafe=True).parse_json()["page"],
            "jwt": T["jwt"].decode_jwt_unverified(),
            "u_url": T["qs"].url_decode("url"),
            "u_form": T["qs"].url_decode("form"),
            "hex_hi": T["hx"].hex_decode(),
        },
        backend="json",
    )
    payload = {
        "txt_b64": "data:text/plain;base64,SGVsbG8=",
        "txt_plain": "data:text/plain,Hello%20world",
        "fake_png": "data:image/png;base64,SGVsbG8=",
        "real_png": f"data:image/png;base64,{_PNG_134_B64}",
        "j_b64": "eyJwYWdlIjoyfQ==",
        "jwt": "e30.eyJwYWdlIjoyfQ.c2ln",
        "qs": "A+B%20C",
        "hx": "4869",
    }
    res = schema.extract(payload)
    assert res["txt_b64"]["mime"] == "text/plain" and res["txt_b64"]["size"] == 5 and res["txt_b64"]["text"] == "Hello"
    assert res["txt_b64_no_enc"]["text"] is None  # explicit encoding needed for base64
    assert res["txt_plain"]["text"] == "Hello world" and res["txt_plain"]["base64"] is False
    assert res["fake_png"]["mime"] == "image/png" and res["fake_png"]["width"] is None and res["fake_png"]["valid_format"] is False
    assert res["fake_png"]["text"] is None  # binary bytes never decoded as text by default
    assert res["real_png"]["detected_format"] == "png" and res["real_png"]["valid_format"] is True
    assert res["real_png"]["width"] == 134 and res["real_png"]["height"] == 134
    assert res["j_page"] == 2
    assert res["jwt"]["payload"] == {"page": 2} and res["jwt"]["verified"] is False
    assert res["u_url"] == "A+B C"
    assert res["u_form"] == "A B C"
    assert res["hex_hi"] == "Hi"

    with pytest.raises(OxideParseError):
        compile(T["u"].parse_data_uri(verify_format=True), backend="json").extract({"u": "data:image/png;base64,SGVsbG8="})
    with pytest.raises(OxideParseError):
        compile(T["h"].hex_decode(), backend="json").extract({"h": "486"})  # odd length rejected
    with pytest.raises(OxideParseError) as jwt_err:
        compile(T["t"].decode_jwt_unverified(), backend="json").extract({"t": "secretHdr.bad!payload.sig"})
    assert "secretHdr" not in str(jwt_err.value)


# ---------------------------------------------------------------------------
# OP-08 & OP-09: IR / Decompile / Auto / Crawl4AI & Benchmark Stats
# ---------------------------------------------------------------------------


def test_op08_ir_decompile_serialization_auto_and_crawl4ai(tmp_path: pathlib.Path):
    schema = {
        "vis_ids": T.css("button").visible().map(T.attr("onclick").js_call().arg(0)),
        "b64_h2": T.css("[data-html]").attr("data-html").base64_decode().parse_html(T.css("h2").text()),
        "uri": T.css("img").attr("src").parse_data_uri()["mime"],
        "dec": T.css("span.q").text().url_decode("form"),
        "hx": T.css("span.x").text().hex_decode(),
    }
    ir = to_ir(schema)
    assert validate_ir(ir, backend="lite") == []
    reloaded = FORMATS.loads(FORMATS.dumps(ir, "json"), "json")
    assert validate_ir(reloaded, backend="lite") == []

    code = decompile(ir, name="schema")
    ns: dict = {}
    exec(builtins.compile(code, "<decompiled>", "exec"), ns)
    assert to_ir(ns["schema"]) == ir

    html = (
        '<button onclick="openBook(\'BK-1\')">Show</button>'
        '<button style="display:none" onclick="openBook(\'BK-2\')">Hide</button>'
        '<div data-html="PGgyPlRpdGxlPC9oMj4="></div>'
        '<img src="data:text/plain;base64,SGVsbG8=">'
        '<span class="q">A+B%20C</span>'
        '<span class="x">4869</span>'
    )
    lite_out = compile(schema, backend="lite").extract(html)
    scraper_out = compile(schema, backend="scraper").extract(html)
    auto_plan = compile(schema, backend="auto")
    assert lite_out == scraper_out == auto_plan.extract(html) == {
        "vis_ids": ["BK-1"],
        "b64_h2": "Title",
        "uri": "text/plain",
        "dec": "A B C",
        "hx": "Hi",
    }

    # engine_strict=True works on DOM-only `visible`, and fails loudly on stream when unsupported
    with pytest.raises(OxideParseError):
        compile(schema, backend="stream")

    # SchemaRegistry onboarding check with new ops
    reg = SchemaRegistry(tmp_path)
    res_bad = reg.onboard_variant(
        "ex.test",
        train_samples=['<table data-sku="1"><tr><td>70</td></tr></table>'],
        holdout_samples=['<aside class="p">900</aside><table data-sku="1"><td class="p">70</td></table>'],
        candidate={"template": "t", "match": {"root_css": "table[data-sku]"}, "ir": to_ir({"sku": T.css("table").attr("data-sku"), "price": T.css(".p").text().int()})},
        expected_holdout=[{"sku": "1", "price": 70}],
    )
    assert res_bad.accepted is False


def test_op09_benchmark_stats_and_correctness_gate():
    import importlib.util

    bench_path = pathlib.Path(__file__).resolve().parents[1] / "benches" / "bench_extraction_cases.py"
    spec = importlib.util.spec_from_file_location("bench_extraction_cases", bench_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # Zero inside 95% CI -> no winner
    med, lo, hi, winner = mod.paired_delta_ci([10.0, 12.0, 11.0, 9.0, 10.5], [10.2, 11.8, 10.9, 9.3, 10.4])
    assert lo <= 0.0 <= hi
    assert winner == "tie"

    # Clearly faster candidate -> significant winner
    med2, lo2, hi2, winner2 = mod.paired_delta_ci([20.0, 21.0, 19.5, 20.5, 20.2], [5.0, 5.2, 4.9, 5.1, 5.0])
    assert lo2 > 0.0 and winner2 == "faster"


    order = []
    stages = [(letter, lambda letter=letter: order.append(letter) or 1) for letter in "AB"]
    rows = mod.measure_group(stages, 1, repeats=4, iters=1)
    assert "".join(order) == "AB" + "ABBA" * 2
    assert all(len(row["series_us"]) == 4 for row in rows)
    bad = mod.measure_stage("bad", lambda: 1, 2, repeats=2, iters=1)
    assert bad["correct"] is False and bad["median_us"] is None
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(mod, "measure_group", lambda group, *a, **kw: [bad] * len(group))
        assert mod.main(["--quick"]) == 1


@pytest.mark.parametrize("backend", ["lite", "scraper"])
@pytest.mark.parametrize("source", [
    "// title = 'Old';\nconst title = 'Book';",
    "/* title='Old'; */ const title /* label */ = /* value */ 'Book';",
    'const note = "title = \u0027Old\u0027;"; const title="Book";',
    "obj . title='Old'; const title = 'Book'\nconst year = 2025;",
    "const title = 'Book' /* comment\n */ const year = 2025;",
    "const title = 'Book' // comment\r\nlet year = 2025;",
])
def test_js_string_skips_non_code_and_preserves_statement_boundaries(backend, source):
    plan = compile(T.css("script").text().js_string("title"), backend=backend)
    assert plan.extract(f"<script>{source}</script>") == "Book"


@pytest.mark.parametrize("backend", ["lite", "scraper"])
@pytest.mark.parametrize("tail", [
    " /* currency */ + suffix;", " // comment\n + suffix", "\n.trim()", "\n[0]",
    "\ninstanceof String", " /* unclosed", " + suffix",
])
def test_js_string_rejects_partial_values(backend, tail):
    plan = compile(T.css("script").text().js_string("title"), backend=backend)
    with pytest.raises(OxideParseError, match="js_string"):
        plan.extract(f"<script>const title='Book'{tail}</script>")


@pytest.mark.parametrize("backend", ["lite", "scraper"])
def test_css_unresolved_rules_and_pointer_cascade(backend):
    plan = compile(T.css("button").visibility(), backend=backend)
    for rule in ("@supports (display:grid)", "@container card (width > 10px)", "@layer theme"):
        doc = "<style>" + rule + "{button{display:none}}</style><button>Book</button>"
        result = plan.extract(doc)
        assert result["state"] == "unknown" and "unresolved_css" in result["reasons"]
    assert plan.extract('<style>@import "extra.css";</style><button>Book</button>')["state"] == "unknown"
    for doc in [
        '<button style="pointer-events:none">Book</button>',
        '<section style="pointer-events:none"><button>Book</button></section>',
        '<style>button{pointer-events:none!important}</style><button style="pointer-events:auto">Book</button>',
    ]:
        result = plan.extract(doc)
        assert result["state"] == "visible" and result["in_layout"] is True
        assert result["interactive"] is False and "pointer_events_none" in result["reasons"]
    restored = '<div style="pointer-events:none"><button style="pointer-events:auto">Book</button></div>'
    assert plan.extract(restored)["interactive"] is True


@pytest.mark.parametrize("mode", ["normal", "diagnose"])
@pytest.mark.parametrize("expression, kind", [
    (T.css("div").attr("data-x").base64_decode(), "decode_error"),
    (T.css("div").attr("data-x").hex_decode(), "decode_error"),
    (T.css("div").attr("data-x").js_string(), "invalid_format"),
    (T.css("div").attr("data-x").parse_json(), "invalid_format"),
])
def test_inspection_preserves_error_paths(mode, expression, kind):
    schema = {"details": {"text": expression}}
    sp = SmartPlan(schema, diagnostic_schema=schema)
    report = sp.inspect('<div data-x="!!!">Book</div>', mode=mode)
    assert report.decision == "error" and report.allow_training is False
    assert report.errors[0]["path"] == "$.details.text"
    assert report.errors[0]["kind"] == kind


@pytest.mark.parametrize("backend", ["lite", "scraper"])
def test_visibility_ignores_non_visibility_media_and_isolates_conditional_rules(backend):
    # Benign @media in <head> (e.g. prefers-reduced-motion: transition: none) must not taint visibility
    honeypot_html = """<head>
  <style>
    .testcode1 { display: block; transition: background-color 0.25s; }
    @media (prefers-reduced-motion: reduce) {
      .testcode1 { transition: none; }
    }
    @keyframes spin { to { transform: rotate(360deg); } }
  </style>
</head>
<body>
  <div class="info" id="content">
    <div class="testcode4 testcode1" onclick="testcode3('post', data, 'testcode10')">A</div>
    <div class="testcode5 testcode1" onclick="testcode3('post', data, 'testcode11')">B</div>
    <div class="testcode6 testcode1" onclick="testcode3('post', data, 'testcode12')">C</div>
    <style>.testcode4 {display: none;} .testcode6 {display: none;} .testcode5 {}</style>
  </div>
</body>"""
    schema = T.css("[onclick]").visible().one().attr("onclick").js_call().arg(2)
    assert compile(schema, backend=backend).extract(honeypot_html) == "testcode11"

    # Per-node @media isolation: .sidebar is unknown, #content button remains visible
    scoped_media_html = """<style>
      @media (max-width: 600px) { .sidebar { display: none; } }
    </style>
    <aside class="sidebar"><button onclick="go('side')">Side</button></aside>
    <main id="content"><button onclick="go('main')">Main</button></main>"""
    assert compile(T.css(".sidebar button").visibility(), backend=backend).extract(scoped_media_html)["state"] == "unknown"
    assert "media_query_unresolved" in compile(T.css(".sidebar button").visibility(), backend=backend).extract(scoped_media_html)["reasons"]
    assert compile(T.css("#content button").visibility(), backend=backend).extract(scoped_media_html)["state"] == "visible"
    assert compile(T.css("button").visible().one().attr("onclick").js_call().arg(0), backend=backend).extract(scoped_media_html) == "main"

    # @keyframes altering opacity/display remains conservative ("unresolved_css")
    kf_html = "<style>@keyframes fade { to { opacity: 0; } }</style><button>B</button>"
    kf_vis = compile(T.css("button").visibility(), backend=backend).extract(kf_html)
    assert kf_vis["state"] == "unknown" and "unresolved_css" in kf_vis["reasons"]


def test_script_js_call_whitespace_base64_one_and_lite_parse_html_inheritance():
    from oxide_parse import decompile, to_ir

    inner = (
        '<p>Проверка тестового блока:</p>'
        '<div style="cursor: pointer;" class="testcode4 testcode1" onclick="testcode3(\'post\', data, \'testcode10\')">Тест</div>'
        '<div style="cursor: pointer;" class="testcode5 testcode1" onclick="testcode3(\'post\', data, \'testcode11\')">Тест</div>'
        '<div style="cursor: pointer;" class="testcode6 testcode1" onclick="testcode3(\'post\', data, \'testcode12\')">Тест</div>'
        '<style>.testcode4 {display: none;} .testcode6 {display: none;} .testcode5 {}</style>'
    )
    b64_raw = base64.b64encode(inner.encode("utf-8")).decode("ascii")
    b64_spaced = b64_raw[:20] + " \\n\\t " + b64_raw[20:60] + "   " + b64_raw[60:]

    page = f"""<head><script src="/app.js"></script></head>
<body>
  <div class="info" id="content"></div>
  <script>
    function b64_to_utf8(str) {{
      str = str.replace(/\\s/g, '');
      return decodeURIComponent(escape(window.atob(str)));
    }}
    document.getElementById("content").innerHTML = b64_to_utf8("{b64_spaced}");
  </script>
</body>"""

    schema = (
        T.xpath("//script[contains(., 'b64_to_utf8')]")
        .text()
        .js_call("b64_to_utf8")
        .arg(0)
        .base64_decode()
        .parse_html(
            T.css("[onclick]").visible().one().attr("onclick").js_call().arg(2)
        )
        .required()
    )
    for eng in ("lite", "scraper"):
        plan = compile(schema, backend=eng)
        assert plan.extract(page) == "testcode11"
        if eng == "lite":
            assert "parse_html(backend=lite" in plan.explain()

        empty_payload = base64.b64encode(b"<p>No buttons</p>").decode("ascii")
        with pytest.raises(OxideParseError):
            plan.extract(f"<script>const html = b64_to_utf8('{empty_payload}');</script>")

    # Fail-closed via .one().required() if multiple visible buttons appear
    ambiguous_inner = '<div onclick="f(1, data, \'a\')">A</div><div onclick="f(1, data, \'b\')">B</div>'
    ambiguous_b64 = base64.b64encode(ambiguous_inner.encode("utf-8")).decode("ascii")
    ambiguous_page = f"<script>function b64_to_utf8(s){{return s;}} document.getElementById('content').innerHTML = b64_to_utf8('{ambiguous_b64}');</script>"
    with pytest.raises(OxideParseError):
        compile(schema, backend="lite").extract(ambiguous_page)

    # .one() parity across DOM, stream, and json, plus decompile round-trip
    for eng in ("lite", "scraper", "stream"):
        one_schema = {"v": T.css("li").map(T.text()).one()}
        assert compile(one_schema, backend=eng).extract("<ul><li>Only</li></ul>") == {"v": "Only"}
        assert compile(one_schema, backend=eng).extract("<ul><li>A</li><li>B</li></ul>") == {"v": None}
        assert compile(one_schema, backend=eng).extract("<ul></ul>") == {"v": None}
    assert compile(T.one(), backend="json").extract([42]) == 42
    assert compile(T.one(), backend="json").extract([]) is None
    assert compile(T.one(), backend="json").extract([1, 2]) is None
    assert "T.css('li').one().text()" in decompile(to_ir(T.css("li").one().text()))

    # Compact JWT segments must still reject ASCII whitespace
    with pytest.raises(OxideParseError):
        compile(T["t"].decode_jwt_unverified(), backend="json").extract({"t": "e3 0.eyJwYWdlIjoyfQ.c2ln"})


def test_style_cascade_and_dataattr_honeypot_case():
    from oxide_parse import decompile, to_ir

    page = r"""<!DOCTYPE html>
<html dir="auto">
<head>
  <meta charset="utf-8">
  <style>
    @media (prefers-reduced-motion: reduce) {
      .testcode1 { transition: none; }
    }
  </style>
</head>
<body>
  <div class="info" id="content">in script</div>
<script>
function dataattr() {

document.getElementById("content").innerHTML = "<div class=\"testcode2\" style=\"border: 1px solid CanvasText; data-attr: testdata1;\" /></div><p>Test sample items</p><p><i class=\"testcode4 testcode2\" onclick=\"testcode3('post', data, 'testcode14')\"></i> <i class=\"testcode5 testcode2\" onclick=\"testcode3('post', data, 'testcode15')\"></i> <i class=\"testcode6 testcode2\" onclick=\"testcode3('post', data, 'testcode16')\"></i> <i class=\"testcode7 testcode2\" onclick=\"testcode3('post', data, 'testcode17')\"></i> <i class=\"testcode8 testcode2\" onclick=\"testcode3('post', data, 'testcode18')\"></i> <i class=\"testcode9 testcode2\" onclick=\"testcode3('post', data, 'testcode19')\"></i> <i class=\"testcode10 testcode2\" onclick=\"testcode3('post', data, 'testcode20')\"></i> <i class=\"testcode11 testcode2\" onclick=\"testcode3('post', data, 'testcode21')\"></i> <i class=\"testcode12 testcode2\" onclick=\"testcode3('post', data, 'testcode22')\"></i> <i class=\"testcode13 testcode2\" onclick=\"testcode3('post', data, 'testcode23')\"></i> </p><style>.testcode9 {border: 1px solid CanvasText; data-attr: testdata2;display:none;}.testcode4 {border: 1px solid CanvasText; data-attr: testdata3}.testcode10 {border: 1px solid CanvasText; data-attr: testdata4}.testcode12 {border: 1px solid CanvasText; data-attr: testdata5;display:none;}.testcode7 {border: 1px solid CanvasText; data-attr: testdata6}.testcode5 {border: 1px solid CanvasText; data-attr: testdata7;display:none;}.testcode13 {border: 1px solid CanvasText; data-attr: testdata8}.testcode11 {border: 1px solid CanvasText; data-attr: testdata9}.testcode6 {border: 1px solid CanvasText; data-attr: testdata10;display:none;}.testcode8 {border: 1px solid CanvasText; data-attr: testdata11;display:none;}</style>";
}
</script>
</body>
</html>"""

    schema = (
        T.css("script")
        .text()
        .js_string('document.getElementById("content").innerHTML')
        .parse_html({
            "target": T.css("div:not([onclick])").one().style("data-attr").required(),
            "others": T.css("[onclick]").visible().map({
                "data_attr": T.style("data-attr").required(),
                "onclick": T.attr("onclick").js_call().arg(2).required(),
            }),
        })
        .required()
    )
    expected = {
        "target": "testdata1",
        "others": [
            {"data_attr": "testdata3", "onclick": "testcode14"},
            {"data_attr": "testdata6", "onclick": "testcode17"},
            {"data_attr": "testdata4", "onclick": "testcode20"},
            {"data_attr": "testdata9", "onclick": "testcode21"},
            {"data_attr": "testdata8", "onclick": "testcode23"},
        ],
    }
    for eng in ("lite", "scraper"):
        assert compile(schema, backend=eng).extract(page) == expected

    # Resilience checks: class reordering, minified CSS, grouped/compound selectors,
    # specificity + !important + inline override, custom property case sensitivity,
    # quoted/paren semicolons, full dict mode, peephole select_first, auto fallback, decompile
    resilience_html = """<style>
      .testcode1{data-attr:wrong}.testcode10{data-attr:right}
      .base { color: gray; data-attr: base-val; --Token: Lower; }
      i.a, i.b { data-attr: grouped; }
      #hero { color: blue !important; content: "a; display: none"; }
      .pic { background-image: url("data:image/png;base64,iVBORw0KGgo="); }
    </style>
    <div class="testcode10 testcode2"></div>
    <i class="testcode2 b"></i>
    <p id="hero" class="base" style="color: red; --Token: Inline">Hi</p>
    <span class="pic">Img</span>
    <span class="empty"></span>"""

    for eng in ("lite", "scraper", "auto"):
        assert compile(T.css(".testcode10").style("data-attr"), backend=eng).extract(resilience_html) == "right"
        assert compile(T.css("i.b").style("data-attr"), backend=eng).extract(resilience_html) == "grouped"
        assert compile(T.css("#hero").style("color"), backend=eng).extract(resilience_html) == "blue"
        assert compile(T.css("#hero").style("--Token"), backend=eng).extract(resilience_html) == "Inline"
        assert compile(T.css("#hero").style("--token"), backend=eng).extract(resilience_html) is None
        assert compile(T.css(".pic").style("background-image"), backend=eng).extract(resilience_html) == 'url("data:image/png;base64,iVBORw0KGgo=")'
        assert compile(T.css("#hero").visible().one().style("content"), backend=eng).extract(resilience_html) == '"a; display: none"'
        assert compile(T.css(".empty").style(), backend=eng).extract(resilience_html) == {}
        assert compile(T.css(".missing").style(), backend=eng).extract(resilience_html) is None
        full_map = compile(T.css("#hero").style(), backend=eng).extract(resilience_html)
        assert full_map["color"] == "blue" and full_map["--Token"] == "Inline"

    assert "select_first" in compile(T.css("#hero").style("color"), backend="lite").explain()
    assert "T.css('#hero').style('color')" in decompile(to_ir(T.css("#hero").style("color")))
    assert "T.css('#hero').style()" in decompile(to_ir(T.css("#hero").style()))

    with pytest.raises(OxideParseError):
        compile(T.css("div").style("color"), backend="stream")
    with pytest.raises(ValueError):
        T.css("div").style("   ")
