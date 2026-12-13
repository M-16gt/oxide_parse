"""Acceptance and regression tests for Resilience v3, Adaptive v3, Crawl4AI validation, and DataContract."""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import os
import pathlib
import subprocess
import sys
import types

import pytest

from oxide_parse import Plan, T, coalesce, compile, follow, to_ir
import oxide_parse.migrate as migrate_mod
from oxide_parse.migrate import Crawl4AIPromptPatch, MigrationError, _validate_ir_for_crawl4ai, patch_crawl4ai_prompt
from oxide_parse.prompts import ROBUST_EXTRACTION_RULES, build_crawl4ai_schema_prompt
from oxide_parse.resilience import (
    ContractViolationError,
    DataContract,
    DriftDetector,
    FieldSpec,
    SchemaRegistry,
    SmartPlan,
    classify_document,
    compare_schemas,
    evaluate_contract,
    generate_schema,
    mutate_html,
)

pytest.importorskip("oxide_parse._core")


# ---------------------------------------------------------------------------
# P0-01: Adaptive v3 verification modes, struck price avoidance, and min_margin
# ---------------------------------------------------------------------------


def test_p0_01_struck_old_price_mode_verify_strict_and_default_compat():
    good_html = '<div class="product"><span class="price">100</span></div>'
    redesigned_html = '<div class="product"><del class="price">100</del><strong class="now">70</strong></div>'

    # Default mode="missing" preserves 100% legacy behavior when .price still matches a node
    legacy_plan = compile({"price": T.css(".price", adaptive="price").text().float()}, backend="lite")
    assert legacy_plan.extract(good_html) == {"price": 100.0}
    assert legacy_plan.extract(redesigned_html) == {"price": 100.0}

    # Opt-in mode="verify" detects struck <del class="price"> semantic shift and relocates to <strong class="now">
    verify_plan = compile(
        {"price": T.css(".price", adaptive="price", mode="verify", role="price").text().float()},
        backend="lite",
    )
    assert verify_plan.extract(good_html) == {"price": 100.0}
    assert verify_plan.extract(redesigned_html) == {"price": 70.0}

    # Opt-in mode="strict" also relocates cleanly when winner has sufficient margin
    strict_plan = compile(
        {"price": T.css(".price", adaptive="price", mode="strict", role="price").text().float()},
        backend="lite",
    )
    assert strict_plan.extract(good_html) == {"price": 100.0}
    assert strict_plan.extract(redesigned_html) == {"price": 70.0}


def test_p0_01_mode_sampled_verifies_periodically():
    good_html = '<div class="product"><span class="price">100</span></div>'
    redesigned_html = '<div class="product"><del class="price">100</del><strong class="now">70</strong></div>'

    plan = compile(
        {"price": T.css(".price", adaptive="price", mode="sampled", role="price", sample_rate=2).text().float()},
        backend="lite",
    )
    assert plan.extract(good_html) == {"price": 100.0}
    # Over two calls on redesigned HTML, sampled verification triggers and heals to 70.0
    outputs = [plan.extract(redesigned_html)["price"], plan.extract(redesigned_html)["price"]]
    assert 70.0 in outputs


def test_p0_01_ambiguity_min_margin_emits_miss_instead_of_guessing():
    good_html = '<div><span class="price">100</span></div>'
    ambiguous_html = '<div><span class="alt">100</span><span class="alt">200</span></div>'

    plan = compile(
        {"price": T.css(".price", adaptive="price", mode="strict", role="price", threshold=0.4).text().float()},
        backend="lite",
    )
    assert plan.extract(good_html) == {"price": 100.0}
    det = plan.extract_detailed(ambiguous_html)
    assert det.data == {"price": None}
    assert any(m.get("key") == "price" for m in det.misses)


# ---------------------------------------------------------------------------
# P0-02: Crawl4AI validator coverage, complete record ratio, and truthiness
# ---------------------------------------------------------------------------


def test_p0_02_crawl4ai_validator_rejects_one_of_hundred_prices():
    cards = []
    for idx in range(100):
        price_html = '<span class="price">$100</span>' if idx == 0 else ""
        cards.append(f'<article class="card"><h2 class="name">Item {idx}</h2>{price_html}</article>')
    html = "<main>" + "".join(cards) + "</main>"

    ir = to_ir(T.css("article.card").map({"name": T.css(".name").text(), "price": T.css(".price").text()}))
    rep = _validate_ir_for_crawl4ai(
        ir,
        html,
        expected_fields=["name", "price"],
        min_field_coverage=0.95,
        min_complete_ratio=0.95,
        backend="lite",
    )
    assert rep["schema_valid"] is True
    assert rep["execution_verified"] is True
    assert rep["coverage_by_field"] == {"name": 1.0, "price": 0.01}
    assert rep["complete_record_count"] == 1
    assert rep["complete_record_ratio"] == 0.01
    assert rep["accepted"] is False
    assert rep["success"] is False
    assert any("0.95" in reason and "price" in reason for reason in rep["reasons"])


def test_p0_02_zero_and_false_count_as_populated():
    html = "".join(
        '<article class="card"><span class="p">0</span><span class="s">false</span></article>' for _ in range(5)
    )
    ir = to_ir(
        T.css("article.card").map(
            {
                "price": T.css(".p").text().float(),
                "in_stock": T.css(".s").text().bool(),
            }
        )
    )
    rep = _validate_ir_for_crawl4ai(ir, html, expected_fields=["price", "in_stock"], backend="lite")
    assert rep["accepted"] is True
    assert rep["coverage_by_field"] == {"price": 1.0, "in_stock": 1.0}
    assert rep["complete_record_ratio"] == 1.0


# ---------------------------------------------------------------------------
# §11 Acceptance Scenarios #1 - #26
# ---------------------------------------------------------------------------


def test_scenario_01_rename_class():
    base = '<div class="product"><span class="price">$42.00</span></div>'
    mutated = mutate_html(base, "rename_class", old="price", new="cost")
    plan = compile({"price": T.css(".price", adaptive="price", mode="verify", role="price").text().price()}, backend="lite")
    assert plan.extract(base)["price"]["amount"] == 42.0
    assert plan.extract(mutated)["price"]["amount"] == 42.0


def test_scenario_02_remove_class_recovers_via_coalesce_and_label():
    base = '<div class="card"><span class="lbl">Price</span><span class="price">$55</span></div>'
    mutated = mutate_html(base, "remove_class", name="price")
    schema = {"price": coalesce(T.css(".price").text().price(), T.label(["Price", "Стоимость"]).text().price())}
    plan = compile(schema, backend="lite")
    assert plan.extract(base)["price"]["amount"] == 55.0
    assert plan.extract(mutated)["price"]["amount"] == 55.0


def test_scenario_03_change_id_with_entity_pairing():
    html_a = '<div id="sku-1" data-sku="sku-1"><h1 class="title">Widget</h1><span class="price">$19</span></div>'
    html_b = mutate_html(html_a, "change_id", old="sku-1", new="sku-1-v2")
    plan = compile(
        {"id": T.css("div").attr("id"), "title": T.css(".title").text(), "price": T.css(".price").text().float()},
        backend="lite",
    )
    out = plan.extract(html_b)
    assert out["id"] == "sku-1-v2"
    assert out["title"] == "Widget"
    assert out["price"] == 19.0


def test_scenario_04_05_add_and_remove_wrapper():
    base = '<div class="card"><span class="price">$15</span></div>'
    wrapped = mutate_html(base, "add_wrapper", tag="span", wrapper_tag="section", wrapper_class="inner")
    unwrapped = mutate_html(wrapped, "remove_wrapper", wrapper_tag="section")
    plan = compile({"price": T.css(".card .price").text().float()}, backend="lite")
    assert plan.extract(wrapped) == {"price": 15.0}
    assert plan.extract(unwrapped) == {"price": 15.0}


