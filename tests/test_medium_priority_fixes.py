"""Tests covering medium-priority audit fixes (#5-#10)."""
from __future__ import annotations

import asyncio
import json
import pathlib
import warnings

import pytest

from oxide_parse import (
    OxideParseError,
    OxideParseFallbackWarning,
    Plan,
    T,
    compile,
    decompile,
    to_ir,
    validate_ir,
)
from oxide_parse.__main__ import main

pytestmark = pytest.mark.skipif(
    "lite" not in {e.name for e in __import__("oxide_parse").engines()},
    reason="requires compiled native extension with full features",
)


# ---- Item 5: XPath 1.0 (following::, preceding::, namespace::, id(), comment()) ----

def test_xpath_following_preceding_namespace_id_and_comments():
    html = (
        '<html xmlns:ex="https://ex.test/ns" xml:lang="en-US">'
        '<body id="top">'
        '<!-- top comment -->'
        '<div id="a"><ul id="u"><li id="i1">One</li><li id="i2" class="mid">Two</li><li id="i3">Three</li></ul></div>'
        '<div id="b"><p id="p1">Tail</p><span id="i1">Dup</span></div>'
        '</body></html>'
    )
    for backend in ("lite", "scraper"):
        # following:: returns descendants & following siblings of ancestors in document order
        assert compile(T.xpath("//li[@id='i2']/following::*/@id"), backend=backend).extract(html) == [
            "i3", "b", "p1", "i1"
        ]
        assert compile(T.xpath("//li[@id='i2']/following::*[1]/@id"), backend=backend).extract(html) == ["i3"]

        # preceding:: excludes ancestors, uses reverse document order for [pos], returns document order
        assert compile(T.xpath("//p[@id='p1']/preceding::*[1]/@id"), backend=backend).extract(html) == ["i3"]
        assert compile(T.xpath("//p[@id='p1']/preceding::li/@id"), backend=backend).extract(html) == [
            "i1", "i2", "i3"
        ]
        assert compile(T.xpath("string(//p[@id='p1']/preceding::li)"), backend=backend).extract(html) == "One"

        # namespace:: exposes in-scope xml + xmlns bindings
        assert compile(T.xpath("string(//div[@id='a']/namespace::xml)"), backend=backend).extract(html) == (
            "http://www.w3.org/XML/1998/namespace"
        )
        assert compile(T.xpath("string(//div[@id='a']/namespace::ex)"), backend=backend).extract(html) == (
            "https://ex.test/ns"
        )
        assert compile(T.xpath("count(//div[@id='a']/namespace::*)"), backend=backend).extract(html) >= 2

        # id() handles single id, whitespace-separated multiple ids, node-sets, and duplicate ids (first wins)
        assert compile(T.xpath("id('i2')/text()"), backend=backend).extract(html) == ["Two"]
        assert compile(T.xpath("id('p1 i2')/@id"), backend=backend).extract(html) == ["i2", "p1"]
        assert compile(T.xpath("id('i1')/text()"), backend=backend).extract(html) == ["One"]

        # comment() step
        assert compile(T.xpath("//body/comment()"), backend=backend).extract(html) == [" top comment "]


# ---- Item 6: CSS selectors coverage (Cascadia + Sizzle extensions) ----

