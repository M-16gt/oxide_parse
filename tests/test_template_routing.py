"""Tests for multi-template HTML routing, structured reconciliation, onboarding, and SchemaRegistry modes."""
from __future__ import annotations

from itertools import permutations
import pathlib
import time
import tracemalloc

import pytest

from oxide_parse import (
    T,
    DataContract,
    FieldSpec,
    SchemaRegistry,
    StructuredSourceSpec,
    TemplateMatchSpec,
    TemplateRouteError,
    TemplateRouter,
    TemplateVariant,
    follow,
    to_ir,
)

pytest.importorskip("oxide_parse._core")

A = '<main data-sku="42"><b class="price">70</b></main>'
B = '<table data-sku="42"><tr><td>70</td></tr></table>'
C = '<script type="application/ld+json">{"@type":"Product","sku":"42","offers":{"price":"70"}}</script>'
OK = {"sku": "42", "price": 70}

CASES = [
    ("01", A, None, "card", OK),
    ("02", B, None, "table", OK),
    ("03", C, None, "ld", OK),
    ("04", A + B, None, "ambiguous", None),
    ("05", A + A, None, "ambiguous", None),
    ("06", A + C, None, "card", OK),
    ("07", A + C.replace("70", "95"), None, "conflict", None),
    ("08", A.replace("42", "91"), None, "invalid", None),
    ("09", A.replace("70", "0"), None, "card", {"sku": "42", "price": 0}),
    ("10", A.replace("70", "N/A"), None, "invalid", None),
    ("11", '<aside class="price">900</aside>' + B, None, "table", OK),
    ("12", "<h1>Verify you are human</h1>", None, "unknown", None),
    ("13", A, "challenge", "challenge", None),
    ("14", B, "auth_wall", "auth_wall", None),
    ("15", '<div id="app"></div>', "incomplete", "incomplete", None),
    ("16", A.replace("</main>", '<b class="price">90</b></main>'), None, "invalid", None),
    ("17", C + C, None, "ambiguous", None),
    ("18", A.replace("price", "p_93"), None, "invalid", None),
    ("19", A.replace("42", "91") + C, None, "invalid", None),
    ("20", A.replace("70", " 70 "), None, "card", OK),
    ("21", "<div>70</div>", None, "unknown", None),
    ("22", A + C.replace("42", "91"), None, "card", OK),
    ("23", A.replace("70", ""), None, "invalid", None),
    ("24", C.replace("70", "N/A"), None, "invalid", None),
]


def _product_contract() -> DataContract:
    return DataContract(
        kind="object",
        fields={
            "sku": FieldSpec(type="string", required=True),
            "price": FieldSpec(type="int", required=True, minimum=0),
        },
    )


def _card_ir():
    return to_ir(
        {
            "sku": T.css("main[data-sku]").attr("data-sku"),
            "price": T.css("main[data-sku] .price").map(T.text().strip()),
        }
    )


def _table_ir():
    return to_ir(
        {
            "sku": T.css("table[data-sku]").attr("data-sku"),
            "price": T.css("table[data-sku] td").map(T.text().strip()),
        }
    )


def _build_router(backend: str = "lite") -> TemplateRouter:
    return TemplateRouter(
        [
            TemplateVariant("card", _card_ir(), TemplateMatchSpec(root_css="main[data-sku]"), is_ir=True),
            TemplateVariant("table", _table_ir(), TemplateMatchSpec(root_css="table[data-sku]"), is_ir=True),
        ],
        structured_sources=[StructuredSourceSpec.json_ld_product("ld")],
        contract=_product_contract(),
        backend=backend,
    )


def _seed_registry(root: pathlib.Path, order: tuple[str, ...] = ("card", "table", "ld"), engine: str = "lite") -> SchemaRegistry:
    reg = SchemaRegistry(root)
    for item in order:
        if item == "card":
            reg.register("shop.test", "card", _card_ir(), engine=engine, match=TemplateMatchSpec(root_css="main[data-sku]"))
        elif item == "table":
            reg.register("shop.test", "table", _table_ir(), engine=engine, match=TemplateMatchSpec(root_css="table[data-sku]"))
        elif item == "ld":
            reg.register_structured_source("shop.test", StructuredSourceSpec.json_ld_product("ld"))
    return reg