def test_scenario_06_shuffle_children_preserves_contract_by_id():
    base = (
        "<main>"
        '<article class="card"><span class="id">A</span><span class="price">10</span></article>'
        '<article class="card"><span class="id">B</span><span class="price">20</span></article>'
        "</main>"
    )
    shuffled = mutate_html(base, "shuffle_children", parent_tag="main")
    plan = compile(T.css("article.card").map({"id": T.css(".id").text(), "price": T.css(".price").text().float()}), backend="lite")
    expected = plan.extract(base)
    got = plan.extract(shuffled)
    contract = DataContract(
        fields={"id": FieldSpec(type="string", required=True), "price": FieldSpec(type="decimal", required=True)},
        unique_key=("id",),
    )
    rep = evaluate_contract(contract, got, expected_records=expected, id_key="id")
    assert rep.passed is True
    assert rep.discovery_recall == 1.0
    assert rep.extraction_precision == 1.0


def test_scenario_07_insert_ad_excluded_by_repeated():
    base = (
        "<main>"
        '<div class="card"><span class="lbl">Title</span><h2>Book 1</h2><span class="lbl">Price</span><b>10</b></div>'
        '<div class="card"><span class="lbl">Title</span><h2>Book 2</h2><span class="lbl">Price</span><b>20</b></div>'
        '<div class="card"><span class="lbl">Title</span><h2>Book 3</h2><span class="lbl">Price</span><b>30</b></div>'
        "</main>"
    )
    with_ad = mutate_html(base, "insert_ad", parent_tag="main", position=1, ad_html='<aside class="ad banner"><p>Buy now</p></aside>')
    plan = compile(
        T.repeated(min_items=2, similarity=0.6).map(
            {"title": T.label(["Title"]).text(), "price": T.label(["Price"]).text().float()}
        ),
        backend="lite",
    )
    out = plan.extract(with_ad)
    assert out == [{"title": "Book 1", "price": 10.0}, {"title": "Book 2", "price": 20.0}, {"title": "Book 3", "price": 30.0}]


def test_scenario_08_add_struck_price():
    base = '<div class="product"><span class="price">$100</span></div>'
    mutated = mutate_html(base, "add_struck_price", class_name="price", struck_value="$100", new_value="$70")
    plan = compile({"price": T.css(".price", adaptive="price", mode="verify", role="price").text().price()}, backend="lite")
    assert plan.extract(base)["price"]["amount"] == 100.0
    assert plan.extract(mutated)["price"]["amount"] == 70.0


def test_scenario_09_swap_tag():
    base = '<div class="box"><span class="total">$88</span></div>'
    mutated = mutate_html(base, "swap_tag", old="span", new="strong")
    plan = compile({"total": T.css("span.total", adaptive="total", mode="verify", role="price").text().price()}, backend="lite")
    assert plan.extract(base)["total"]["amount"] == 88.0
    assert plan.extract(mutated)["total"]["amount"] == 88.0


def test_scenario_10_hash_classes_recovered_by_repeated_and_label():
    base = (
        '<section class="grid">'
        '<div class="item"><span>Title</span><strong class="t">Alpha</strong><span>Price</span><b class="p">12</b></div>'
        '<div class="item"><span>Title</span><strong class="t">Beta</strong><span>Price</span><b class="p">24</b></div>'
        '<div class="item"><span>Title</span><strong class="t">Gamma</strong><span>Price</span><b class="p">36</b></div>'
        "</section>"
    )
    hashed = mutate_html(base, "hash_classes", prefix="css-")
    plan = compile(
        T.repeated(min_items=2).map({"title": T.label(["Title"]).text(), "price": T.label(["Price"]).text().float()}),
        backend="lite",
    )
    assert plan.extract(hashed) == [
        {"title": "Alpha", "price": 12.0},
        {"title": "Beta", "price": 24.0},
        {"title": "Gamma", "price": 36.0},
    ]


def test_scenario_11_optional_missing_vs_required_if():
    contract = DataContract(
        fields={
            "is_discounted": FieldSpec(type="bool", required=True),
            "old_price": FieldSpec(type="decimal", required_if={"is_discounted": True}, min_coverage=0.0),
        }
    )
    ok_rep = evaluate_contract(contract, [{"is_discounted": False, "old_price": None}, {"is_discounted": True, "old_price": 120.0}])
    assert ok_rep.passed is True

    bad_rep = evaluate_contract(contract, [{"is_discounted": True, "old_price": None}])
    assert bad_rep.passed is False
    assert bad_rep.complete_records == 0


def test_scenario_12_locale_and_currency_formats():
    html = (
        '<div class="p1">$1,299.50</div>'
        '<div class="p2">1 299,50 RUB</div>'
        '<div class="p3">1.299,50 €</div>'
    )
    plan = compile(
        {"usd": T.css(".p1").text().price(), "rub": T.css(".p2").text().price(), "eur": T.css(".p3").text().price()},
        backend="lite",
    )
    out = plan.extract(html)
    assert out["usd"]["amount"] == 1299.5 and out["usd"]["currency"] == "USD"
    assert out["rub"]["amount"] == 1299.5 and out["rub"]["currency"] == "RUB"
    assert out["eur"]["amount"] == 1299.5 and out["eur"]["currency"] == "EUR"


def test_scenario_13_mobile_layout_routing(tmp_path: pathlib.Path):
    reg = SchemaRegistry(tmp_path / "registry")
    reg.register("shop.test", "product", to_ir({"price": T.css(".desktop-price").text().float()}), engine="lite")
    reg.register("shop.test", "mobile", to_ir({"price": T.css(".mobile-price").text().float()}), engine="lite")

    desktop_html = '<main class="desktop"><span class="desktop-price">50</span></main>'
    mobile_html = mutate_html('<span class="mobile-price">50</span>', "mobile_layout")

    assert reg.resolve(url="https://shop.test/p/1", html=desktop_html).extract(desktop_html) == {"price": 50.0}
    assert reg.resolve(url="https://shop.test/p/1", html=mobile_html).extract(mobile_html) == {"price": 50.0}


def test_scenario_14_duplicate_cards_vs_product_variants():
    contract = DataContract(
        fields={
            "product_id": FieldSpec(type="string", required=True),
            "color": FieldSpec(type="string", required=True),
            "size": FieldSpec(type="string", required=True),
        },
        unique_key=("product_id", "color", "size"),
    )
    variants = [
        {"product_id": "10", "color": "red", "size": "S"},
        {"product_id": "10", "color": "blue", "size": "M"},
    ]
    assert evaluate_contract(contract, variants).passed is True

    dupes = [
        {"product_id": "10", "color": "red", "size": "S"},
        {"product_id": "10", "color": "red", "size": "S"},
    ]
    rep = evaluate_contract(contract, dupes)
    assert rep.passed is False
    assert rep.duplicate_keys == (("10", "red", "S"),)


def test_scenario_15_16_incomplete_shell_and_auth_wall_protect_fingerprints():
    good = '<div><span class="price">$25</span></div>'
    shell = '<div id="__next"></div>Loading...'
    login = '<form action="/login"><input type="password" name="pw"><button>Sign in</button></form>'

    assert classify_document(shell).kind == "incomplete_shell"
    assert classify_document(shell).allow_fingerprint_update is False
    assert classify_document(login).kind == "auth_wall"
    assert classify_document(login).is_valid_sample is False

    sp = SmartPlan(
        {"price": T.css(".price", adaptive="price").text().float()},
        contract=DataContract(kind="object", fields={"price": FieldSpec(type="decimal", required=True)}),
        protect_fingerprints=True,
    )
    assert sp.extract(good) == {"price": 25.0}
    before_store = sp.plan.export_adaptive_store()

    for bad_page in (shell, login):
        det = sp.extract_detailed(bad_page)
        assert det.data is None
        assert det.errors and "blocked" in det.errors[0]["message"]
        assert sp.plan.export_adaptive_store() == before_store


