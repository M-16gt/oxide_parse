"""Regression cases for transient pages between two valid extraction runs."""

import pytest

from oxide_parse import (
    Plan,
    SchemaRegistry,
    SmartPlan,
    T,
    TemplateMatchSpec,
    classify_document,
    compile,
    generate_schema,
    to_ir,
)


CARD = '<main data-sku="42"><b class="price">70</b></main>'
GATE = (
    '<main data-sku="42"><section class="price">1234</section>'
    '<p>Verify <span>you are</span>&nbsp;human to continue</p>'
    '<div class="widget cf-turnstile" data-sitekey="example"></div></main>'
)
STALE_CATALOG = "<article>Previous result</article>" * 80
PRICE = {"price": T.css(".price", adaptive="price", threshold=0.99).text()}


@pytest.mark.parametrize(
    "html",
    [
        GATE,
        GATE + STALE_CATALOG,
        "<section>Пожалуйста, подтвердите, что вы не робот</section>",
        "<form><strong>Complete the CAPTCHA to continue</strong></form>",
        "<section class='h-captcha' data-sitekey='example'></section>",
        "<script-loader></script-loader><b>Checking your browser</b>",
        "<div>&#67;hecking your browser</div>",
        "<p>Checking your browser</p><script>" + "var a = 1;" * 1000,
        '<script type="application/ld+json">{"@type":"WebSite"}</script>' + GATE,
    ],
)
def test_challenge_stub_is_never_a_training_sample(html):
    result = classify_document(html)
    assert result.kind == "challenge_stub"
    assert not result.is_valid_sample and not result.allow_fingerprint_update


@pytest.mark.parametrize(
    "html",
    [
        CARD + '<script>const widget = "g-recaptcha";</script>',
        CARD + '<!-- <div class="g-recaptcha"></div> -->',
        CARD + '<script>const text = "</style>Checking your browser";</script>',
        CARD + '<!-- Checking your browser',
        CARD + '<script>Checking your browser',
        CARD + '<footer><div class="g-recaptcha"></div></footer>',
        STALE_CATALOG + '<footer><div class="g-recaptcha"></div></footer>',
        "<article><span itemprop='price'>70</span><div class='h-captcha'></div></article>",
        '<p>How to add g-recaptcha to a form</p>',
        '<div id="application"></div>' + CARD,
        '<main>10 results</main>',
    ],
)
def test_content_does_not_become_a_gate_or_an_empty_listing(html):
    assert classify_document(html).kind == "content"


@pytest.mark.parametrize("backend", ["lite", "scraper"])
def test_transient_markup_does_not_retrain_registry_or_trigger_repair(tmp_path, backend):
    registry = SchemaRegistry(tmp_path)
    domain = "shop.test"
    registry.register(domain, "card", to_ir(PRICE), engine=backend, match=TemplateMatchSpec(root_css="main"))
    assert registry.route(CARD, domain=domain).data == {"price": "70"}
    before = registry.get_active(domain, "card")

    for page, status in [
        (GATE, "challenge_stub"),
        (GATE + STALE_CATALOG, "challenge_stub"),
        ('<section id = "app"></section>', "incomplete_shell"),
    ]:
        decision = registry.route(page, domain=domain, repair=lambda _: pytest.fail("repair on a gate"))
        assert decision.status == status and not decision.accepted
        items = registry.route_items(page, domain=domain, item_css="main")
        assert items.page_status == status and not items.records
        assert registry.get_active(domain, "card") == before

    assert registry.route(CARD.replace("70", "82"), domain=domain).data == {"price": "82"}


@pytest.mark.parametrize("as_bytes", [bytes, bytearray])
def test_protected_repair_classifies_encoded_html_before_extraction(as_bytes):
    page = '<meta charset="windows-1251"><p>Проверка браузера</p><b class="price">0</b>'
    plan = compile(PRICE, backend="lite")
    assert plan.extract(CARD) == {"price": "70"}
    before = plan.export_adaptive_store()
    blocked = plan.extract_or_repair(as_bytes(page.encode("cp1251")), protect_fingerprints=True)
    assert blocked.data is None and "challenge_stub" in blocked.errors[0]["message"]
    assert plan.export_adaptive_store() == before


@pytest.mark.parametrize("backend", ["lite", "scraper"])
def test_stored_formula_survives_challenge_then_tag_and_price_change(backend):
    price = T.css("b[data-field=price]", adaptive="price").text().float()
    plan = compile({"net": price.xpath("math:eval(. * 0.8)")}, backend=backend)
    original = '<main><b data-field="price">100</b></main>'
    assert plan.extract(original) == {"net": 80}
    saved = plan.export_adaptive_store()
    restored = Plan.loads(plan.dumps("json"), "json", backend=backend)
    restored.import_adaptive_store(saved)

    stale = GATE + original.replace("100", "999") + STALE_CATALOG
    blocked = restored.extract_or_repair(stale.encode(), protect_fingerprints=True)
    assert blocked.data is None and "challenge_stub" in blocked.errors[0]["message"]
    assert restored.export_adaptive_store() == saved

    changed = '<main><strong data-field="price">125</strong></main><aside><b>50</b></aside>'
    result = restored.extract_or_repair(changed, protect_fingerprints=True)
    assert result.data == {"net": 100}


def test_protected_holdout_cannot_approve_a_selector_repair():
    changed = '<main><section><em class="new">80</em></section></main>'
    holdout = '<p>Checking your browser</p>' + changed
    sp = SmartPlan(PRICE, validation_samples=[holdout], repair=lambda _: {"price": ".new"})
    assert sp.extract(CARD) == {"price": "70"}
    before = sp.plan.export_adaptive_store()
    report = sp.inspect(changed)
    assert report.decision == "violation" and not report.allow_training
    assert "challenge_stub" in report.errors[0]["message"]
    assert sp.plan.export_adaptive_store() == before
    assert sp.extract(CARD) == {"price": "70"}


def test_generation_rejects_an_invalid_holdout_before_requesting_candidates():
    result = generate_schema(
        [CARD],
        validation_samples=["Checking your browser" + CARD],
        generate_fn=lambda *_: pytest.fail("invalid holdout should abort generation"),
    )
    assert not result.accepted and result.attempts == 0
    assert "challenge_stub" in result.reasons[0]