def test_registry_resolve_legacy_vs_auto_repro(tmp_path: pathlib.Path):
    html = '<table data-sku="42"><tr><td>70</td></tr></table>'
    reg = SchemaRegistry(tmp_path)
    for name, selector in [("product", ".price"), ("table", "td")]:
        reg.register("shop.test", name, to_ir({"price": T.css(selector).text().int()}), engine="lite")

    # Legacy mode preserves backward-compatible registration priority when template=None
    assert reg.resolve(url="https://shop.test/p/42", html=html, template=None).extract(html) == {"price": None}
    assert reg.resolve(url="https://shop.test/p/42", html=html, template="table").extract(html) == {"price": 70}

    # Explicit mode="auto" / SchemaRegistry(..., resolve_mode="auto") selects "table" automatically
    assert reg.resolve(url="https://shop.test/p/42", html=html, mode="auto").extract(html) == {"price": 70}
    reg_auto = SchemaRegistry(tmp_path, resolve_mode="auto")
    assert reg_auto.resolve(url="https://shop.test/p/42", html=html).extract(html) == {"price": 70}

    with pytest.raises(TemplateRouteError, match="no active template matched"):
        reg_auto.resolve(url="https://shop.test/p/42", html="<div>70</div>")


@pytest.mark.parametrize("cid,html,gate,expected_status,expected_payload", CASES, ids=[c[0] for c in CASES])
def test_prototype_24_cases_via_router_and_registry(
    tmp_path: pathlib.Path,
    cid: str,
    html: str,
    gate: str | None,
    expected_status: str,
    expected_payload: dict | None,
):
    router = _build_router("lite")
    got = router.route(html, url="https://shop.test/p/42", expected={"sku": "42"}, gate=gate).as_tuple()
    assert got == (expected_status, expected_payload), (cid, got)

    reg = _seed_registry(tmp_path / f"case_{cid}")
    reg_got = reg.route(
        html,
        url="https://shop.test/p/42",
        expected={"sku": "42"},
        gate=gate,
        contract=_product_contract(),
    ).as_tuple()
    assert reg_got == (expected_status, expected_payload), (cid, reg_got)


def test_r01_all_6_registration_orders(tmp_path: pathlib.Path):
    for idx, order in enumerate(permutations(["card", "table", "ld"])):
        reg = _seed_registry(tmp_path / f"perm_{idx}", order=order)
        dec_b = reg.route(B, url="https://shop.test/p/42", expected={"sku": "42"}, contract=_product_contract())
        assert dec_b.as_tuple() == ("table", {"sku": "42", "price": 70}), order

        dec_ab = reg.route(A + B, url="https://shop.test/p/42", expected={"sku": "42"}, contract=_product_contract())
        assert dec_ab.as_tuple() == ("ambiguous", None), order

        dec_c = reg.route(C, url="https://shop.test/p/42", expected={"sku": "42"}, contract=_product_contract())
        assert dec_c.as_tuple() == ("ld", {"sku": "42", "price": 70}), order