def test_scenario_17_empty_results_preserve_fingerprints_and_skip_repair():
    good = '<section><article class="card"><span class="name">Pen</span></article></section>'
    empty = '<div class="notice">No results found for your query.</div>'
    assert classify_document(empty).kind == "empty_results"
    assert classify_document(empty).allow_fingerprint_update is False

    plan = compile(T.css("article.card", adaptive="card").map({"name": T.css(".name").text()}), backend="lite")
    assert plan.extract(good) == [{"name": "Pen"}]
    before_store = plan.export_adaptive_store()

    repaired_called = False

    def _repair(_req):
        nonlocal repaired_called
        repaired_called = True
        return {"card": ".notice"}

    res = plan.extract_or_repair(empty, repair=_repair, protect_fingerprints=True)
    assert repaired_called is False
    assert res.repaired is False
    assert res.data == []
    assert plan.export_adaptive_store() == before_store


def test_scenario_18_jsonld_vs_dom_price_conflict_detected():
    html = (
        '<script type="application/ld+json">{"@type": "Product", "offers": {"price": 99.0}}</script>'
        '<span class="dom-price">$49.00</span>'
    )
    plan = compile(
        {
            "jsonld_price": T.json_ld("Product").first().key("offers").key("price").float(),
            "dom_price": T.css(".dom-price").text().price().key("amount"),
        },
        backend="lite",
    )
    contract = DataContract(
        kind="object",
        fields={"jsonld_price": FieldSpec(type="decimal", required=True), "dom_price": FieldSpec(type="decimal", required=True)},
        constraints=["jsonld_price == dom_price"],
    )
    rep = evaluate_contract(contract, plan.extract(html))
    assert rep.passed is False
    assert any("constraint" in r for r in rep.reasons)
    assert any("failed constraint" in it["reason"] for it in rep.field_issues)


def test_scenario_19_compare_schemas_catches_prompt_regression():
    corpus = [
        '<article class="c"><h2 class="t">A</h2><span class="p">10</span></article>'
        '<article class="c"><h2 class="t">B</h2><span class="p">20</span></article>'
    ]
    good_ir = to_ir(T.css("article.c").map({"t": T.css(".t").text(), "p": T.css(".p").text().float()}))
    worse_ir = to_ir(T.css("article.c").map({"t": T.css(".t").text(), "p": T.css(".missing").text().float()}))
    cmp_res = compare_schemas(good_ir, worse_ir, corpus, backend="lite")
    assert cmp_res["regressed"] is True
    assert cmp_res["reasons"]


def test_scenario_20_broken_llm_repair_rejected_before_saving(tmp_path: pathlib.Path):
    store = tmp_path / "adaptive.json"
    good = '<div class="product"><span class="sku">12345</span><strong class="old-p">49.90</strong></div>'
    broken = '<div class="product"><span class="sku">12345</span><em class="new-p">49.90</em></div>'
    holdout = '<div class="product"><span class="sku">99999</span><em class="new-p">75.00</em></div>'

    plan = compile(
        {"sku": T.css(".sku").text().int(), "price": T.css(".old-p", adaptive="price", threshold=0.99).text().float()},
        backend="lite",
        adaptive_store=store,
    )
    assert plan.extract(good) == {"sku": 12345, "price": 49.9}
    initial_store_bytes = store.read_text(encoding="utf-8")

    # LLM mistakenly suggests `.product span` which matches SKU `12345` instead of actual price `49.90` / `75.00`
    contract = DataContract(
        kind="object",
        fields={"sku": FieldSpec(type="int", required=True), "price": FieldSpec(type="decimal", required=True, minimum=1.0, maximum=1000.0)},
        constraints=["price != sku"],
    )
    res = plan.extract_or_repair(
        broken,
        repair=lambda _req: {"price": ".product span"},
        contract=contract,
        validation_samples=[holdout],
    )
    assert res.repaired is False
    assert res.plan is plan
    assert store.read_text(encoding="utf-8") == initial_store_bytes
    assert any("repair rejected" in e["message"] for e in res.errors)

    # Holdout + contract pass when LLM returns the true price selector `.new-p`
    res_ok = plan.extract_or_repair(
        broken,
        repair=lambda _req: {"price": ".new-p"},
        contract=contract,
        validation_samples=[holdout],
    )
    assert res_ok.repaired is True
    assert res_ok.data == {"sku": 12345, "price": 49.9}


def test_scenario_21_22_contract_coverage_and_disjoint_records():
    # Scenario 21: 1/100 price rejected at min_coverage=0.95
    one_of_100 = [{"name": f"N{i}", "price": 10.0 if i == 0 else None} for i in range(100)]
    c21 = DataContract(
        fields={"name": FieldSpec(type="string", min_coverage=0.95), "price": FieldSpec(type="decimal", min_coverage=0.95)},
    )
    r21 = evaluate_contract(c21, one_of_100)
    assert r21.passed is False
    assert r21.coverage_by_field == {"name": 1.0, "price": 0.01}

    # Scenario 22: Disjoint population (50 name-only + 50 price-only -> average 0.5, complete_record_ratio == 0.0)
    disjoint = [{"name": f"N{i}", "price": None} for i in range(50)] + [{"name": None, "price": 10.0} for _ in range(50)]
    c22 = DataContract(
        fields={"name": FieldSpec(type="string", required=True), "price": FieldSpec(type="decimal", required=True)},
        min_complete_ratio=0.95,
    )
    r22 = evaluate_contract(c22, disjoint)
    assert r22.passed is False
    assert r22.complete_record_ratio == 0.0

    # Also rejected in Crawl4AI validator
    html = (
        "".join(f'<article class="c"><span class="n">N{i}</span></article>' for i in range(50))
        + "".join('<article class="c"><span class="p">10</span></article>' for _ in range(50))
    )
    ir = to_ir(T.css("article.c").map({"name": T.css(".n").text(), "price": T.css(".p").text()}))
    vrep = _validate_ir_for_crawl4ai(ir, html, expected_fields=["name", "price"], min_field_coverage=0.5, min_complete_ratio=0.95)
    assert vrep["complete_record_ratio"] == 0.0
    assert vrep["accepted"] is False


def test_scenario_23_on_error_skip_drops_surfaced_in_contract():
    html = (
        '<article class="c"><span class="p">10</span></article>'
        '<article class="c"><span class="p">N/A</span></article>'
    )
    plan = compile(T.css("article.c").map({"price": T.css(".p").text().float().required()}, on_error="skip"), backend="lite")
    det = plan.extract_detailed(html)
    contract = DataContract(fields={"price": FieldSpec(type="decimal", required=True)}, min_records=1)
    rep = evaluate_contract(contract, det)
    assert rep.skipped_records == 1
    assert rep.detection_completeness == "measured"
    assert rep.silent_error_rate == 0.0
    assert rep.skip_reasons