def test_css_extended_selectors_lite_and_stream():
    html = (
        '<div lang="en-US" id="box">'
        '<p id="p1" title="foo">alpha</p>'
        '<p id="p2">01234<em id="em1">567</em>89</p>'
        '<p id="p3"></p>'
        '<a id="a1" href="https://shop.test/items/12">Item</a>'
        '<form><input id="in1" type="text"><input id="btn1" type="button">'
        '<select id="sel1"><option id="opt1" selected>A</option><option id="opt2">B</option></select>'
        '<textarea id="ta1"></textarea></form>'
        '<h2>Heading</h2>'
        '</div>'
    )
    schema = {
        "neq": T.css('p[title!="foo"]').map(T.attr("id")),
        "regex_attr": T.css('[href#=(/items/\\d+$)]').map(T.attr("id")),
        "contains_own": T.css('#box :containsOwn("01234")').map(T.attr("id")),
        "haschild": T.css('p:haschild(em)').map(T.attr("id")),
        "matches": T.css('p:matches(^alpha$)').map(T.attr("id")),
        "matches_own": T.css('#box :matchesOwn(^\\d+$)').map(T.attr("id")),
        "input": T.css(':input').map(T.attr("id")),
        "header": T.css(':header').map(T.text()),
        "button": T.css(':button').map(T.attr("id")),
        "text_input": T.css(':text').map(T.attr("id")),
        "selected": T.css(':selected').map(T.attr("id")),
        "link": T.css(':link').map(T.attr("id")),
        "parent": T.css('#p1:parent, #p3:parent').map(T.attr("id")),
        "lang": T.css('h2:lang(en)').map(T.text()),
    }
    res = compile(schema, backend="lite").extract(html)
    assert res == {
        "neq": ["p2", "p3"],
        "regex_attr": ["a1"],
        "contains_own": ["p2"],
        "haschild": ["p2"],
        "matches": ["p1"],
        "matches_own": ["p2", "em1"],
        "input": ["in1", "btn1", "sel1", "ta1"],
        "header": ["Heading"],
        "button": ["btn1"],
        "text_input": ["in1"],
        "selected": ["opt1"],
        "link": ["a1"],
        "parent": ["p1"],
        "lang": ["Heading"],
    }
    # Forward-only extended selectors work identically on `stream`
    stream_schema = {
        "neq": T.css('p[title!="foo"]').map(T.attr("id")),
        "regex_attr": T.css('[href#=(/items/\\d+$)]').map(T.attr("id")),
        "input": T.css(':input').map(T.attr("id")),
        "header": T.css(':header').map(T.text()),
        "lang": T.css('h2:lang(en)').map(T.text()),
    }
    assert compile(stream_schema, backend="stream").extract(html) == {
        "neq": ["p2", "p3"],
        "regex_attr": ["a1"],
        "input": ["in1", "btn1", "sel1", "ta1"],
        "header": ["Heading"],
        "lang": ["Heading"],
    }
    for unsupported in ("a:visited", "section:target"):
        with pytest.raises(OxideParseError):
            compile(T.css(unsupported).count(), backend="lite")


# ---- Item 7: auto -> DOM fallback strictness, warnings, explain & CLI ----

def test_auto_strict_fallback_warning_and_cli(tmp_path, capsys):
    dom_only_schema = {"x": T.xpath("//h1/text()")}
    stream_schema = {"h": T.css("h1").text()}

    with pytest.raises(OxideParseError):
        compile(dom_only_schema, backend="auto", engine_strict=True)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        plan = compile(dom_only_schema, backend="auto", warn_fallback=True)
    assert any(issubclass(w.category, OxideParseFallbackWarning) for w in caught)
    assert plan.fallback_reason and "schema cannot be streamed" in plan.fallback_reason
    assert "warning: auto fell back" in plan.explain()

    # Runtime DOM-reparenting fallback raises under `engine_strict=True`
    strict_stream = compile(stream_schema, backend="auto", engine_strict=True)
    assert strict_stream.extract("<h1>Normal</h1>") == {"h": "Normal"}
    with pytest.raises(OxideParseError, match="engine_strict"):
        strict_stream.extract("<table>hello<h1>T</h1></table>")

    # CLI validate --stream & --engine-strict
    ir_dom = tmp_path / "dom.json"
    ir_dom.write_text(json.dumps(to_ir(dom_only_schema)), encoding="utf-8")
    ir_stream = tmp_path / "stream.json"
    ir_stream.write_text(json.dumps(to_ir(stream_schema)), encoding="utf-8")

    assert main(["validate", str(ir_dom), "--stream"]) == 1
    captured = capsys.readouterr()
    assert "this schema cannot be streamed because" in captured.err

    assert main(["validate", str(ir_dom)]) == 0
    captured = capsys.readouterr()
    assert "note: this schema cannot be streamed because" in captured.err

    assert main(["validate", str(ir_stream), "--stream"]) == 0
    _ = capsys.readouterr()

    assert validate_ir(dom_only_schema, backend="auto", engine_strict=True)


# ---- Item 8: T.comments() and T.doctype() across engines ----