def test_r02_sequence_reopen_and_fingerprint_version_isolation(tmp_path: pathlib.Path):
    reg_dir = tmp_path / "reg"
    reg = SchemaRegistry(reg_dir)
    ad_card_v1 = to_ir(
        {
            "sku": T.css("main[data-sku]").attr("data-sku"),
            "price": T.css("main[data-sku] .price", adaptive="price", mode="verify", role="price").text().strip(),
        }
    )
    ad_card_v2 = to_ir(
        {
            "sku": T.css("main[data-sku]").attr("data-sku"),
            "price": T.css("main[data-sku] .price-v2", adaptive="price", mode="verify", role="price").text().strip(),
        }
    )
    m_v1 = reg.register("shop.test", "card", ad_card_v1, match=TemplateMatchSpec(root_css="main[data-sku]"))
    reg.register("shop.test", "table", _table_ir(), match=TemplateMatchSpec(root_css="table[data-sku]"))
    reg.register_structured_source("shop.test", StructuredSourceSpec.json_ld_product("ld"))

    # A -> B -> C -> A sequence
    d1 = reg.route(A, url="https://shop.test/p/42", expected={"sku": "42"}, contract=_product_contract())
    assert d1.as_tuple() == ("card", OK)
    assert d1.adaptive_state is not None
    state_v1 = reg.get_active("shop.test", "card").adaptive_state
    assert state_v1 is not None

    # Register v2 on card with distinct state, verify v1 & v2 fingerprints never cross
    m_v2 = reg.register(
        "shop.test",
        "card",
        ad_card_v2,
        adaptive_state='{"v":2}',
        match=TemplateMatchSpec(root_css="main[data-sku]"),
    )
    assert m_v2.schema_version == 2
    rolled = reg.rollback("shop.test", "card", version=m_v1.schema_version)
    assert rolled.adaptive_state == state_v1

    # B -> C -> reopen registry -> A
    assert reg.route(B, url="https://shop.test/p/42", expected={"sku": "42"}, contract=_product_contract()).as_tuple() == (
        "table",
        OK,
    )
    assert reg.route(C, url="https://shop.test/p/42", expected={"sku": "42"}, contract=_product_contract()).as_tuple() == (
        "ld",
        OK,
    )

    reopened = SchemaRegistry(reg_dir)
    d4 = reopened.route(A, url="https://shop.test/p/42", expected={"sku": "42"}, contract=_product_contract())
    assert d4.as_tuple() == ("card", OK)
    assert reopened.get_active("shop.test", "table").adaptive_state is None


def test_r03_unknown_blocked_and_conflict_zero_calls_and_state_unchanged(tmp_path: pathlib.Path):
    reg = SchemaRegistry(tmp_path)
    ad_card = to_ir(
        {
            "sku": T.css("main[data-sku]").attr("data-sku"),
            "price": T.css("main[data-sku] .price", adaptive="price", mode="verify", role="price").text().strip(),
        }
    )
    reg.register("shop.test", "card", ad_card, match=TemplateMatchSpec(root_css="main[data-sku]"))
    reg.register_structured_source("shop.test", StructuredSourceSpec.json_ld_product("ld"))

    # Train baseline adaptive fingerprint on valid A
    ok_dec = reg.route(A, url="https://shop.test/p/42", expected={"sku": "42"}, contract=_product_contract())
    assert ok_dec.as_tuple() == ("card", OK)
    saved_meta = reg.get_active("shop.test", "card")
    assert saved_meta is not None and saved_meta.adaptive_state is not None

    fetch_calls = 0
    repair_calls = 0

    def _fetch(**_kw):
        nonlocal fetch_calls
        fetch_calls += 1
        return "<html></html>"

    def _repair(_req):
        nonlocal repair_calls
        repair_calls += 1
        return {"price": ".new"}

    dc = _product_contract()
    assert reg.route("<div>70</div>", url="https://shop.test/p/42", contract=dc, fetch=_fetch, repair=_repair).status == "unknown"
    assert reg.route('<form><input type="password"></form>', url="https://shop.test/p/42", contract=dc, fetch=_fetch, repair=_repair).status == "auth_wall"
    assert reg.route(A, url="https://shop.test/p/42", gate="challenge", contract=dc, fetch=_fetch, repair=_repair).status == "challenge"
    assert reg.route(A + C.replace("70", "95"), url="https://shop.test/p/42", expected={"sku": "42"}, contract=dc, fetch=_fetch, repair=_repair).status == "conflict"

    assert fetch_calls == 0
    assert repair_calls == 0
    after_meta = reg.get_active("shop.test", "card")
    assert after_meta is not None
    assert after_meta.schema_version == saved_meta.schema_version
    assert after_meta.adaptive_state == saved_meta.adaptive_state