def test_scenario_24_concurrent_patch_crawl4ai_prompt_isolation(monkeypatch: pytest.MonkeyPatch):
    class FakeStrat:
        _prompt = "ORIG_CONST"
        PROMPT = "ORIG_PROMPT"

        def _build_schema_prompt(self, html: str, query=None):
            return f"ORIG:{self._prompt}:{html}"

        def _validate_schema(self, schema):
            return False

    orig_build = FakeStrat._build_schema_prompt
    orig_validate = FakeStrat._validate_schema

    fake_mod = types.ModuleType("crawl4ai.extraction_strategy")
    fake_mod.JsonCssExtractionStrategy = FakeStrat  # type: ignore[attr-defined]
    fake_pkg = types.ModuleType("crawl4ai")
    monkeypatch.setitem(sys.modules, "crawl4ai", fake_pkg)
    monkeypatch.setitem(sys.modules, "crawl4ai.extraction_strategy", fake_mod)

    observed: dict[str, tuple[str, str]] = {}

    async def worker(name: str, output_mode: str, delay_a: float, delay_b: float) -> None:
        with patch_crawl4ai_prompt(
            FakeStrat,
            output=output_mode,  # type: ignore[arg-type]
        ):
            p1 = FakeStrat()._build_schema_prompt("<b>doc1</b>")
            await asyncio.sleep(delay_a)
            p2 = FakeStrat()._build_schema_prompt("<b>doc2</b>")
            await asyncio.sleep(delay_b)
            observed[name] = (p1, p2)

    async def main_coro() -> None:
        # Interleave start and exit order deliberately (B exits after A)
        await asyncio.gather(worker("A", "ir", 0.03, 0.01), worker("B", "crawl4ai", 0.01, 0.04))

    asyncio.run(main_coro())
    assert '"pipe"' in observed["A"][0] and '"pipe"' in observed["A"][1]
    assert "baseSelector" in observed["B"][0] and "baseSelector" in observed["B"][1]
    assert "baseSelector" not in observed["A"][1]
    assert FakeStrat._prompt == "ORIG_CONST"
    assert FakeStrat._build_schema_prompt is orig_build
    assert FakeStrat._validate_schema is orig_validate
    assert FakeStrat()._build_schema_prompt("h") == "ORIG:ORIG_CONST:h"

    # Also verify cross-thread isolation when multiple workers run concurrently
    results_thread: list[tuple[int, str]] = []

    def thread_worker(idx: int) -> None:
        mode = "ir" if idx % 2 == 0 else "crawl4ai"
        with Crawl4AIPromptPatch(FakeStrat, output=mode):  # type: ignore[arg-type]
            results_thread.append((idx, FakeStrat()._build_schema_prompt("<b>x</b>")))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(thread_worker, range(8)))
    assert len(results_thread) == 8
    for idx, txt in results_thread:
        if idx % 2 == 0:
            assert '"pipe"' in txt
        else:
            assert "baseSelector" in txt
    assert FakeStrat._build_schema_prompt is orig_build
    assert FakeStrat._prompt == "ORIG_CONST"


def test_scenario_25_schema_registry_atomic_rollback_and_crash_safety(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch):
    reg = SchemaRegistry(tmp_path / "reg")
    ir_v1 = to_ir({"price": T.css(".v1").text().float()})
    ir_v2 = to_ir({"price": T.css(".v2").text().float()})
    m1 = reg.register("ex.test", "product", ir_v1, adaptive_state='{"v":1}', contract_version=1)
    assert m1.schema_version == 1

    # Simulate OS crash mid-os.replace on v2 write
    def fail_replace(_src, _dst):
        raise OSError("simulated disk failure")

    with pytest.raises(OSError):
        monkeypatch.setattr(os, "replace", fail_replace)
        reg.register("ex.test", "product", ir_v2, adaptive_state='{"v":2}')
    monkeypatch.undo()

    active_after_crash = reg.get_active("ex.test", "product")
    assert active_after_crash is not None
    assert active_after_crash.schema_version == 1
    assert active_after_crash.adaptive_state == '{"v":1}'
    leftover_tmps = [p for p in (tmp_path / "reg").glob("*.tmp.*")]
    assert leftover_tmps == []

    # Valid v2 + rollback back to v1
    m2 = reg.register("ex.test", "product", ir_v2, adaptive_state='{"v":2}')
    assert m2.schema_version == 2
    rolled = reg.rollback("ex.test", "product")
    assert rolled.schema_version == 1
    assert rolled.adaptive_state == '{"v":1}'


def test_scenario_26_crawl4ai_validator_without_native_core(monkeypatch: pytest.MonkeyPatch):
    ir = to_ir({"name": T.css("h1").text()})
    monkeypatch.setattr(migrate_mod, "_core", None)
    rep = _validate_ir_for_crawl4ai(ir, "<h1>Hello</h1>", expected_fields=["name"])
    assert rep["schema_valid"] is True
    assert rep["execution_verified"] is False
    assert rep["accepted"] is False
    assert any("native module unavailable" in r for r in rep["reasons"])


# ---------------------------------------------------------------------------
# Extra checks: generate_schema holdout, DriftDetector, and ROBUST_EXTRACTION_RULES
# ---------------------------------------------------------------------------


def test_generate_schema_holdout_and_drift_detector():
    train = '<main><article class="card"><h2 class="t">Book</h2><span class="p">$12</span></article></main>'
    holdout = '<main><article class="card"><h2 class="t">Other</h2></article></main>'  # missing .p!
    good_holdout = '<main><article class="card"><h2 class="t">Other</h2><span class="p">$18</span></article></main>'

    ir_bad = to_ir(T.css("article.card").map({"title": T.css(".t").text(), "price": T.css(".p").text()}))
    calls = 0

    def fake_llm(_prompt: str, _fb: str | None, _attempt: int) -> dict:
        nonlocal calls
        calls += 1
        return ir_bad

    res_fail = generate_schema(
        [train],
        generate_fn=fake_llm,
        validation_samples=[holdout],
        expected_fields=["title", "price"],
        max_attempts=2,
        backend="lite",
    )
    assert res_fail.accepted is False
    assert calls == 2

    res_ok = generate_schema(
        [train],
        generate_fn=lambda _p, _fb, _a: ir_bad,
        validation_samples=[good_holdout],
        expected_fields=["title", "price"],
        backend="lite",
    )
    assert res_ok.accepted is True

    dd = DriftDetector()
    dd.observe([{"title": "A", "price": 10.0}, {"title": "B", "price": 20.0}])
    dr = dd.check([{"title": "A", "price": None}])
    assert dr.drifted is True
    assert any("price" in r for r in dr.reasons)

    multi_prompt = build_crawl4ai_schema_prompt(train, samples=[good_holdout], output="ir")
    assert "HTML sample 1" in multi_prompt and "HTML sample 2" in multi_prompt
    assert "ROBUST EXTRACTION RULES" in ROBUST_EXTRACTION_RULES and "html sample" in ROBUST_EXTRACTION_RULES.lower()


# ---------------------------------------------------------------------------
# Audit Follow-up Regressions: P0-01, P0-02, P0-03, P1-01, P1-02, P1-03
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("engine", ["lite", "scraper"])
@pytest.mark.parametrize("mode", ["verify", "sampled", "strict"])
def test_audit_p0_01_compact_struck_container_and_ambiguity(engine: str, mode: str):
    init_html = '<article><span class="price">100</span></article>'
    compact_struck = '<article><span class="price"><del>100</del><strong>70</strong></span></article>'
    loose_struck = '<article><span class="price"><del>100</del>70</span></article>'
    ambiguous = '<article><span class="price"><strong>70</strong><strong>80</strong></span></article>'

    kw: dict = {"adaptive": "price", "mode": mode, "role": "price"}
    if mode == "sampled":
        kw["sample_rate"] = 1

    # Compact container without spaces: <del>100</del><strong>70</strong> -> 70.0 (never 10070)
    plan1 = compile({"price": T.css(".price", **kw).text().float()}, backend=engine)
    assert plan1.extract(init_html) == {"price": 100.0}
    det1 = plan1.extract_detailed(compact_struck)
    assert det1.data == {"price": 70.0}
    assert det1.errors == []
    assert det1.misses == []

    # Direct text node next to <del>: <del>100</del>70 -> 70.0
    plan2 = compile({"price": T.css(".price", **kw).text().float()}, backend=engine)
    assert plan2.extract(init_html) == {"price": 100.0}
    det2 = plan2.extract_detailed(loose_struck)
    assert det2.data == {"price": 70.0}
    assert det2.misses == []

    # Two competing non-struck numeric prices inside container -> ambiguous miss in verify/strict
    if mode in ("verify", "strict"):
        plan3 = compile({"price": T.css(".price", **kw).text().float()}, backend=engine)
        assert plan3.extract(init_html) == {"price": 100.0}
        det3 = plan3.extract_detailed(ambiguous)
        assert det3.data == {"price": None}
        assert any(m.get("key") == "price" for m in det3.misses)