def test_comments_and_doctype_parity():
    html = (
        "<!DOCTYPE html>"
        "<!-- top -->"
        "<html><body>"
        "<div id='box'>"
        "<!-- direct -->"
        "<p><!-- nested --></p>"
        "</div>"
        "<script><!-- ignored in script --></script>"
        "<!--><!--->"
        "<div class='card'><!-- c1 --><b>A</b></div>"
        "<div class='card'><!-- c2 --><b>B</b></div>"
        "</body></html>"
    )
    schema = {
        "doc": T.doctype(),
        "all_comments": T.comments(),
        "top_comments": T.comments(deep=False),
        "body_own": T.css("body").comments(deep=False),
        "box_all": T.css("#box").comments(),
        "box_own": T.css("#box").comments(deep=False),
        "cards": T.css(".card").map({"c": T.comments(), "t": T.css("b").text()}),
    }
    expected = {
        "doc": "html",
        "all_comments": [" top ", " direct ", " nested ", "", "", " c1 ", " c2 "],
        "top_comments": [" top "],
        "body_own": ["", ""],
        "box_all": [" direct ", " nested "],
        "box_own": [" direct "],
        "cards": [{"c": [" c1 "], "t": "A"}, {"c": [" c2 "], "t": "B"}],
    }
    for backend in ("lite", "scraper", "stream", "auto"):
        p = compile(schema, backend=backend)
        if backend == "auto":
            assert p.engine == "stream"
        assert p.extract(html) == expected, backend

    # Fragment HTML without explicit <html>/<body> keeps body-level comments at root depth on lite/stream.
    frag = "<!-- a --><div id='box'><!-- b --></div><!--><!--->"
    for backend in ("lite", "stream"):
        assert compile({"top": T.comments(deep=False)}, backend=backend).extract(frag) == {
            "top": [" a ", "", ""]
        }

    assert compile({"doc": T.doctype()}, backend="auto").extract("<p>no doctype</p>") == {"doc": None}
    assert "T.comments(deep=False)" in decompile(to_ir({"x": T.comments(deep=False)}))
    assert "T.doctype()" in decompile(to_ir({"x": T.doctype()}))


# ---- Item 9: Adaptive list relocation & store versioning ----

def test_adaptive_list_relocation_wrapped_and_store_versioning(tmp_path):
    before = (
        '<div id="grid">'
        '<div class="col"><article class="old-card" data-kind="book"><h2>Book A</h2><span>$10</span></article></div>'
        '<div class="col"><article class="old-card" data-kind="book"><h2>Book B</h2><span>$20</span></article></div>'
        "</div>"
    )
    after = (
        '<div id="grid">'
        '<div class="col"><article class="new-card" data-kind="book"><h2>Book A</h2><span>$10</span></article></div>'
        '<div class="col"><article class="new-card" data-kind="book"><h2>Book B</h2><span>$20</span></article></div>'
        "</div>"
    )
    store_file = tmp_path / "fps.json"
    schema = {
        "books": T.css(".old-card", adaptive="books", threshold=0.5, list=True).map(
            {"title": T.css("h2").text(), "price": T.css("span").text()}
        )
    }
    p1 = compile(schema, backend="lite", adaptive_store=store_file)
    first_out = p1.extract(before)
    assert first_out == {"books": [{"title": "Book A", "price": "$10"}, {"title": "Book B", "price": "$20"}]}

    # On-disk FileStore uses a versioned envelope
    disk = json.loads(store_file.read_text(encoding="utf-8"))
    assert disk["version"] == 1
    assert disk["fingerprints"]["books"]["version"] == 1

    # Export default stays key map with per-fp version, export(versioned=True) wraps in version envelope
    ver_json = p1.export_adaptive_store(versioned=True)
    assert json.loads(ver_json)["version"] == 1

    # Reload in a fresh process from versioned file and relocate column-wrapped list
    p2 = compile(schema, backend="lite", adaptive_store=store_file)
    assert p2.extract(after) == first_out

    # Backwards-compatible loading of legacy unversioned store files
    legacy_file = tmp_path / "legacy.json"
    legacy_payload = json.loads(p1.export_adaptive_store())
    legacy_payload["books"].pop("version", None)
    legacy_file.write_text(json.dumps(legacy_payload), encoding="utf-8")
    p_legacy = compile(schema, backend="lite", adaptive_store=legacy_file)
    assert p_legacy.extract(after) == first_out

    # Unsupported future versions are rejected cleanly
    future_file = tmp_path / "future.json"
    future_file.write_text(json.dumps({"version": 99, "fingerprints": {}}), encoding="utf-8")
    with pytest.raises(OxideParseError, match="unsupported format version"):
        compile(schema, backend="lite", adaptive_store=future_file)