def test_r04_mixed_catalog_preserves_order_and_skips_ad_block():
    router = _build_router("lite")
    listing = (
        '<section class="catalog">'
        '<main data-sku="101"><b class="price">55</b></main>'
        '<aside class="ad"><span class="price">999</span>Promo</aside>'
        '<table data-sku="102"><tr><td>70</td></tr></table>'
        "</section>"
    )
    res = router.route_items(listing, item_css="section.catalog > *")
    assert res.records == [{"sku": "101", "price": 55}, {"sku": "102", "price": 70}]
    assert res.ignored_count == 1
    assert res.invalid_count == 0
    assert [it.template for it in res.items] == ["card", None, "table"]


def test_r05_dual_layout_active_marker_vs_ambiguous():
    dual_with_marker = (
        '<div data-variant="desktop" data-active="false"><span class="price">100</span></div>'
        '<div data-variant="mobile" data-active="true"><span class="price">70</span></div>'
    )
    dual_no_marker = (
        '<div data-variant="desktop"><span class="price">100</span></div>'
        '<div data-variant="mobile"><span class="price">70</span></div>'
    )
    dc = DataContract(kind="object", fields={"price": FieldSpec(type="int", required=True, minimum=0)})

    r_marked = TemplateRouter(
        [
            TemplateVariant(
                "desktop",
                {"price": T.css('div[data-variant="desktop"] .price').map(T.text().strip())},
                TemplateMatchSpec(root_css='div[data-variant="desktop"]', active_css='div[data-variant="desktop"][data-active="true"]'),
            ),
            TemplateVariant(
                "mobile",
                {"price": T.css('div[data-variant="mobile"] .price').map(T.text().strip())},
                TemplateMatchSpec(root_css='div[data-variant="mobile"]', active_css='div[data-variant="mobile"][data-active="true"]'),
            ),
        ],
        contract=dc,
    )
    assert r_marked.route(dual_with_marker).as_tuple() == ("mobile", {"price": 70})
    assert r_marked.route(dual_no_marker).as_tuple() == ("ambiguous", None)

    r_unmarked = TemplateRouter(
        [
            TemplateVariant("desktop", {"price": T.css('div[data-variant="desktop"] .price').text().int()}, TemplateMatchSpec(root_css='div[data-variant="desktop"]')),
            TemplateVariant("mobile", {"price": T.css('div[data-variant="mobile"] .price').text().int()}, TemplateMatchSpec(root_css='div[data-variant="mobile"]')),
        ],
        contract=dc,
    )
    assert r_unmarked.route(dual_with_marker).as_tuple() == ("ambiguous", None)


def test_r06_broken_field_local_repair_vs_root_swap_to_b_without_repair(tmp_path: pathlib.Path):
    reg = SchemaRegistry(tmp_path)
    ad_card = to_ir(
        {
            "sku": T.css("main[data-sku]").attr("data-sku"),
            "price": T.css("main[data-sku] .price", adaptive="price", threshold=0.99, mode="verify", role="price")
            .text()
            .strip(),
        }
    )
    reg.register("shop.test", "card", ad_card, match=TemplateMatchSpec(root_css="main[data-sku]"))
    reg.register("shop.test", "table", _table_ir(), match=TemplateMatchSpec(root_css="table[data-sku]"))

    dc = _product_contract()
    assert reg.route(A, url="https://shop.test/p/42", expected={"sku": "42"}, contract=dc).as_tuple() == ("card", OK)

    repairs = []

    def _repair(req):
        repairs.append(req["key"])
        return {req["key"]: "main[data-sku] .new-p"}

    # 1. CSS inside A changed while root stayed -> local repair succeeds on A
    broken_a = '<main data-sku="42"><section><div class="box"><span class="new-p">70</span></div></section></main>'
    repaired_dec = reg.route(broken_a, url="https://shop.test/p/42", expected={"sku": "42"}, contract=dc, repair=_repair)
    assert repaired_dec.as_tuple() == ("card", OK)
    assert repaired_dec.repaired is True
    assert repairs == ["price"]
    assert reg.get_active("shop.test", "card").schema_version == 2

    # 2. Root switched completely to B -> routes directly to B without calling repair on A
    repairs.clear()
    b_dec = reg.route(B, url="https://shop.test/p/42", expected={"sku": "42"}, contract=dc, repair=_repair)
    assert b_dec.as_tuple() == ("table", OK)
    assert repairs == []