def test_audit_p0_01_legacy_missing_mode_unchanged():
    init_html = '<article><span class="price">100</span></article>'
    compact_struck = '<article><span class="price"><del>100</del><strong>70</strong></span></article>'
    plan = compile({"price": T.css(".price", adaptive="price").text().float()}, backend="lite")
    assert plan.extract(init_html) == {"price": 100.0}
    assert plan.extract(compact_struck) == {"price": 10070.0}


def test_audit_p0_02_smartplan_and_plan_never_return_rejected_repair_data():
    init_html = '<article><span class="sku">12345</span><strong class="old-p">50</strong></article>'
    broken_html = '<article><span class="sku">12345</span><em class="new-p">70</em></article>'
    contract = DataContract(
        kind="object",
        fields={"price": FieldSpec(type="decimal", required=True, maximum=1000.0)},
    )

    # SmartPlan default on_violation="null" returns None and errors when repair proposes .sku (12345)
    sp = SmartPlan(
        {"price": T.css(".old-p", adaptive="price", threshold=0.99).text().float()},
        contract=contract,
        repair=lambda _req: {"price": ".sku"},
    )
    assert sp.extract(init_html) == {"price": 50.0}
    det = sp.extract_detailed(broken_html)
    assert det.data is None
    assert any("repair rejected" in e["message"] for e in det.errors)
    assert sp.extract(broken_html) is None

    # Direct Plan.extract_or_repair with on_reject="null" vs default on_reject="pre_repair" never leaks 12345.0
    p = compile({"price": T.css(".old-p", adaptive="price", threshold=0.99).text().float()}, backend="lite")
    assert p.extract(init_html) == {"price": 50.0}
    rr_null = p.extract_or_repair(broken_html, repair=lambda _req: {"price": ".sku"}, contract=contract, on_reject="null")
    assert rr_null.repaired is False
    assert rr_null.data is None
    rr_pre = p.extract_or_repair(broken_html, repair=lambda _req: {"price": ".sku"}, contract=contract)
    assert rr_pre.repaired is False
    assert rr_pre.data == {"price": None}

    # Strict raise policy raises ContractViolationError
    sp_raise = SmartPlan(
        {"price": T.css(".old-p", adaptive="price", threshold=0.99).text().float()},
        contract=contract,
        repair=lambda _req: {"price": ".sku"},
        on_violation="raise",
    )
    assert sp_raise.extract(init_html) == {"price": 50.0}
    with pytest.raises(ContractViolationError):
        sp_raise.extract(broken_html)


def test_audit_p0_03_smartplan_enforces_contract_without_repair():
    contract = DataContract(
        kind="object",
        fields={"price": FieldSpec(type="decimal", required=True, maximum=1000.0)},
    )
    html = '<article><span class="p">12345</span></article>'

    sp = SmartPlan({"price": T.css(".p").text().float()}, contract=contract)
    det = sp.extract_detailed(html)
    assert det.data is None
    assert any("contract violation" in e["message"] for e in det.errors)
    assert sp.extract(html) is None

    sp_raise = SmartPlan({"price": T.css(".p").text().float()}, contract=contract, on_violation="raise")
    with pytest.raises(ContractViolationError) as exc_info:
        sp_raise.extract_detailed(html)
    assert exc_info.value.report is not None and exc_info.value.report.passed is False

    sp_keep = SmartPlan({"price": T.css(".p").text().float()}, contract=contract, on_violation="keep")
    det_keep = sp_keep.extract_detailed(html)
    assert det_keep.data == {"price": 12345.0}
    assert any("contract violation" in e["message"] for e in det_keep.errors)


def test_audit_p1_01_validator_without_expected_fields_and_strict_patch():
    cards = []
    for idx in range(100):
        p = '<span class="price">$100</span>' if idx == 0 else ""
        cards.append(f'<article class="card"><h2 class="name">Item {idx}</h2>{p}</article>')
    html = "<main>" + "".join(cards) + "</main>"
    ir = to_ir(T.css("article.card").map({"name": T.css(".name").text(), "price": T.css(".price").text()}))

    # Even with expected_fields=None, 1/100 coverage must be rejected
    rep = _validate_ir_for_crawl4ai(ir, html, expected_fields=None, backend="lite")
    assert rep["accepted"] is False
    assert rep["success"] is False
    assert rep["coverage_by_field"] == {"name": 1.0, "price": 0.01}

    # generate_schema also rejects 1/100 without expected_fields
    gen_res = generate_schema([html], generate_fn=lambda _p, _f, _a: ir, max_attempts=1, backend="lite")
    assert gen_res.accepted is False

    # Patched strategy with generate_schema/agenerate_schema must reject exhausted failed schema
    class MockCrawl4AIStrategy:
        @staticmethod
        def _build_schema_prompt(html: str, schema_type: str = "CSS", query=None, target_json_example=None):
            return "orig"

        @staticmethod
        def _validate_schema(schema, html_content: str, schema_type: str = "CSS", expected_fields=None):
            return {"success": False}

        @staticmethod
        def generate_schema(html: str = "", schema_type: str = "CSS", validate: bool = True, **kwargs):
            vr = MockCrawl4AIStrategy._validate_schema(ir, html, schema_type)
            if validate and vr["success"]:
                return ir
            return ir  # simulates Crawl4AI returning last schema on exhausted attempts

    with patch_crawl4ai_prompt(MockCrawl4AIStrategy, output="ir", strict_validation=True):
        with pytest.raises(MigrationError, match="failed validation"):
            MockCrawl4AIStrategy.generate_schema(html=html, validate=True)

    # Holdout multi-doc check: doc 1 passes, doc 2 fails -> must fail across all docs
    doc_ok = '<article class="card"><h2 class="name">A</h2><span class="price">$10</span></article>'
    doc_miss = '<article class="card"><h2 class="name">B</h2></article>'
    with patch_crawl4ai_prompt(MockCrawl4AIStrategy, output="ir", strict_validation=True, validation_htmls=[doc_miss]):
        vr_multi = MockCrawl4AIStrategy._validate_schema(ir, doc_ok, "CSS")
        assert vr_multi["success"] is False and vr_multi["accepted"] is False
        with pytest.raises(MigrationError):
            MockCrawl4AIStrategy.generate_schema(html=doc_ok, validate=True)