# ---- Item 10: Post-repair result validation & rollback ----

def test_post_repair_validation_builtin_and_python_hooks(tmp_path):
    store_path = tmp_path / "repair_fps.json"
    schema = {"price": T.css(".price", adaptive="price", threshold=0.99).text().int()}
    p = compile(schema, backend="lite", adaptive_store=store_path)
    assert p.extract('<div id="shop"><span class="price">10</span></div>') == {"price": 10}

    broken = '<div id="shop"><b class="note">free</b><em class="cost">42</em></div>'
    attempts = []

    def llm_with_bad_first_answer(req):
        attempts.append(req.get("previous_error"))
        if len(attempts) == 1:
            return {"price": "b.note"}  # valid CSS, but fails .int()!
        return {"price": "em.cost"}

    out = p.extract(broken, repair=llm_with_bad_first_answer)
    assert out == {"price": 42}
    assert attempts[0] is None and attempts[1] and "repair validation failed" in attempts[1]
    assert json.loads(p.export_adaptive_store())["price"]["tag"] == "em"

    # Python `validate_repair` hook catches type/range/regex mismatches even when core pipeline succeeded
    str_schema = {
        "sku": T.css(".sku", adaptive="sku", threshold=0.99).text().strip(),
        "qty": T.css(".qty", adaptive="qty", threshold=0.99).text().int(),
    }
    p2 = compile(str_schema, backend="lite", adaptive_store=tmp_path / "hook_fps.json")
    assert p2.extract('<div><span class="sku">SKU-100</span><span class="qty">5</span></div>') == {
        "sku": "SKU-100",
        "qty": 5,
    }
    broken2 = '<div><b class="wrong-sku">HELLO</b><em class="right-sku">SKU-200</em><i class="q">5</i></div>'
    seen_errors = []

    def batch_repair(batch):
        fields = {f["key"]: f for f in batch["fields"]}
        seen_errors.append({k: f.get("previous_error") for k, f in fields.items()})
        ans = {}
        if "sku" in fields:
            ans["sku"] = ".right-sku" if fields["sku"].get("previous_error") else ".wrong-sku"
        if "qty" in fields:
            ans["qty"] = "i.q"
        return ans

    res = p2.extract_or_repair(
        broken2,
        repair_batch=batch_repair,
        validate_repair={"sku": r"^SKU-\d+$", "qty": int},
    )
    assert res.repaired is True
    assert res.data == {"sku": "SKU-200", "qty": 5}
    assert seen_errors[1]["sku"] is not None

    # Rejected repair across all attempts rolls back cleanly without saving the bad selector
    always_bad = compile({"sku": T.css(".sku", adaptive="sku", threshold=0.99).text()}, backend="lite")
    always_bad.extract('<div><span class="sku">SKU-1</span></div>')
    res_fail = always_bad.extract_or_repair(
        '<div><b class="wrong">NOT-A-SKU</b></div>',
        repair=lambda r: {"sku": "b.wrong"},
        validate_repair=lambda key, val: isinstance(val, str) and val.startswith("SKU-"),
    )
    assert res_fail.repaired is False
    assert res_fail.data == {"sku": None}

    # Async aextract also enforces validate_repair
    async def run_async():
        async def arepair(req):
            return {"sku": "em.right" if req.get("previous_error") else "b.wrong"}

        p_async = compile({"sku": T.css(".sku", adaptive="sku", threshold=0.99).text()}, backend="lite")
        p_async.extract('<div><span class="sku">SKU-1</span></div>')
        return await p_async.aextract(
            '<div><b class="wrong">BAD</b><em class="right">SKU-9</em></div>',
            repair=arepair,
            validate_repair={"sku": r"^SKU-\d+$"},
        )

    assert asyncio.run(run_async()) == {"sku": "SKU-9"}