def test_r07_crawl4ai_overbroad_selector_rejected_on_holdout(tmp_path: pathlib.Path):
    reg = SchemaRegistry(tmp_path)
    reg.register("shop.test", "card", _card_ir(), match=TemplateMatchSpec(root_css="main[data-sku]"))
    dc = _product_contract()

    # Candidate uses universal `.price` which succeeds on train page, but leaks `<aside class="price">900</aside>` on holdout!
    overbroad_crawl4ai = {
        "name": "table",
        "baseSelector": "table[data-sku]",
        "fields": [
            {"name": "sku", "selector": "table[data-sku]", "type": "attribute", "attribute": "data-sku"},
            {"name": "price", "selector": ".price", "type": "text"},
        ],
    }
    holdout_with_ad = '<aside class="price">900</aside><table data-sku="42"><b class="price">70</b></table>'
    res_bad = reg.onboard_variant(
        "shop.test",
        train_samples=['<table data-sku="42"><b class="price">70</b></table>'],
        holdout_samples=[holdout_with_ad],
        negative_samples=[A],
        candidate=overbroad_crawl4ai,
        contract=dc,
        expected_holdout=[{"sku": "42", "price": 70}],
    )
    assert res_bad.accepted is False
    assert res_bad.status == "rejected"
    assert reg.get_active("shop.test", "table") is None
    assert reg.get_active("shop.test", "card").schema_version == 1

    # Also block follow inside untrusted LLM candidate and preserve insufficient_evidence status
    follow_cand = {
        "template": "evil",
        "match": {"root_css": "table[data-sku]"},
        "ir": to_ir({"sku": T.css("table").attr("data-sku"), "price": follow(T.css("a").attr("href"), T.css("b").text().int())}),
    }
    res_net = reg.onboard_variant("shop.test", train_samples=[B], candidate=follow_cand)
    assert res_net.accepted is False
    assert any("follow/paginate" in r for r in res_net.reasons)

    res_insuff = reg.onboard_variant(
        "shop.test",
        train_samples=[A, B],
        generate_fn=lambda _p, _f, _a: {"status": "insufficient_evidence", "reason": "incompatible layouts"},
    )
    assert res_insuff.accepted is False
    assert res_insuff.status == "insufficient_evidence"


def test_r08_search_empty_results_first_page_only_vs_loading_shell():
    router = _build_router("lite")
    empty_banner = "<main><h2>No results found</h2><p>Try another query.</p></main>"
    loading_shell = '<div id="app"></div>Loading...'

    p1 = router.route(empty_banner, url="https://shop.test/search?q=none", task="search", page=1)
    assert p1.as_tuple() == ("empty_results", [])
    assert p1.accepted is True

    p2 = router.route(empty_banner, url="https://shop.test/search?q=none&p=2", task="search", page=2)
    assert p2.as_tuple() == ("empty_results", None)
    assert p2.accepted is False

    prod_empty = router.route(empty_banner, url="https://shop.test/p/42", task="product", page=1)
    assert prod_empty.as_tuple() == ("empty_results", None)
    assert prod_empty.accepted is False

    shell = router.route(loading_shell, url="https://shop.test/search?q=x", task="search", page=1)
    assert shell.as_tuple() == ("incomplete_shell", None)
    assert shell.accepted is False