def test_audit_p1_01_real_crawl4ai_0_9_6_compat_subprocess():
    compat_py = pathlib.Path(__file__).resolve().parents[1] / ".migration" / "crawl4ai-compat" / "Scripts" / "python.exe"
    if not compat_py.is_file():
        pytest.skip(".migration/crawl4ai-compat environment not installed")

    oxide_python = str(pathlib.Path(__file__).resolve().parents[1] / "python")
    code = f"""
import json, sys, types
sys.path.insert(0, {oxide_python!r})
import crawl4ai.extraction_strategy as es
import crawl4ai.prompts as pr
import crawl4ai.utils as cu
from crawl4ai import LLMConfig
from oxide_parse import T, to_ir
from oxide_parse.migrate import MigrationError, patch_crawl4ai_prompt

bad_ir = to_ir(T.css("article.card").map({{"name": T.css(".name").text(), "price": T.css(".price").text()}}))
cards = ['<article class="card"><h2 class="name">Item 0</h2><span class="price">$100</span></article>']
cards += [f'<article class="card"><h2 class="name">Item {{i}}</h2></article>' for i in range(1, 100)]
html_100 = "<main>" + "".join(cards) + "</main>"

calls = 0
async def fake_llm(**kwargs):
    global calls
    calls += 1
    return types.SimpleNamespace(
        usage=types.SimpleNamespace(completion_tokens=1, prompt_tokens=1, total_tokens=2),
        choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=json.dumps(bad_ir)))],
    )

orig_llm = cu.aperform_completion_with_backoff
cu.aperform_completion_with_backoff = fake_llm
try:
    with patch_crawl4ai_prompt(output="ir", strict_validation=True):
        try:
            es.JsonElementExtractionStrategy.generate_schema(
                html=html_100,
                schema_type="CSS",
                target_json_example=json.dumps({{"name": "Item 0", "price": "$100"}}),
                llm_config=LLMConfig(provider="openai/gpt-4o-mini", api_token="test-token"),
                validate=True,
                max_refinements=1,
            )
            raise AssertionError("Expected MigrationError")
        except MigrationError as exc:
            assert "0.01" in str(exc) or "0.95" in str(exc), str(exc)
    assert calls == 2, f"expected 2 calls, got {{calls}}"
finally:
    cu.aperform_completion_with_backoff = orig_llm
print("REAL_CRAWL4AI_REJECT_OK")
"""
    proc = subprocess.run([str(compat_py), "-c", code], capture_output=True, text=True, timeout=60, encoding="utf-8")
    assert proc.returncode == 0, proc.stderr or proc.stdout
    assert "REAL_CRAWL4AI_REJECT_OK" in proc.stdout


def test_audit_p1_02_optional_contract_fields_remain_optional_during_generation():
    contract = DataContract(
        kind="list",
        fields={
            "name": FieldSpec(type="string", required=True),
            "price": FieldSpec(type="decimal", required=True),
            "old_price": FieldSpec(type="string", required=False),
        },
    )
    html = '<article class="item"><h2>Phone</h2><span class="price">70</span></article>'
    ir = to_ir(
        T.css("article.item").map(
            {
                "name": T.css("h2").text(),
                "price": T.css(".price").text().float(),
                "old_price": T.css(".old").text(),
            }
        )
    )
    plan_res = Plan.from_ir(ir, backend="lite").extract_detailed(html)
    assert evaluate_contract(contract, plan_res).passed is True

    gen = generate_schema([html], generate_fn=lambda _p, _f, _a: ir, contract=contract, backend="lite")
    assert gen.accepted is True


def test_audit_p1_03_schema_registry_validates_initial_version_with_contract(tmp_path: pathlib.Path):
    reg = SchemaRegistry(tmp_path / "reg")
    contract = DataContract(
        kind="object",
        fields={"price": FieldSpec(type="decimal", required=True, maximum=1000.0)},
    )
    corpus = ['<article><span class="sku">12345</span><span class="price">70</span></article>']
    bad_ir = to_ir({"price": T.css(".sku").text().float()})
    good_ir = to_ir({"price": T.css(".price").text().float()})

    with pytest.raises(ValueError, match="failed contract"):
        reg.register("shop.test", "product", bad_ir, contract=contract, corpus=corpus, engine="lite")
    assert reg.get_active("shop.test", "product") is None

    meta = reg.register("shop.test", "product", good_ir, contract=contract, corpus=corpus, engine="lite")
    assert meta.schema_version == 1
    assert reg.get_active("shop.test", "product") is not None


# ---------------------------------------------------------------------------
# Audit Round 2 Regressions: P0-04, P0-05, P1-04, P1-05, and Multi-Number Price
# ---------------------------------------------------------------------------


def test_audit_p0_04_follow_single_fetch_and_contract_no_bypass():
    dc = DataContract(
        kind="object",
        fields={"price": FieldSpec(type="decimal", required=True, maximum=1000.0)},
    )
    html = '<article><a href="https://ex.test/item">Item</a></article>'
    plan = compile({"price": follow(T.css("a").attr("href"), T.css("b").text().float())}, backend="lite")

    # 1. Valid first fetch returns 70.0 without ever invoking fetch a second time (even if response 2 would be 12345)
    responses_ok = iter(["<b>70</b>", "<b>12345</b>"])
    calls_ok: list[str] = []

    def fetch_ok(**kwargs):
        calls_ok.append(kwargs["url"])
        return next(responses_ok)

    res1 = plan.extract_or_repair(html, fetch=fetch_ok, contract=dc, on_reject="null", repair=lambda _r: {})
    assert calls_ok == ["https://ex.test/item"]
    assert res1.data == {"price": 70.0}
    assert res1.repaired is False
    assert res1.errors == []

    # 2. Violating fetch returns None + error and fetches once
    calls_bad: list[str] = []

    def fetch_bad(**kwargs):
        calls_bad.append(kwargs["url"])
        return "<b>12345</b>"

    res2 = plan.extract_or_repair(html, fetch=fetch_bad, contract=dc, on_reject="null", repair=lambda _r: {})
    assert calls_bad == ["https://ex.test/item"]
    assert res2.data is None
    assert any("contract violation" in e["message"] for e in res2.errors)

    # 3. Repair candidate reusing memoized follow sub-request fetches it only once across pre-run, repair, and verify
    good_link_html = '<article><a class="old-link" href="https://ex.test/item">Item</a></article>'
    new_link_html = '<article><a class="new-link" href="https://ex.test/item">Item</a></article>'
    p_link = compile(
        {"price": follow(T.css("a.old-link", adaptive="link", threshold=0.99).attr("href"), T.css("b").text().float())},
        backend="lite",
    )
    assert p_link.extract(good_link_html, fetch=lambda **_: "<b>50</b>") == {"price": 50.0}
    calls_rep: list[str] = []

    def fetch_rep(**kwargs):
        calls_rep.append(kwargs["url"])
        return "<b>75</b>"

    rr = p_link.extract_or_repair(
        new_link_html,
        fetch=fetch_rep,
        contract=dc,
        on_reject="null",
        repair=lambda _r: {"link": "a.new-link"},
    )
    assert rr.repaired is True
    assert rr.data == {"price": 75.0}
    assert calls_rep == ["https://ex.test/item"]


@pytest.mark.parametrize("engine", ["lite", "scraper"])
def test_audit_p0_05_field_order_independence_and_multi_number_text(engine: str):
    init_html = '<article><span class="price">100</span></article>'
    compact = '<article><span class="price"><del>100</del>70</span></article>'
    multi_text = '<article><span class="price"><del>100</del>70 / 80</span></article>'
    locale_single = '<article><span class="price"><del>2 000,00 ₽</del><strong>1 299,50 ₽</strong></span></article>'

    raw = T.css(".price").text()
    price = T.css(".price", adaptive="price", mode="strict", role="price").text().float()

    p_only_raw = compile({"raw": raw}, backend=engine)
    p_raw_first = compile({"raw": raw, "price": price}, backend=engine)
    p_price_first = compile({"price": price, "raw": raw}, backend=engine)

    for p in (p_raw_first, p_price_first):
        assert p.extract(init_html)["price"] == 100.0
        out = p.extract(compact)
        assert out["raw"] == "10070"
        assert out["price"] == 70.0
    assert p_only_raw.extract(compact) == {"raw": "10070"}

    # Ambiguous multiple numbers in a single loose text node must emit miss -> None
    p_amb = compile({"price": price}, backend=engine)
    assert p_amb.extract(init_html) == {"price": 100.0}
    det_amb = p_amb.extract_detailed(multi_text)
    assert det_amb.data == {"price": None}
    assert any(m.get("key") == "price" for m in det_amb.misses)

    # Space-grouped thousands locale price like "1 299,50 ₽" must remain valid single price
    p_loc = compile(
        {"price": T.css(".price", adaptive="price", mode="strict", role="price").text().price().key("amount")},
        backend=engine,
    )
    assert p_loc.extract(init_html) == {"price": 100.0}
    assert p_loc.extract(locale_single) == {"price": 1299.5}


