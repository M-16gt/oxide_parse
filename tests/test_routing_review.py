import pytest
from oxide_parse import T, TemplateRouter, TemplateMatchSpec, TemplateVariant, StructuredSourceSpec, follow

HTML = '<main data-sku="42"><b class="price">70</b></main>'
LD = '<script type="application/ld+json">{"@type":"Product","sku":"42","offers":{"price":"95"}}</script>'
FIELDS = {"sku": T.css("main").attr("data-sku"), "price": T.css(".price").text().int()}
ITEM = follow(request={"url": "https://example.test", "method": "POST"},
              schema=T.css("b").text(), on_error="null")
pytestmark = pytest.mark.parametrize("backend", ["lite", "scraper"])


def router(backend, schema, contract=None):
    return TemplateRouter(
        [TemplateVariant("card", schema, TemplateMatchSpec(root_css="main"))],
        structured_sources=[StructuredSourceSpec.json_ld_product("ld")],
        backend=backend, contract=contract,
    )


def test_failed_occurrence(backend):
    calls = []

    def fetch(**kw):
        calls.append(kw)
        if len(calls) == 1:
            raise TimeoutError("first")
        return f"<b>{len(calls)}</b>"

    decision = router(backend, {"a": ITEM, "b": ITEM}).route(HTML, fetch=fetch)
    assert (len(calls), decision.as_tuple()) == (2, ("card", {"a": None, "b": "2"}))


def test_auth_wall_catalog(backend):
    r = router(backend, FIELDS)
    html = '<input type="password">' + HTML
    assert r.route(html).status == "auth_wall"
    assert r.route_items(html, item_css="main").records == []


def test_conflict_before_follow(backend):
    calls = []
    decision = router(backend, dict(FIELDS, extra=ITEM)).route(
        HTML + LD, expected={"sku": "42"}, fetch=lambda **kw: calls.append(kw) or "<b>done</b>"
    )
    assert decision.status == "conflict"
    assert not calls


def test_local_sku_and_matching_follow(backend):
    calls = []
    from oxide_parse import DataContract, FieldSpec

    contract = DataContract(kind="object", fields={"price": FieldSpec(type="int", required=True)})
    r = router(backend, dict(FIELDS, extra=ITEM), contract)

    def fetch(**kw):
        calls.append(kw)
        return "<b>done</b>"

    assert r.route(HTML + LD, fetch=fetch).status == "conflict"
    assert not calls
    for sku in ("42", "99"):
        ld = LD.replace("95", "70" if sku == "42" else "95").replace("42", sku)
        assert r.route(HTML + ld, fetch=fetch).data == {"sku": "42", "price": 70, "extra": "done"}
    assert len(calls) == 2


def test_registry_classifies_catalog_once(backend, tmp_path):
    from oxide_parse import SchemaRegistry, to_ir

    registry = SchemaRegistry(tmp_path)
    registry.register("shop.test", "card", to_ir(FIELDS), engine=backend,
                      match=TemplateMatchSpec(root_css="main"))
    for prefix, status in [('<input type="password">', "auth_wall"),
                           ("Checking your browser", "challenge_stub"),
                           ('<div id="app"></div>', "incomplete_shell")]:
        result = registry.route_items(prefix + HTML, domain="shop.test", item_css="main")
        assert result.page_status == status
        assert result.records == [] and not result.items
    assert registry.route_items(HTML, domain="shop.test", item_css="main").records == [
        {"sku": "42", "price": 70}
    ]