@pytest.mark.parametrize("engine", ["lite", "scraper"])
def test_r09_engine_and_storage_parity(tmp_path: pathlib.Path, engine: str):
    mem_router = _build_router(engine)
    file_reg = _seed_registry(tmp_path / f"reg_{engine}", engine=engine)
    dc = _product_contract()

    for cid, html, gate, expected_status, expected_payload in CASES:
        got_mem = mem_router.route(html, url="https://shop.test/p/42", expected={"sku": "42"}, gate=gate).as_tuple()
        got_file = file_reg.route(
            html,
            url="https://shop.test/p/42",
            expected={"sku": "42"},
            gate=gate,
            contract=dc,
            backend=engine,
        ).as_tuple()
        assert got_mem == (expected_status, expected_payload), (engine, cid, got_mem)
        assert got_file == got_mem, (engine, cid, got_file)


def test_r10_embedded_irrelevant_product_same_price_identity_check():
    router = _build_router("lite")
    # Embedded irrelevant product with identical price=70, swapped block order, changed IDs -> identity must still match sku=42
    irrelevant_dom = (
        '<div id="other-91">'
        '<script type="application/ld+json">{"@type":"Product","sku":"42","offers":{"price":"70"}}</script>'
        '<main data-sku="91"><b class="price">70</b></main>'
        "</div>"
    )
    dec = router.route(irrelevant_dom, expected={"sku": "42"})
    assert dec.as_tuple() == ("invalid", None)

    # Without external expected, DOM sku="91" matches matching JSON-LD "91" (ignores unrelated JSON-LD "42" even at same price!)
    two_ld_same_price = (
        '<script type="application/ld+json">{"@type":"Product","sku":"42","offers":{"price":"70"}}</script>'
        '<script type="application/ld+json">{"@type":"Product","sku":"91","offers":{"price":"95"}}</script>'
        '<main data-sku="91"><b class="price">95</b></main>'
    )
    dec_auto = router.route(two_ld_same_price)
    assert dec_auto.as_tuple() == ("card", {"sku": "91", "price": 95})


def test_scaling_2_10_50_variants_single_probe_no_n_follows():
    follow_calls = 0

    def _never_fetch(**_kw):
        nonlocal follow_calls
        follow_calls += 1
        return "<b>0</b>"

    dc = DataContract(kind="object", fields={"sku": FieldSpec(type="string", required=True), "price": FieldSpec(type="int", required=True)})
    timings = {}
    for count in (2, 10, 50):
        variants = [
            TemplateVariant(
                "target",
                _table_ir(),
                TemplateMatchSpec(root_css="table[data-sku]"),
                is_ir=True,
            )
        ]
        for i in range(1, count):
            variants.append(
                TemplateVariant(
                    f"other_{i}",
                    {
                        "sku": T.css(f'section[data-kind="v{i}"]').attr("data-sku"),
                        "price": follow(request={"url": f"https://ex.test/{i}"}, schema=T.css("b").text().int()),
                    },
                    TemplateMatchSpec(root_css=f'section[data-kind="v{i}"]'),
                )
            )
        router = TemplateRouter(variants, contract=dc, backend="lite")
        # Warmup probe compile
        assert router.route(B, expected={"sku": "42"}, fetch=_never_fetch).as_tuple() == ("target", OK)

        tracemalloc.start()
        t0 = time.perf_counter()
        for _ in range(20):
            _ = router.probe(B)
        probe_ms = (time.perf_counter() - t0) * 1000.0 / 20.0
        t1 = time.perf_counter()
        for _ in range(20):
            dec = router.route(B, expected={"sku": "42"}, fetch=_never_fetch)
            assert dec.accepted is True
        route_ms = (time.perf_counter() - t1) * 1000.0 / 20.0
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        timings[count] = (probe_ms, route_ms, peak_bytes)

    assert follow_calls == 0
    assert timings[50][0] < 10.0, f"50-variant single probe unexpectedly slow: {timings}"