def test_audit_p1_04_smartplan_single_fetch_and_fingerprint_promotion():
    dc = DataContract(
        kind="object",
        fields={"price": FieldSpec(type="decimal", required=True, maximum=1000.0)},
    )
    html = '<article><span class="tag" data-x="1">t</span><a href="https://ex.test/item">Item</a></article>'
    sp = SmartPlan(
        {
            "tag": T.css(".tag", adaptive="tag").text(),
            "price": follow(T.css("a").attr("href"), T.css("b").text().float()),
        },
        contract=dc,
    )
    calls: list[str] = []

    def fetch(**kwargs):
        calls.append(kwargs["url"])
        return "<b>70</b>"

    det = sp.extract_detailed(html, fetch=fetch)
    assert det.data == {"tag": "t", "price": 70.0}
    assert calls == ["https://ex.test/item"]
    # Learned fingerprint must have been promoted to sp.plan on valid extraction
    assert '"tag"' in sp.plan.export_adaptive_store()

    # Contract-violating extraction fetches once and does NOT pollute adaptive store
    sp2 = SmartPlan(
        {
            "tag": T.css(".tag", adaptive="tag").text(),
            "price": follow(T.css("a").attr("href"), T.css("b").text().float()),
        },
        contract=dc,
    )
    calls2: list[str] = []

    def fetch_bad(**kwargs):
        calls2.append(kwargs["url"])
        return "<b>9999</b>"

    det_bad = sp2.extract_detailed(html, fetch=fetch_bad)
    assert det_bad.data is None
    assert calls2 == ["https://ex.test/item"]
    assert '"tag"' not in sp2.plan.export_adaptive_store()


def test_audit_p1_05_required_if_in_generate_schema():
    contract = DataContract(
        kind="list",
        fields={
            "name": FieldSpec(type="string", required=True),
            "status": FieldSpec(type="string", required=True),
            "price": FieldSpec(type="string", required=False, required_if={"status": "available"}),
        },
    )
    ir = to_ir(
        T.css("article.item").map(
            {
                "name": T.css("h2").text(),
                "status": T.css("b").text(),
                "price": T.css(".price").text(),
            }
        )
    )

    sold_html = '<article class="item"><h2>Phone</h2><b>sold</b></article>'
    avail_no_price_html = '<article class="item"><h2>Phone</h2><b>available</b></article>'
    mixed_html = (
        '<article class="item"><h2>Phone A</h2><b>sold</b></article>'
        '<article class="item"><h2>Phone B</h2><b>available</b><span class="price">$500</span></article>'
    )

    assert evaluate_contract(contract, Plan.from_ir(ir, "lite").extract_detailed(sold_html)).passed is True
    gen_sold = generate_schema([sold_html], generate_fn=lambda _p, _f, _a: ir, contract=contract, backend="lite")
    assert gen_sold.accepted is True

    gen_bad = generate_schema([avail_no_price_html], generate_fn=lambda _p, _f, _a: ir, contract=contract, max_attempts=1, backend="lite")
    assert gen_bad.accepted is False

    gen_mixed = generate_schema([mixed_html], generate_fn=lambda _p, _f, _a: ir, contract=contract, backend="lite")
    assert gen_mixed.accepted is True


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_audit_p0_06_fetch_replay_preserves_independent_requests(method):
    f = follow(
        request={"url": "https://ex.test/item", "method": method},
        schema=T.css("b").text().int(),
    )
    dc = DataContract(
        kind="object",
        fields={
            "a": FieldSpec(type="int", required=True),
            "b": FieldSpec(type="int", required=True),
        },
    )

    # 1. Baseline Plan.extract executes both follow fields.
    plan = compile({"a": f, "b": f}, backend="lite")
    calls_plain = []

    def fetch_plain(**kwargs):
        calls_plain.append(kwargs)
        return f"<b>{len(calls_plain)}</b>"

    assert plan.extract('<article><a href="https://ex.test/item">x</a></article>', fetch=fetch_plain) == {
        "a": 1,
        "b": 2,
    }
    assert len(calls_plain) == 2

    # 2. Plan.extract_or_repair with DataContract preserves both responses by default (dedup_fetch=False).
    calls_rep = []

    def fetch_rep(**kwargs):
        calls_rep.append(kwargs)
        return f"<b>{len(calls_rep)}</b>"

    rr = plan.extract_or_repair(
        '<article><a href="https://ex.test/item">x</a></article>',
        fetch=fetch_rep,
        contract=dc,
        repair=lambda _: {},
    )
    assert rr.data == {"a": 1, "b": 2}
    assert len(calls_rep) == 2

    # 3. SmartPlan with DataContract preserves both independent requests as well.
    sp = SmartPlan({"a": f, "b": f}, backend="lite", contract=dc, repair=lambda _: {})
    calls_sp = []

    def fetch_sp(**kwargs):
        calls_sp.append(kwargs)
        return f"<b>{len(calls_sp)}</b>"

    det_sp = sp.extract_detailed('<article><a href="https://ex.test/item">x</a></article>', fetch=fetch_sp)
    assert det_sp.data == {"a": 1, "b": 2}
    assert len(calls_sp) == 2

    # 4. During actual repair + isolated verification, the 2 recorded responses replay without extra calls.
    dc_repair = DataContract(
        kind="object",
        fields={
            "a": FieldSpec(type="int", required=True),
            "b": FieldSpec(type="int", required=True),
            "tag": FieldSpec(type="string", required=True),
        },
    )
    plan_fix = compile(
        {"a": f, "b": f, "tag": T.css(".missing", adaptive="tag", threshold=0.99).text()},
        backend="lite",
    )
    plan_fix.extract('<div class="missing">seed</div><b>1</b>', fetch=lambda **_: "<b>0</b>")
    calls_fix = []

    def fetch_fix(**kwargs):
        calls_fix.append(kwargs)
        return f"<b>{len(calls_fix)}</b>"

    res_fix = plan_fix.extract_or_repair(
        '<span class="new">fixed</span>',
        fetch=fetch_fix,
        contract=dc_repair,
        repair=lambda req: {req["key"]: ".new"},
    )
    assert res_fix.repaired is True
    assert res_fix.data == {"a": 1, "b": 2, "tag": "fixed"}
    assert len(calls_fix) == 2

    # 5. Explicit opt-in dedup_fetch=True still merges identical requests.
    calls_dedup = []

    def fetch_dedup(**kwargs):
        calls_dedup.append(kwargs)
        return f"<b>{len(calls_dedup)}</b>"

    rr_dedup = plan.extract_or_repair(
        '<article><a href="https://ex.test/item">x</a></article>',
        fetch=fetch_dedup,
        contract=dc,
        repair=lambda _: {},
        dedup_fetch=True,
    )
    assert rr_dedup.data == {"a": 1, "b": 1}
    assert len(calls_dedup) == 1

    calls_sp_dedup = []

    def fetch_sp_dedup(**kwargs):
        calls_sp_dedup.append(kwargs)
        return f"<b>{len(calls_sp_dedup)}</b>"

    sp_dedup = SmartPlan({"a": f, "b": f}, backend="lite", contract=dc, dedup_fetch=True)
    assert sp_dedup.extract('<article><a href="https://ex.test/item">x</a></article>', fetch=fetch_sp_dedup) == {
        "a": 1,
        "b": 1,
    }
    assert len(calls_sp_dedup) == 1


@pytest.mark.parametrize("backend", ["lite", "scraper"])
def test_audit_p1_06_sampled_rotates_and_escalates_across_plan_and_smartplan(backend):
    import json

    schema = T.css("article").map(
        {"price": T.css(".price", adaptive="price", mode="sampled", sample_rate=2, role="price").text().float()}
    )
    baseline = '<article><span class="price">100</span></article><article><span class="price">100</span></article>'
    both_changed = (
        '<article><del class="price">100</del><strong class="now">70</strong></article>'
        '<article><del class="price">100</del><strong class="now">70</strong></article>'
    )
    second_only = (
        '<article><span class="price">100</span></article>'
        '<article><del class="price">100</del><strong class="now">70</strong></article>'
    )
    clean_one = '<article><span class="price">100</span></article>'

    # 1. Plain Plan: 3 consecutive degraded extractions always yield [70, 70] on both engines.
    plan = compile(schema, backend=backend)
    assert plan.extract(baseline) == [{"price": 100.0}, {"price": 100.0}]
    for run in range(3):
        assert plan.extract(both_changed) == [{"price": 70.0}, {"price": 70.0}], f"{backend} run {run}"

    # 2. SmartPlan with DataContract & isolated copies preserves phase rotation and escalation.
    dc = DataContract(kind="list", fields={"price": FieldSpec(type="decimal", required=True, maximum=100)})
    sp = SmartPlan(schema, backend=backend, contract=dc, protect_fingerprints=True)
    assert sp.extract(baseline) == [{"price": 100.0}, {"price": 100.0}]
    for run in range(3):
        assert sp.extract(both_changed) == [{"price": 70.0}, {"price": 70.0}], f"{backend} smart run {run}"

    # 3. Single card index 1 changed: SmartPlan phase rotation across isolated calls catches card index 1.
    sp_single = SmartPlan(schema, backend=backend, contract=dc, protect_fingerprints=True)
    assert sp_single.extract(baseline) == [{"price": 100.0}, {"price": 100.0}]
    assert sp_single.extract(second_only) == [{"price": 100.0}, {"price": 70.0}]
    state_after_deg = json.loads(sp_single.plan._export_sample_state() or "{}")
    assert state_after_deg.get("escalated", {}).get("price", 0) > 0

    # 4. Escalation decays cleanly back to sampled after 8 clean documents.
    for _ in range(8):
        assert sp_single.extract(clean_one) == [{"price": 100.0}]
    state_after_decay = json.loads(sp_single.plan._export_sample_state() or "{}")
    assert state_after_decay.get("escalated", {}) == {}


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("dedup", [False, True])
def test_fetch_failure_consumes_its_occurrence(method, dedup):
    calls = []

    def fetch(**request):
        calls.append(request)
        if len(calls) == 1:
            raise TimeoutError("first timeout")
        return f"<b>{len(calls)}</b>"

    req = {"url": "https://ex.test/item", "method": method}
    item = follow(request=req, schema=T.css("b").text().int(), on_error="null")
    plan = compile({"a": item, "b": item}, backend="lite")
    contract = DataContract(kind="object", fields={"b": FieldSpec(type="int", required=True)})
    result = plan.extract_or_repair(
        "<article>ok</article>", fetch=fetch, contract=contract, repair=lambda _: {}, dedup_fetch=dedup
    )
    assert calls == [req] * (1 if dedup else 2)
    assert result.data == {"a": None, "b": None if dedup else 2}


@pytest.mark.parametrize("protected", [True, False])
def test_smartplan_dedup_replays_failure_only_within_one_extraction(protected):
    calls = []

    def fetch(**request):
        calls.append(request)
        if len(calls) == 1:
            raise TimeoutError("first timeout")
        return "<b>ok</b>"

    item = follow(request={"url": "https://ex.test/item", "method": "POST"}, schema=T.css("b").text(), on_error="null")
    plan = SmartPlan(
        {"a": item, "b": item}, backend="lite", dedup_fetch=True, protect_fingerprints=protected,
        contract=DataContract(kind="object", fields={}), on_violation="keep",
    )
    assert plan.extract("<article>ok</article>", fetch=fetch) == {"a": None, "b": None}
    assert len(calls) == 1
    assert plan.extract("<article>ok</article>", fetch=fetch) == {"a": "ok", "b": "ok"}
    assert len(calls) == 2


@pytest.mark.parametrize("backend", ["lite", "scraper"])
@pytest.mark.parametrize("smart", [False, True])
@pytest.mark.parametrize("case", ["follow", "nested", "paginate"])
def test_sample_rotation_ignores_unrelated_documents(backend, smart, case):
    from oxide_parse import paginate

    rate = 3 if case == "nested" else 2
    other = T.css("b").text()
    if case == "nested":
        other = follow(request="https://ex.test/nested", schema=other)
    schema = {
        "items": T.css("article").map(
            T.css(".price", adaptive="price", role="price", mode="sampled", sample_rate=rate).text().float()
        ),
        "other": paginate(T.css("b").map(T.text()), T.css("a.next").attr("href"))
        if case == "paginate" else follow(request="https://ex.test/x", schema=other),
    }
    if smart:
        contract = DataContract(kind="object", fields={"items": FieldSpec(required=True)})
        plan = SmartPlan(schema, backend=backend, contract=contract)
    else:
        plan = compile(schema, backend=backend)
    clean = '<article><span class="price">100</span></article>'
    changed = '<article><del class="price">100</del><strong class="now">70</strong></article>'
    link = '<a class="next" href="https://ex.test/2">next</a>'
    calls = []

    def fetch(**request):
        calls.append(request)
        return "<b>done</b>"

    assert plan.extract(clean * rate + link, fetch=fetch)["items"] == [100] * rate
    assert len(calls) == rate - 1
    source = clean + changed + clean * (rate - 2) + link
    for _ in range(rate):
        result = plan.extract(source, fetch=fetch)
    assert result["items"] == [100, 70] + [100] * (rate - 2)
    assert len(calls) == (rate + 1) * (rate - 1)


def test_repair_replays_failed_and_successful_occurrences_in_order():
    calls = []
    repairs = []

    def fetch(**request):
        calls.append(request)
        if len(calls) == 1:
            raise TimeoutError("first timeout")
        return f"<b>{len(calls)}</b>"

    def repair(req):
        repairs.append(req["key"])
        return {req["key"]: ".new"}

    req = {"url": "https://ex.test/item", "method": "POST"}
    item = follow(request=req, schema=T.css("b").text().int(), on_error="null")
    plan = compile({
        "a": item, "b": item,
        "tag": T.css(".missing", adaptive="tag", threshold=0.99).text(),
    }, backend="lite")
    plan.extract('<div class="missing">seed</div>', fetch=lambda **_: "<b>0</b>")
    contract = DataContract(kind="object", fields={"b": FieldSpec(type="int", required=True)})
    result = plan.extract_or_repair(
        '<span class="new">fixed</span>', fetch=fetch, repair=repair, contract=contract
    )
    assert repairs == ["tag"]
    assert calls == [req, req]
    assert result.data["a"] is None
    assert result.data["b"] == 2
